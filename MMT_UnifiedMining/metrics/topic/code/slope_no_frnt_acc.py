from acceleration_smoothing import smooth_samples
import math
from slope_scene_utils import find_steady_slope_segments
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


from pathlib import Path as CalibrationPath
import sys as calibration_sys
calibration_sys.path.insert(0, str(CalibrationPath(__file__).resolve().parents[4]))
from mining_common.calibration import PROFILE_SCREENING


def _is_non_straight_driving_scene(unp_frame_data: Dict) -> bool:
    return lonprepro.is_non_straight_driving_scene(unp_frame_data)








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
        result_values = _calc_segment_max_acc_val(segment)
        if result_values:
            if _check_max_acc_val_valid(result_values) is not True:
                case_statistics["Bad Case"] += 1
                case_statistics["Severity Score"] = max(case_statistics["Severity Score"], _cal_severity_score(result_values))
                check_result = True
                jerk_values.append(f"[Max Acc Dangerous! setspeed_kph:{result_values['set_speed']} , max_acc_val:{result_values['max_acc_chassis_val']:.6f}, max_acc_val_time:{result_values['max_acc_chassis_val_time']:.6f}, curr_acc:{result_values['curr_acc']:.6f}, curr_slope_acc:{result_values['curr_slope_acc']:.6f}]")
            else:
                jerk_values.append(f"[setspeed_kph:{result_values['set_speed']} , max_acc_val:{result_values['max_acc_chassis_val']:.6f}, max_acc_val_time:{result_values['max_acc_chassis_val_time']:.6f}, curr_acc:{result_values['curr_acc']:.6f}, curr_slope_acc:{result_values['curr_slope_acc']:.6f}]")
        else:
            jerk_values.append(f"当前段落无有效加速度")

    return (check_result, jerk_values, case_statistics)

def _check_max_acc_val_valid(result_values: Optional[Dict]) -> bool:
    C_acc_val_upper_bound = PROFILE_SCREENING["slope_no_frnt_acc"]["MMT"]

    if abs(result_values["max_acc_chassis_val"]) <= C_acc_val_upper_bound:
        return True
    else:
        return False
    
def _cal_severity_score(result_values: Optional[Dict]) -> float:
    C_acc_val_upper_bound = PROFILE_SCREENING["slope_no_frnt_acc"]["MMT"]

    if abs(result_values["max_acc_chassis_val"]) <= C_acc_val_upper_bound:
        return 0.0
    else:
        C_cal_base = 0.75  #严重程度得分100分的越限基准
        exceed_amount = abs(result_values["max_acc_chassis_val"]) - C_acc_val_upper_bound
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
    matched_msd_control = comp_frame.get("matched_msd_control")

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
    acceleration = matched_chassis.get("accleration_on_wheel", 0) if matched_chassis else 0
    
    # 获取UNP相关参数（逻辑完全不变）
    f_np_on = lonprepro.is_acc_controlling(comp_frame) and lonprepro.is_road_excitation_clear(comp_frame)

    is_non_straight_driving = _is_non_straight_driving_scene(unp_frame_data)
    traffic_light = unp_frame_data.get("TrafficLight", {})
    f_redlight = traffic_light.get("f_RedLightOn", False)
    f_stop_dis = traffic_light.get("stop_distance", 999)
    f_curv_limit_enable = unp_frame_data.get("curvature_info", {}).get("is_curv_v_limit_enable", False)
    curv_spd_limit = unp_frame_data.get("curvature_info", {}).get("curv_velocity_limit", 100.0)
    if f_curv_limit_enable is not True:
        curv_spd_limit = 100.0

    # 新增：提取SetSpeed（UNP帧内的目标速度）
    set_speed = unp_frame_data.get("Acc_info", {}).get("SetSpeed", 0.0)
    
    # 新增：提取msd_control的slope_acc（数据源改为已匹配的结果）
    slope_acc = matched_msd_control.get("slope_acc", 0.0) if matched_msd_control else 0.0
    
    return {
        "f_redlight": f_redlight,
        "f_stop_dis": f_stop_dis,
        "f_np_on": f_np_on,
        "is_non_straight_driving": is_non_straight_driving,
        "f_stationary": f_stationary,
        "velocity": velocity,
        "accel": acceleration,
        "fusion_ttc": fusion_ttc,
        "f_potential_cipv_in_trafficlight": f_potential_cipv_in_trafficlight,
        "f_potential_cipv_by_pos": f_potential_cipv_by_pos,
        "closest_obj_x": closest_obj_x,
        "closest_front_x": matched_fusion.get("closest_front_x") if matched_fusion else None,
        "closest_front_ttc": matched_fusion.get("closest_front_ttc") if matched_fusion else None,
        "closest_obj_vel": closest_obj_vel,
        "closest_obj_acc": closest_obj_acc,
        "set_speed": set_speed,
        "slope_acc": slope_acc,
        "curv_spd_limit": curv_spd_limit,
        # 【修改3】数据有效性判断改为检查comp_frame中的匹配结果
        "has_valid_data": bool(matched_fusion and unp_frame_data and matched_chassis and matched_msd_control)
    }

def _find_risk_segments(comprehensive_frames: List[Dict]) -> List[List[Dict]]:
    return find_steady_slope_segments(comprehensive_frames, _get_frame_risk_params)

def _calc_segment_max_acc_val(segment: List[Dict]) -> Optional[Dict]:
    values = []
    for frame in segment:
        chassis = frame.get("matched_chassis") or {}
        control = frame.get("matched_msd_control") or {}
        acceleration = chassis.get("accleration_on_wheel")
        slope = control.get("slope_acc")
        timestamp = frame.get("unp_timestamp_ms")
        if all(value is not None and math.isfinite(value) for value in (acceleration, slope, timestamp)):
            values.append((acceleration + slope, slope, acceleration, timestamp))
    if not values:
        print("警告：稳速段无有效加速度数据")
        return None
    smoothed = smooth_samples((timestamp, total) for total, _, _, timestamp in values)
    maximum, slope, acceleration, timestamp = max(
        ((smoothed[timestamp], slope, acceleration, timestamp)
         for _, slope, acceleration, timestamp in values), key=lambda item: abs(item[0]))
    return {
        "max_acc_chassis_val": maximum,
        "curr_slope_acc": slope,
        "curr_acc": acceleration,
        "max_acc_chassis_val_time": timestamp,
        "set_speed": segment[0]["unp_frame_data"]["Acc_info"]["SetSpeed"] * 3.6,
    }
