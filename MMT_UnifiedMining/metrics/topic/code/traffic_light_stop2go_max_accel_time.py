from metrics.topic.code._traffic_light_launch import find_launches, launch_annotation
from acceleration_smoothing import smooth_samples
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

    # 新增：定义阈值
    MAX_ACCELERATION_THRESHOLD = 3.0  # 最大加速度阈值 3m/s²
    MAX_DURATION_THRESHOLD = 2.5      # 最大起步时间阈值 2.5秒

    #计算每一个片段的红绿灯起步的耗时 + 最大加速度
    C_velocity_threshold = 0.2  # 车速阈值：0.2m/s
    stop2go_delaytime = 0.0  # 初始化为数值，避免后续字符串比较 【关键】
    stop2go_maxaccel_time = None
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
        
        # 4.4 新增：计算当前片段内的最大加速度
        acceleration_result = _extract_acceleration_from_chassis(
            chassis_paragraphs, 
            start_base_time_ms, 
            end_base_time_ms  # 用片段结束时间限定加速度提取范围
        )
        if isinstance(acceleration_result, dict):
            max_acceleration = acceleration_result.get("max_acceleration")
            time_diff_ms = acceleration_result.get("time_diff_ms")
        else:
            max_acceleration, time_diff_ms = acceleration_result

        if time_diff_ms is not None and max_acceleration is not None:
            if max_acceleration < MAX_ACCELERATION_THRESHOLD:
                acc_str = f"片段{idx+1}：起步过程到达最大加速度{max_acceleration:.3f},耗时 {time_diff_ms:.3f} "
                stop2go_maxaccel_time = time_diff_ms
            else:
                acc_str = f"片段{idx+1}：加速数据异常（最大加速度{max_acceleration:.3f}≥阈值{MAX_ACCELERATION_THRESHOLD}）"
                stop2go_maxaccel_time = None
        else:
            acc_str = f"片段{idx+1}：未提取到有效加速度数据）"
            stop2go_maxaccel_time = None
        if stop2go_maxaccel_time is not None and not 1.0 <= stop2go_maxaccel_time <= 2.5:
            if isinstance(acceleration_result, dict):
                acc_str += f" [BadPoint time_ms={acceleration_result['max_acc_time_ms']:.3f}]"
            case_statistics["Bad Case"] += 1
            case_statistics["Severity Score"] = max(case_statistics["Severity Score"], _cal_severity_score(stop2go_maxaccel_time))


        acceleration_max_list.append(acc_str)
        print(f"🚀 {acc_str}")

    if case_statistics["Bad Case"] > 0:
        check_result = True
    time_info_list.extend(stop2go_duration_list)
    time_info_list.extend(acceleration_max_list)  # 新增：将加速度信息加入返回列表

    return (check_result, time_info_list, case_statistics)

def _cal_severity_score(stop2go_maxaccel_time: Optional[float]) -> float:
    C_min_acc = 1
    C_max_acc = 2.5

    C_cal_base = 2  #严重程度得分100分的越限基准
    if stop2go_maxaccel_time < C_min_acc:
        exceed_amount = C_min_acc - stop2go_maxaccel_time
    else:
        exceed_amount = stop2go_maxaccel_time - C_max_acc
    return abs(exceed_amount/C_cal_base)*100.0

# 新增：提取指定时间范围内的底盘加速度并计算最大值
def _extract_acceleration_from_chassis(
    chassis_paragraphs: List[Dict], 
    start_time_ms: float, 
    end_time_ms: float
) -> Tuple[Optional[float], int]:
    """
    从chassis数据中提取指定时间范围内的加速度，返回最大值和有效数据条数
    :param chassis_paragraphs: 解析后的底盘数据列表（含timestamp_ms和acceleration）
    :param start_time_ms: 时间范围起始（ms）
    :param end_time_ms: 时间范围结束（ms）
    :return: (最大加速度值, 有效数据条数)，无有效数据则返回(None, 0)
    """
    from metrics.topic.code.traffic_light_stop2go_max_accel import _extract_acceleration_from_chassis as peak

    value, _, timestamp = peak(chassis_paragraphs, start_time_ms, end_time_ms)
    if value is None or timestamp is None:
        return None, None
    return {
        "max_acceleration": value,
        "time_diff_ms": (timestamp - start_time_ms) / 1000.0,
        "start_move_time_ms": start_time_ms,
        "max_acc_time_ms": timestamp,
    }


def _find_risk_segments(comprehensive_frames: List[Dict]) -> List[List[Dict]]:
    return find_launches(
        comprehensive_frames,
        straight=lambda unp: not _is_non_straight_driving_scene(unp),
        stable=_is_set_speed_stable,
        primary=_is_primary_sequence_frame,
    )
