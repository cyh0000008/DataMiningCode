from metrics.topic.code._traffic_light_launch import find_launches, launch_annotation
from jerk_utils import jerk_extreme_with_time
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
    stop2go_duration_list: List[str] = []  # 新增：存储每个风险片段的红绿灯起步耗时
    acceleration_max_list: List[str] = []  # 新增：存储每个风险片段的最大加速度
    # 3. 查找所有连续风险段落（基于_unp_planning_info的段落顺序）
    risk_segments = _find_risk_segments(comprehensive_frames)

    case_statistics: Dict = {
        "All Case Count": len(risk_segments),
        "Bad Case": 0,
        "Severity Score": float(0.0)
    }

    for idx, segment in enumerate(risk_segments):
        time_info_list.append(launch_annotation(segment))
        if not segment:
            stop2go_duration_list.append(f"片段{idx+1}：无有效数据")
            acceleration_max_list.append(f"片段{idx+1}：无有效数据")
            continue
        
        # 4.1 提取片段时间范围（起始+结束）
        first_unp_para = segment[0].get("unp_frame_data", {})
        last_unp_para = segment[-1].get("unp_frame_data", {})
        # 修正：字典取值加兜底，避免KeyError 【关键】
        start_base_time_ms = segment[0]["_traffic_launch"]["move_ms"]
        end_base_time_ms = segment[0]["_traffic_launch"]["end_ms"]
        
        max_jerk_val , max_jerk_idx , start_vel = _calc_segment_max_jerk(segment,chassis_paragraphs)

        if max_jerk_val is not None:
            duration_str = f"第{idx+1}片段，最大的jerk为{max_jerk_val}，max_jerk_time_ms:{max_jerk_idx:.3f}"
            if max_jerk_val > 2.5:
                duration_str += f" [BadPoint time_ms={max_jerk_idx:.3f}]"
                case_statistics["Bad Case"] += 1
                case_statistics["Severity Score"] = max(case_statistics["Severity Score"], _cal_severity_score(max_jerk_val))
        else:
            duration_str = f"第{idx+1}片段，数据异常"
        
        stop2go_duration_list.append(duration_str)
        print(f"📈 {duration_str}")

    # 5. 结果整合（合并耗时+最大加速度信息）
    if case_statistics["Bad Case"] > 0:
        check_result = True

    time_info_list.extend(stop2go_duration_list)
    time_info_list.extend(acceleration_max_list)  # 新增：将加速度信息加入返回列表

    return (check_result, time_info_list, case_statistics)

def _cal_severity_score(max_jerk_val: Optional[float]) -> float:
    C_max_acc = 2.5

    C_cal_base = 1  #严重程度得分100分的越限基准
    exceed_amount = max(max_jerk_val - C_max_acc, 0.0)
    return abs(exceed_amount/C_cal_base)*100.0

def _find_risk_segments(comprehensive_frames: List[Dict]) -> List[List[Dict]]:
    return find_launches(
        comprehensive_frames,
        straight=lambda unp: not _is_non_straight_driving_scene(unp),
        stable=_is_set_speed_stable,
        primary=_is_primary_sequence_frame,
    )

def _calc_segment_max_jerk(segment: List[Dict], chassis_paragraphs: List[Dict]) -> Tuple[Optional[float], Optional[float], Optional[float]]:
    """计算风险段落的最小平滑jerk值"""
    acc_with_time = []
    start_vel = None
    for i, unp_para in enumerate(segment):
        base_time_ms = (unp_para.get("matched_chassis") or {}).get("timestamp_ms")
        if base_time_ms is None:
            continue
        matched_chassis = unp_para.get("matched_chassis", {})
        if matched_chassis:
            acc = matched_chassis.get("accleration_on_wheel")
            if acc is not None:
                acc_with_time.append((acc, base_time_ms))
            if i == 0:
                start_vel = matched_chassis.get("vehicle_speed_average")

    if not acc_with_time:
        print("警告：当前风险段落无有效加速度数据")
        return (None, None, start_vel)

    max_jerk_item = jerk_extreme_with_time(acc_with_time, "max", upper=2.5)
    return (max_jerk_item[0], max_jerk_item[1], start_vel) if max_jerk_item else (None, None, start_vel)

def calculate_max_smoothed_jerk_with_time(acc_with_time: List[Tuple[Optional[float], Optional[float]]]) -> Optional[Tuple[float, float]]:
    """Return window-fitted jerk and its original millisecond timestamp."""
    return jerk_extreme_with_time(acc_with_time, "max")
