import math
import os
import re
import traceback
import json
import time
from typing import List, Dict, Optional, Tuple, Any, Union  # 新增Any/Union，修复3.8兼容
import sys
current_dir = os.path.abspath(os.getcwd())
parent_dir = os.path.dirname(current_dir)
sys.path.append(parent_dir)
import longitudinal_preprocessor as lonprepro


def _is_non_straight_driving_scene(unp_frame_data: Dict) -> bool:
    return lonprepro.is_non_straight_driving_scene(unp_frame_data)



def _get_unp_set_speed(comp_frame: Dict) -> float:
    unp_frame_data = comp_frame.get("unp_frame_data", {})
    set_speed = unp_frame_data.get("Acc_info", {}).get("SetSpeed", 0.0)
    try:
        return float(set_speed)
    except (TypeError, ValueError):
        return 0.0


def _is_set_speed_stable(current_frame: Dict, previous_frame: Optional[Dict], tolerance: float = 1e-6) -> bool:
    if previous_frame is None:
        return True
    return abs(_get_unp_set_speed(current_frame) - _get_unp_set_speed(previous_frame)) <= tolerance


def _is_primary_sequence_frame(comp_frame: Dict) -> bool:
    return comp_frame.get("_sequence_meta", {}).get("source_index", 0) == 0

def __run_haoran_data_run__(comprehensive_frames: List[Dict]) -> Tuple[bool, List[Union[str, Dict]], Dict]:  # 修复1：替换tuple为Tuple，List[str]改为兼容字典
    # -------------------------- 新增：记录开始时间 --------------------------
    start_time = time.time()
    # -------------------------- 初始化核心变量（显式类型标注） --------------------------
    check_result: bool = False  # 是否找到符合条件内容
    result_dict: List[Union[str, Dict]] = []  # 修复2：改为兼容str和Dict的类型
    case_Statistics: Dict = {}

    folder_result = _core_process(comprehensive_frames)

    if folder_result is not None:
        # 修复3：内层引号改为单引号，解决f-string引号冲突
        result_items = folder_result[1]
        if isinstance(result_items, list):
            result_dict.extend(str(item) for item in result_items)
        elif result_items is not None:
            result_dict.append(str(result_items))
        check_result = folder_result[0]
        case_Statistics = folder_result[2]

    # -------------------------- 新增：计算总耗时并插入到result_dict最前端 --------------------------
    total_time = time.time() - start_time
    # 插入到列表第一个位置
    result_dict.insert(0, f"【运算总耗时】: {total_time:.4f} 秒")
    
    print(f"【运算总耗时】: {total_time:.4f} 秒")

    return check_result, result_dict, case_Statistics

# ------------------------------ 核心处理函数（单文件夹立即处理） ------------------------------
def _core_process(comprehensive_frames: List[Dict]) -> Tuple[bool, List[str], Dict]:  # 修复7：改为Any，兼容字符串/字典
    check_result: bool = False

    # 3. 查找所有连续风险段落（基于_unp_planning_info的段落顺序）
    risk_segments = _find_risk_segments(comprehensive_frames)

    # 4. 统计每个风险段落的前车距离最小值
    jerk_values: List[str] = []
    case_statistics: Dict = {}

    case_statistics = {
        "All Case Count": len(risk_segments),
        "Bad Case": 0,
        "Severity Score": float(0.0)
    }

    for i,segment in enumerate(risk_segments):
        print(f"处理第 {i+1} 个风险段落（含 {len(segment)} 个unp段落）")
        result_values = _calc_segment_curv_speed(segment)
        if result_values:
            if _check_min_curv_speed_valid(result_values) is not True:
                case_statistics["Bad Case"] += 1
                case_statistics["Severity Score"] = max(case_statistics["Severity Score"], _cal_severity_score(result_values))
                check_result = True
                jerk_values.append(f"[Min Curv Speed Dangerous! setspeed_mps:{result_values['set_speed_at_min_speed']} , min_speed:{result_values['min_vehicle_speed']:.6f}, min_curv_radius:{result_values['min_curvature_radius']:.2f}, min_spd_time:{result_values['min_speed_time']:.6f}]")
            else:
                jerk_values.append(f"[setspeed_mps:{result_values['set_speed_at_min_speed']} , min_speed:{result_values['min_vehicle_speed']:.6f}, min_curv_radius:{result_values['min_curvature_radius']:.2f}, min_spd_time:{result_values['min_speed_time']:.6f}]")
        else:
            jerk_values.append(f"当前段落无有效弯道限速")

    return (check_result, jerk_values, case_statistics)

