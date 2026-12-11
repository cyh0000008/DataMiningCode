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
from powertrain_utils import get_powertrain_type


from pathlib import Path as CalibrationPath
import sys as calibration_sys
calibration_sys.path.insert(0, str(CalibrationPath(__file__).resolve().parents[4]))
from mining_common.calibration import powertrain_threshold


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
    time_info_list: List[str] = []
    stop2go_duration_list: List[str] = []
    # 3. 查找所有连续风险段落（基于_unp_planning_info的段落顺序）
    risk_segments = _find_risk_segments(comprehensive_frames)

    case_statistics: Dict = {
        "All Case Count": len(risk_segments),
        "Bad Case": 0,
        "Severity Score": float(0.0)
    }

    powertrain_type = get_powertrain_type(comprehensive_frames)
    MAX_DURATION_THRESHOLD = powertrain_threshold("traffic_light_stop2go_time", "MMT", powertrain_type)

    C_velocity_threshold = 0.2  # 车速阈值：0.2m/s
    for idx, segment in enumerate(risk_segments):
        time_info_list.append(launch_annotation(segment))
        if not segment:
            stop2go_duration_list.append(f"片段{idx+1}：无有效数据")
            continue
        
        scene = segment[0]["_traffic_launch"]
        start_base_time_ms = scene["release_ms"]
        velocity_over_time_ms = scene["move_ms"]
        # 计算起步响应时延
        if velocity_over_time_ms is not None:
            duration_seconds = (velocity_over_time_ms - start_base_time_ms) / 1000
            if duration_seconds < 0:
                duration_str = f"片段{idx+1}：早于规划解除停车 {-duration_seconds:.3f} 秒"
            elif duration_seconds <= MAX_DURATION_THRESHOLD:
                duration_str = f"片段{idx+1}：红绿灯起步耗时 {duration_seconds:.2f} 秒（从{start_base_time_ms:.0f}ms到{velocity_over_time_ms:.0f}ms，车速>{C_velocity_threshold}m/s）"
            else:
                duration_str = f"片段{idx+1}：耗时超过{MAX_DURATION_THRESHOLD}秒"
        else:
            duration_str = f"片段{idx+1}：未找到车速>{C_velocity_threshold}m/s的时间点（起始时间：{start_base_time_ms:.0f}ms）"
            duration_seconds = None

        if duration_seconds is not None and duration_seconds > MAX_DURATION_THRESHOLD:
            duration_str += f" [BadPoint time_ms={velocity_over_time_ms:.3f}]"
            case_statistics["Bad Case"] += 1
            case_statistics["Severity Score"] = max(
                case_statistics["Severity Score"],
                _cal_severity_score(duration_seconds, MAX_DURATION_THRESHOLD),
            )
        stop2go_duration_list.append(duration_str)
        print(f"📈 {duration_str}")

    if case_statistics["Bad Case"] > 0:
        check_result = True

    time_info_list.extend(stop2go_duration_list)

    return (check_result, time_info_list, case_statistics)

def _cal_severity_score(
    stop2go_delay_time: Optional[float],
    max_duration_threshold: float,
) -> float:
    C_cal_base = 3
    return max(0.0, (stop2go_delay_time - max_duration_threshold) / C_cal_base * 100.0)


def _find_velocity_over_threshold(chassis_paragraphs: List[Dict], start_time: float, threshold: float) -> Optional[float]:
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
        return None

    # 新增：连续2帧超过阈值才判定为有效（可调整帧数）
    consecutive_count = 0
    C_consecutive_frames = 2
    for chassis_para in post_switch_chassis:
        if chassis_para["vehicle_speed_average"] is not None and chassis_para["vehicle_speed_average"] > threshold:
            consecutive_count += 1
            if consecutive_count >= C_consecutive_frames:
                return chassis_para["timestamp_ms"]
        else:
            consecutive_count = 0  # 重置连续计数

    return None

def _find_risk_segments(comprehensive_frames: List[Dict]) -> List[List[Dict]]:
    return find_launches(
        comprehensive_frames,
        straight=lambda unp: not _is_non_straight_driving_scene(unp),
        stable=_is_set_speed_stable,
        primary=_is_primary_sequence_frame,
    )
