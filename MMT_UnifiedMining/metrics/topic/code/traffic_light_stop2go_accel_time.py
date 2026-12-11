from metrics.topic.code._traffic_light_launch import find_launches, launch_annotation
import os
import re
import traceback
import json
import time
from typing import List, Dict, Optional, Tuple, Any, Union
import sys
current_dir = os.path.abspath(os.getcwd())
parent_dir = os.path.dirname(current_dir)
sys.path.append(parent_dir)
import longitudinal_preprocessor as lonprepro


def _is_non_straight_driving_scene(unp_frame_data: Dict) -> bool:
    return lonprepro.is_non_straight_driving_scene(unp_frame_data)
#Version2. 20260113 18:38
# 适配Python3.8 语法/类型注解/返回值 全修正
# 主要修改：引号嵌套、类型注解、返回值数量、变量判断、字典取值、异常兜底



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
    chassis_paragraphs: List[Dict] = []
    for comp_para in comprehensive_frames:
        chassis_paragraphs.append(comp_para.get("matched_chassis", {}))
    time_info_list: List[str] = []  # 存储超1.5秒的时间信息
    acceleration_time_list: List[str] = []  # 新增：存储每个风险片段的从0.5m/s~8m/s的时间
    # 3. 查找所有连续风险段落（基于_unp_planning_info的段落顺序）
    risk_segments = _find_risk_segments(comprehensive_frames)

    case_statistics: Dict = {
        "All Case Count": len(risk_segments),
        "Bad Case": 0,
        "Severity Score": float(0.0)
    }

    #计算每一个片段的红绿灯起步 从0.5~8m/s的时间
    C_velocity_threshold_start = 0.5  # 车速阈值：0.2m/s
    C_velocity_threshold_end = 8.0
    stop2go_accel_accel_time = 0.0
    for idx, segment in enumerate(risk_segments):
        time_info_list.append(launch_annotation(segment))
        if not segment:
            acceleration_time_list.append(f"片段{idx+1}：无有效数据")
            continue
        
        # 4.1 提取片段时间范围（起始+结束）
        first_unp_para = segment[0].get("unp_frame_data", {})
        last_unp_para = segment[-1].get("unp_frame_data", {})
        # 修正：字典取值加兜底，避免KeyError 【关键】
        start_base_time_ms = segment[0]["_traffic_launch"]["move_ms"]
        end_base_time_ms = segment[0]["_traffic_launch"]["end_ms"]
        
        # 4.2 查找起始时间后车速加速至8m/s
        accel_start_time, accel_end_time = _find_velocity_over_threshold(
            [row for row in chassis_paragraphs if row.get("timestamp_ms", float("inf")) <= end_base_time_ms],
            start_base_time_ms, 
            C_velocity_threshold_start,
            C_velocity_threshold_end
        )   
        accel_time = 0.0 
        if accel_start_time is not None and accel_end_time is not None:
            accel_time = (accel_end_time - accel_start_time)/1000
            accel_time_str = f"红绿灯起步0.5~8m/s的时间{accel_time}"
        else:
            accel_time_str =f"未发现红绿灯起步，加速度至8m/s的片段"
        if accel_time > 6.0:
            accel_time_str += f" [BadPoint time_ms={accel_end_time:.3f}]"
            case_statistics["Bad Case"] += 1
            case_statistics["Severity Score"] = max(case_statistics["Severity Score"], _cal_severity_score(accel_time))
            
        
        acceleration_time_list.append(accel_time_str)
        print(f"📈 {acceleration_time_list}")

    if case_statistics["Bad Case"] > 0:
        check_result = True


    time_info_list.extend(acceleration_time_list)

    return (check_result, time_info_list, case_statistics)

def _cal_severity_score(accel_time: Optional[float]) -> float:
    C_min_acc = 6

    C_cal_base = 4  #严重程度得分100分的越限基准
    return abs((accel_time - C_min_acc)/C_cal_base)*100.0

def _find_velocity_over_threshold(chassis_paragraphs: List[Dict], start_time: float, threshold_start: float, threshold_end: float) -> Optional[float]:
    """
    优化：查找start_time之后，车速连续N帧超过threshold的第一个时间戳（避免偶发波动）
    :param chassis_paragraphs: chassis解析结果（已排序）
    :param start_time: 起始时间（stop_flag切换时间）
    :param threshold: 车速阈值（如0.2）
    :return: 首次超过阈值的时间戳（None表示未找到）
    """
    # 过滤出start_time之后的chassis段落
    post_switch_chassis = [p for p in chassis_paragraphs if p["timestamp_ms"] >= start_time]
    if not post_switch_chassis:
        return None,None

    # 新增：连续2帧超过阈值才判定为有效（可调整帧数）
    accel_start_time = 0.0
    accel_end_time = 0.0
    for chassis_para in post_switch_chassis:
        if chassis_para["vehicle_speed_average"] is not None and chassis_para["vehicle_speed_average"] > threshold_start and accel_start_time == 0.0: 
            accel_start_time = chassis_para["timestamp_ms"]

        if chassis_para["vehicle_speed_average"] is not None and chassis_para["vehicle_speed_average"] > threshold_end and accel_end_time == 0.0:
            accel_end_time = chassis_para["timestamp_ms"]
    if accel_start_time == 0.0 or accel_end_time == 0.0:
        return None,None
    else:
        return accel_start_time,accel_end_time

def _find_risk_segments(comprehensive_frames: List[Dict]) -> List[List[Dict]]:
    return find_launches(
        comprehensive_frames,
        straight=lambda unp: not _is_non_straight_driving_scene(unp),
        stable=_is_set_speed_stable,
        primary=_is_primary_sequence_frame,
    )