def _check_min_curv_speed_valid(result_values: Optional[Dict]) -> bool:

    min_speed = result_values["min_vehicle_speed"]
    min_curv_radius = result_values["min_curvature_radius"]
    set_speed = result_values["set_speed_at_min_speed"]

    lower_bound = pow(1.0*min_curv_radius,1/2)
    upper_bound = pow(2.9*min_curv_radius,1/2)

    C_vel_offset = 2

    if (min_speed >= lower_bound - C_vel_offset and min_speed <= upper_bound + C_vel_offset) or (set_speed <= lower_bound):
        return True
    else:
        return False
    
def _cal_severity_score(result_values: Optional[Dict]) -> float:
    min_speed = result_values["min_vehicle_speed"]
    min_curv_radius = result_values["min_curvature_radius"]
    set_speed = result_values["set_speed_at_min_speed"]

    lower_bound = pow(1.0*min_curv_radius,1/2)
    upper_bound = pow(2.9*min_curv_radius,1/2)

    C_vel_offset = 2

    if (min_speed >= lower_bound - C_vel_offset and min_speed <= upper_bound + C_vel_offset) or (set_speed <= lower_bound):
        return 0.0
    else:
        C_cal_base = 5  #严重程度得分100分的越限基准
        lower_limit = lower_bound - C_vel_offset
        upper_limit = upper_bound + C_vel_offset
        if min_speed < lower_limit:
            exceed_amount = lower_limit - min_speed
        else:
            exceed_amount = min_speed - upper_limit
        return abs(exceed_amount/C_cal_base)*100.0

# ------------------------------ 辅助函数：获取单帧风险判定参数 ------------------------------
def _get_frame_risk_params(comp_frame: Dict) -> Dict:
    """
    提取单帧的风险判定参数（修改版）
    输入改为comprehensive_frames中的单个帧字典，直接复用已匹配的数据
    """
    # 【修改1】从comp_frame中直接获取UNP数据（不再传多个paragraphs）
    unp_frame_data = comp_frame.get("unp_frame_data", {})
    
    # 【修改2】直接从comp_frame获取已匹配的模块数据，无需重新计算基准时间和匹配
    matched_fusion = comp_frame.get("matched_fusion")
    matched_chassis = comp_frame.get("matched_chassis")

    # 获取Fusion相关参数（逻辑不变，仅数据源改为已匹配的结果）
    fusion_ttc = matched_fusion["min_ttc"] if (matched_fusion and "min_ttc" in matched_fusion) else None
    f_potential_cipv_in_trafficlight = matched_fusion.get("f_potential_cipv_in_trafficlight", False) if matched_fusion else False
    f_potential_cipv_by_pos = matched_fusion.get("f_potential_cipv_by_pos", False) if matched_fusion else False
    closest_obj_x = matched_fusion.get("closest_obj_x", 0) if matched_fusion else 0
    closest_obj_vel = matched_fusion.get("closest_obj_vel", 0) if matched_fusion else 0
    closest_obj_acc = matched_fusion.get("closest_obj_acc", 0) if matched_fusion else 0
    
    # 获取Chassis相关参数（逻辑不变，数据源改为已匹配的结果）
    f_stationary = matched_chassis.get("stationary", False) if matched_chassis else False
    velocity = matched_chassis.get("vehicle_speed_average", 0) if matched_chassis else 0
    
    # 获取UNP相关参数（逻辑完全不变）
    f_np_on = lonprepro.is_acc_controlling(comp_frame)

    is_non_straight_driving = _is_non_straight_driving_scene(unp_frame_data)
    traffic_light = unp_frame_data.get("TrafficLight", {})
    f_redlight = traffic_light.get("f_RedLightOn", False)
    f_stop_dis = traffic_light.get("stop_distance", 999)
    f_curvature_control_on = unp_frame_data.get("curvature_info", {}).get("is_curv_v_limit_enable", False)
    curvature_val = unp_frame_data.get("curvature_info", {}).get("max_curvature", 0.0)
    curvature_spdlmt = unp_frame_data.get("curvature_info", {}).get("curv_velocity_limit", 100.0)

    # 新增：提取SetSpeed（UNP帧内的目标速度）
    set_speed = unp_frame_data.get("Acc_info", {}).get("SetSpeed", 0.0)
    
    
    return {
        "f_redlight": f_redlight,
        "f_stop_dis": f_stop_dis,
        "f_np_on": f_np_on,
        "is_non_straight_driving": is_non_straight_driving,
        "f_stationary": f_stationary,
        "velocity": velocity,
        "fusion_ttc": fusion_ttc,
        "front_clear": lonprepro.is_front_clear(matched_fusion or {}),
        "f_potential_cipv_in_trafficlight": f_potential_cipv_in_trafficlight,
        "f_potential_cipv_by_pos": f_potential_cipv_by_pos,
        "closest_obj_x": closest_obj_x,
        "closest_obj_vel": closest_obj_vel,
        "closest_obj_acc": closest_obj_acc,
        "set_speed": set_speed,
        "f_curvature_control_on": f_curvature_control_on,
        "curvature_val": curvature_val,
        "curvature_spdlmt": curvature_spdlmt,
        # 【修改3】数据有效性判断改为检查comp_frame中的匹配结果
        "has_valid_data": bool(matched_fusion and unp_frame_data and matched_chassis)
    }

def _find_risk_segments(
    comprehensive_frames: List[Dict]  # 【修改1】替换原有4个paragraphs参数
) -> List[List[Dict]]:
    """
    最终规则查找连续风险段落（修改版）
    输入改为comprehensive_frames，内部遍历综合帧数据，复用已匹配的结果
    """
    # ====================== Debug 配置（保留原有）=====================
    DEBUG_MODE = True
    DEBUG_MODE = False
    DEBUG_FILE_NAME = "risk_segment_debug.txt"
    DEBUG_FILE_PATH = os.path.join(os.getcwd(), DEBUG_FILE_NAME)
    debug_file = None

    if DEBUG_MODE:
        debug_file = open(DEBUG_FILE_PATH, 'w', encoding='utf-8')
        debug_file.write("===== 最终规则风险段落搜索调试日志=====\n\n")

    def write_debug_log(content: str):
        if DEBUG_MODE and debug_file:
            debug_file.write(content + '\n')

    # ====================== 核心配置（简化版）=====================
    risk_segments = []
    current_candidate = []  # 存储连续满足条件的综合帧
    C_min_risk_segment_length = 50  # 有效风险段落最小帧数（可根据需求调整）
    C_min_stop_dis = 50
    C_min_curv_frames = 5  # 段落内需满足curvature_val>0.004的最小帧数
    C_CURVATURE_THRESH = 0.004  # 曲率阈值

    # ====================== 遍历每帧：核心逻辑（新规则）=====================
    try:
        total_frames = len(comprehensive_frames)
        write_debug_log(f"[DEBUG] 开始遍历，总帧数：{total_frames}")

        for idx, comp_frame in enumerate(comprehensive_frames):
            # 提取单帧风险参数（仅保留核心字段）
            curr_params = _get_frame_risk_params(comp_frame)
            set_speed_stable = _is_set_speed_stable(comp_frame, comprehensive_frames[idx - 1] if idx > 0 else None)

            # -------------------- Debug 日志：当前帧核心参数 --------------------
            write_debug_log(f"\n[DEBUG] 处理第 {idx} 帧（UNP时间戳：{comp_frame.get('unp_timestamp_ms', '未知')}）：")
            write_debug_log(f"  - 基础条件：f_np_on={curr_params['f_np_on']} | f_curvature_control_on={curr_params['f_curvature_control_on']}")
            write_debug_log(f"  - 前车条件（距离>20m且TTC>8s或无目标）：{curr_params['front_clear']}")
            write_debug_log(f"  - 新增条件2：f_redlight={curr_params['f_redlight']} | f_stop_dis={curr_params['f_stop_dis']}（需不同时满足redlight=True+stop_dis<50）")
            write_debug_log(f"  - 新增条件3：f_stationary={curr_params['f_stationary']}（需=False）")
            write_debug_log(f"  - 曲率参数：curvature_val={curr_params['curvature_val']:.6f}（阈值={C_CURVATURE_THRESH}）")
            write_debug_log(f"  - 有效数据：{curr_params['has_valid_data']}")

            # 新规则：单帧风险条件（仅判断两个核心字段，且数据有效）
            frame_risk_condition = (
                curr_params["has_valid_data"] is True  # 确保UNP数据存在，避免空值判断
                and (curr_params["f_np_on"] is True and curr_params.get("is_non_straight_driving", False) is False)
                and curr_params["f_curvature_control_on"] is True
                and curr_params["f_stationary"] is False
                and curr_params["front_clear"]
                and not (curr_params["f_redlight"] is True and curr_params["f_stop_dis"] < C_min_stop_dis) 
            )

            # 处理连续候选段落
            if frame_risk_condition and (current_candidate or _is_primary_sequence_frame(comp_frame)):
                # 满足条件：加入当前候选段落
                current_candidate.append(comp_frame)
                write_debug_log(f"[DEBUG] 第 {idx} 帧 - 满足新规则风险条件 → 加入候选（当前长度：{len(current_candidate)}）")
            else:
                # 不满足条件：检查当前候选段落是否有效
                write_debug_log(f"[DEBUG] 第 {idx} 帧 - 不满足新规则风险条件 → 终止候选段落（当前长度：{len(current_candidate)}）")
                
                # 仅当候选段落长度≥最小阈值时，视为有效风险段落
                if len(current_candidate) >= C_min_risk_segment_length:
                    write_debug_log(f"[DEBUG] 候选段落长度≥{C_min_risk_segment_length} → 开始统计曲率达标帧数...")
                    
                    # 2. 统计段落内满足curvature_val>0.004的帧数
                    curv_qualified_frames = 0
                    for candidate_frame in current_candidate:
                        frame_params = _get_frame_risk_params(candidate_frame)
                        if frame_params["curvature_val"] > C_CURVATURE_THRESH:
                            curv_qualified_frames += 1
                    
                    write_debug_log(f"[DEBUG] 候选段落内曲率>0.004的帧数：{curv_qualified_frames}（需≥{C_min_curv_frames}）")
                    
                    # 3. 段落级条件：曲率达标帧数≥5
                    if curv_qualified_frames >= C_min_curv_frames:
                        risk_segments.append(current_candidate.copy())
                        write_debug_log(f"[DEBUG] 候选段落满足所有段落级条件 → 加入风险段落列表")
                    else:
                        write_debug_log(f"[DEBUG] 候选段落曲率达标帧数不足 → 放弃")
                else:
                    write_debug_log(f"[DEBUG] 候选段落长度<{C_min_risk_segment_length} → 放弃")
                
                # 重置候选段落
                current_candidate = []

        # 遍历结束后：检查最后一个候选段落（避免遗漏末尾的连续段落）
        write_debug_log(f"\n[DEBUG] 遍历结束 - 剩余候选段落长度：{len(current_candidate)}")
        if len(current_candidate) >= C_min_risk_segment_length:
            # 统计最后一个候选段落的曲率达标帧数
            curv_qualified_frames = 0
            for candidate_frame in current_candidate:
                frame_params = _get_frame_risk_params(candidate_frame)
                if frame_params["curvature_val"] > C_CURVATURE_THRESH:
                    curv_qualified_frames += 1
            write_debug_log(f"[DEBUG] 剩余候选段落曲率>{C_CURVATURE_THRESH}的帧数：{curv_qualified_frames}（需≥{C_min_curv_frames}）")
            
            if curv_qualified_frames >= C_min_curv_frames:
                risk_segments.append(current_candidate.copy())
                write_debug_log(f"[DEBUG] 剩余候选段落满足所有条件 → 加入风险段落列表")
            else:
                write_debug_log(f"[DEBUG] 剩余候选段落曲率达标帧数不足 → 放弃")
        else:
            write_debug_log(f"[DEBUG] 剩余候选段落长度<{C_min_risk_segment_length} → 放弃")

        # 重置最后候选段落
        current_candidate = []

        # -------------------- Debug 日志：最终结果 --------------------
        write_debug_log(f"\n[DEBUG] 新规则搜索完成 - 共找到 {len(risk_segments)} 个有效风险段落")
        if DEBUG_MODE:
            write_debug_log("\n===== 调试日志结束 =====")
            print(f"[提示] Debug日志已写入：{DEBUG_FILE_PATH}")

    finally:
        if DEBUG_MODE and debug_file:
            debug_file.close()

    print(f"————————————找到 {len(risk_segments)} 个符合规则的无干扰弯道控速段落—————————————")
    
    return risk_segments

def _calc_segment_curv_speed(segment: List[Dict]) -> Optional[Dict]:
    """Measure the minimum actual chassis speed across the valid curve segment."""
    max_curvature = 0.0
    minimum = None
    for frame in segment:
        unp = frame.get("unp_frame_data") or {}
        chassis = frame.get("matched_chassis") or {}
        curvature = (unp.get("curvature_info") or {}).get("max_curvature")
        if curvature is not None and math.isfinite(curvature):
            max_curvature = max(max_curvature, curvature)

        speed = chassis.get("vehicle_speed_average")
        if speed is None or not math.isfinite(speed) or speed < 0:
            continue
        if minimum is None or speed < minimum["min_vehicle_speed"]:
            minimum = {
                "min_vehicle_speed": speed,
                "set_speed_at_min_speed": (unp.get("Acc_info") or {}).get("SetSpeed", 0.0),
                "min_speed_time": chassis.get("timestamp_ms"),
            }

    if minimum is None:
        return None
    minimum["min_curvature_radius"] = 1 / max_curvature if max_curvature > 0 else 1000.0
    return minimum
