from __future__ import annotations

import time
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any

from signal_lib import FolderSession, mask_to_segments
from longitudinal_preprocessor import is_front_clear, with_leadone_candidate
from metrics.can.code.acc_unreasonable_low_speed_count import (
    _find_topic_file, _nearest_frame, _normalize_source_folders, _parse_fusion_object_file,
    _parse_unp_planning_file,
    _frames_on_can_clock,
    _uses_recorded_can_clock,
)


METRIC_CATEGORY = "MPI"
SPEED_SIGNAL = "PPEI_Vehicle_Speed_and_Distance_209_M1.IVehSpdAvgDrvn_1"
SET_SPEED_SIGNAL = "Adaptive_Cruise_Disp_Stat.IACCDrvrSeltdSpd"
ACC_ACTIVE_SIGNAL = "Adaptive_Cruise_Disp_Stat.IACCAct376"
PEDAL_OVERRIDE_SIGNAL = "PPEI_Propulsion_General_Data_1_0C2_M.IAccPdlOvrrdAtv"

DEFAULT_TARGET_BAND_KPH = 1.5
DEFAULT_MIN_SCENE_DURATION_SECONDS = 8.0
DEFAULT_STABLE_RANGE_KPH = 2.0
DEFAULT_REACH_MARGIN_KPH = 0.0

BIAS_X = [0.0, 40.0, 80.0, 120.0, 200.0, 300.0]
BIAS_Y = [1.0, 1.075, 1.052, 1.045, 1.039, 1.036]

REQUIRED_SIGNALS = [
    SPEED_SIGNAL,
    SET_SPEED_SIGNAL,
    ACC_ACTIVE_SIGNAL,
    PEDAL_OVERRIDE_SIGNAL,
]

SIGNAL_KEYS = {
    "speed": REQUIRED_SIGNALS[0],
    "set_speed": REQUIRED_SIGNALS[1],
    "acc_active": REQUIRED_SIGNALS[2],
    "pedal_override": REQUIRED_SIGNALS[3],
}


def __run_haoran_data_run__(folder_context: dict[str, Any]) -> tuple[bool, list[str], dict[str, Any]]:
    start_time = time.time()
    result_lines: list[str] = []
    stats: dict[str, Any] = {
        "All Case Count": 0,
        "Bad Case": 0,
        "Severity Score": 0.0,
    }

    session = folder_context.get("session")
    if session is None:
        result_lines.append("当前文件夹下未找到可处理的H5文件")
        result_lines.insert(0, f"【运算总耗时】: {time.time() - start_time:.4f} 秒")
        return False, result_lines, stats

    result = analyze_acc_set_speed_reach(
        session, folder_path=folder_context.get("context_folder_paths") or [folder_context.get("folder_path")],
    )
    if result.get("skip_reason"):
        result_lines.append("设速到达未统计：" + str(result["skip_reason"]))
    all_case_count = int(result["all_case_count"])
    bad_case_count = int(result["bad_case_count"])
    severity_score = float(result["severity_score"])

    stats["All Case Count"] = all_case_count
    stats["Bad Case"] = bad_case_count
    stats["Severity Score"] = severity_score

    result_lines.append(
        f"[ACC Set Speed Reach] file={Path(session.primary_h5_file).name}, all_case_count={all_case_count}, "
        f"bad_case_count={bad_case_count}, severity_score={severity_score:.3f}"
    )
    for scene in result["scenes"]:
        result_lines.append(
            f"[Scene start={scene['start_timestamp']:.3f}, end={scene['end_timestamp']:.3f}, "
            f"duration={scene['duration']:.3f}, set_speed={scene['set_speed']:.1f}, "
            f"max_display_speed={scene['max_display_speed']:.1f}, display_range={scene['display_range']:.1f}, "
            f"reached={scene['reached']}, severity={scene['severity']:.3f}]"
        )

    total_time = time.time() - start_time
    result_lines.insert(0, f"【运算总耗时】: {total_time:.4f} 秒")
    return bad_case_count > 0, result_lines, stats


def analyze_acc_set_speed_reach(
    session_or_h5_path: FolderSession | str | Path,
    target_band_kph: float = DEFAULT_TARGET_BAND_KPH,
    min_scene_duration_seconds: float = DEFAULT_MIN_SCENE_DURATION_SECONDS,
    stable_range_kph: float = DEFAULT_STABLE_RANGE_KPH,
    reach_margin_kph: float = DEFAULT_REACH_MARGIN_KPH,
    folder_path: str | Path | list[str | Path] | None = None,
) -> dict[str, object]:
    session = session_or_h5_path if isinstance(session_or_h5_path, FolderSession) else FolderSession(session_or_h5_path)
    start_timestamp, end_timestamp = session.common_time_range(REQUIRED_SIGNALS)
    fusion_frames = []
    unp_frames = []
    for folder in _normalize_source_folders(folder_path, Path(session.primary_h5_file).parent):
        unp_file = _find_topic_file(folder, ["_unp_planning_info.txt"], ["unp_planning_info"])
        if unp_file is not None:
            unp_frames.extend(_parse_unp_planning_file(unp_file))
        fusion_file = _find_topic_file(
            folder, ["_perception_fusion_object_auto.txt", "_perception_fusion_object.txt"],
            ["perception_fusion_object"],
        )
        if fusion_file is not None:
            fusion_frames.extend(_parse_fusion_object_file(fusion_file))
    fusion_sensor_frames = sorted(fusion_frames, key=lambda frame: frame["timestamp_ms"])
    fusion_sensor_times = [frame["timestamp_ms"] for frame in fusion_sensor_frames]
    fusion_frames = _frames_on_can_clock(fusion_frames, start_timestamp)
    if not fusion_frames:
        result = _empty_result(start_timestamp, end_timestamp)
        result["skip_reason"] = "missing fusion object file or no parseable fusion frames"
        return result
    fusion_times = [float(frame["timestamp_ms"]) for frame in fusion_frames]
    unp_frames = _frames_on_can_clock(unp_frames, start_timestamp)
    unp_times = [float(frame["timestamp_ms"]) for frame in unp_frames]
    if not unp_frames:
        print("警告：设速到达缺少UNP规划数据，仅使用原位置前车候选")

    axis, speed_raw = session.get_signal_slice(SIGNAL_KEYS["speed"], start_timestamp, end_timestamp)
    if len(axis) < 2:
        return _empty_result(start_timestamp, end_timestamp)

    actual_speed = [float(value) for value in speed_raw]
    display_speed = [_display_speed_from_actual(speed) for speed in actual_speed]
    set_speed_raw = [float(value) for value in session.sample_signal_to_axis(SIGNAL_KEYS["set_speed"], axis, method="nearest", start_timestamp=start_timestamp, end_timestamp=end_timestamp)]
    set_speed = [_display_speed_from_actual(speed) for speed in set_speed_raw]
    acc_active = session.sample_signal_to_axis(SIGNAL_KEYS["acc_active"], axis, method="nearest", start_timestamp=start_timestamp, end_timestamp=end_timestamp)
    pedal_override = session.sample_signal_to_axis(SIGNAL_KEYS["pedal_override"], axis, method="nearest", start_timestamp=start_timestamp, end_timestamp=end_timestamp)

    base_mask = []
    matched_count = 0
    missing_unp_count = 0
    for timestamp, acc_on, override, selected_speed_raw in zip(axis, acc_active, pedal_override, set_speed_raw):
        fusion, _gap = _nearest_frame(fusion_frames, fusion_times, float(timestamp) * 1000.0, 300.0)
        unp, _ = _nearest_frame(unp_frames, unp_times, float(timestamp) * 1000.0, 300.0)
        if unp and unp.get("fusion_meta_ms") is not None:
            fusion, _gap = _nearest_frame(fusion_sensor_frames, fusion_sensor_times, unp["fusion_meta_ms"], 300.0)
        fusion_matches_can = False
        if fusion is not None:
            fusion_time_ms = (fusion["recorded_time_ms"] if _uses_recorded_can_clock(fusion, start_timestamp)
                              else fusion["timestamp_ms"])
            fusion_matches_can = abs(fusion_time_ms - float(timestamp) * 1000.0) <= 300.0
        if fusion_matches_can:
            matched_count += 1
        if unp_frames and unp is None:
            missing_unp_count += 1
        front_clear = (
            fusion_matches_can
            and (not unp_frames or unp is not None)
            and is_front_clear(
                with_leadone_candidate(fusion, unp.get("leadone_info") if unp else None)
            )
        )
        base_mask.append(
            _as_bool(acc_on) and not _as_bool(override) and float(selected_speed_raw) > 0.0 and front_clear
        )
    if missing_unp_count:
        print(f"警告：设速到达有 {missing_unp_count} 个采样点未匹配到300ms以内的UNP数据，已排除")
    if not matched_count:
        result = _empty_result(start_timestamp, end_timestamp)
        result["skip_reason"] = "no fusion frames within 300 ms of CAN samples"
        return result
    near_mask = [
        is_base and abs(disp_speed - selected_speed) <= target_band_kph
        for is_base, disp_speed, selected_speed in zip(base_mask, display_speed, set_speed)
    ]

    scenes = []
    bad_case_count = 0
    severity_score = 0.0
    for segment in mask_to_segments(axis, near_mask):
        if segment.duration < min_scene_duration_seconds:
            continue
        start_index = segment.start_index
        end_index = segment.end_index
        display_window = display_speed[start_index : end_index + 1]
        set_speed_window = set_speed[start_index : end_index + 1]
        if not display_window or not set_speed_window:
            continue

        display_range = max(display_window) - min(display_window)
        set_speed_range = max(set_speed_window) - min(set_speed_window)
        if display_range > stable_range_kph or set_speed_range > 1e-6:
            continue

        scene_set_speed = sum(set_speed_window) / len(set_speed_window)
        max_display_speed = max(display_window)
        reached = any(speed_value >= scene_set_speed - reach_margin_kph for speed_value in display_window)
        severity = 0.0 if reached else max(scene_set_speed - max_display_speed, 0.0)
        if not reached:
            bad_case_count += 1
            severity_score = max(severity_score, severity)

        scenes.append(
            {
                "start_timestamp": segment.start_timestamp,
                "end_timestamp": segment.end_timestamp,
                "duration": segment.duration,
                "sample_count": segment.sample_count,
                "set_speed": scene_set_speed,
                "max_display_speed": max_display_speed,
                "display_range": display_range,
                "reached": reached,
                "severity": severity,
            }
        )

    return {
        "metric_name": "acc_set_speed_reach",
        "all_case_count": len(scenes),
        "bad_case_count": bad_case_count,
        "severity_score": round(severity_score, 3),
        "start_timestamp": start_timestamp,
        "end_timestamp": end_timestamp,
        "parameters": {
            "target_band_kph": target_band_kph,
            "min_scene_duration_seconds": min_scene_duration_seconds,
            "stable_range_kph": stable_range_kph,
            "reach_margin_kph": reach_margin_kph,
        },
        "scenes": scenes,
    }


def _display_speed_from_actual(actual_speed: float) -> int:
    bias = _speed_bias_factor(actual_speed)
    display_speed = actual_speed * bias
    return _round_half_up(display_speed, 0)


def _speed_bias_factor(actual_speed: float) -> float:
    speed = max(float(actual_speed), 0.0)
    if speed <= BIAS_X[0]:
        return BIAS_Y[0]
    if speed >= BIAS_X[-1]:
        return BIAS_Y[-1]
    for index in range(1, len(BIAS_X)):
        if speed <= BIAS_X[index]:
            x0 = BIAS_X[index - 1]
            x1 = BIAS_X[index]
            y0 = BIAS_Y[index - 1]
            y1 = BIAS_Y[index]
            slope = (y1 - y0) / (x1 - x0)
            value = slope * (speed - x0) + y0
            return _round_half_up(value, 3)
    return BIAS_Y[-1]


def _round_half_up(value: float, digits: int) -> float:
    quantize_str = '1' if digits == 0 else '1.' + ('0' * digits)
    decimal_value = Decimal(str(value)).quantize(Decimal(quantize_str), rounding=ROUND_HALF_UP)
    rounded = float(decimal_value)
    return int(rounded) if digits == 0 else rounded


def _empty_result(start_timestamp: float, end_timestamp: float) -> dict[str, object]:
    return {
        "metric_name": "acc_set_speed_reach",
        "all_case_count": 0,
        "bad_case_count": 0,
        "severity_score": 0.0,
        "start_timestamp": start_timestamp,
        "end_timestamp": end_timestamp,
        "scenes": [],
        "parameters": {
            "target_band_kph": DEFAULT_TARGET_BAND_KPH,
            "min_scene_duration_seconds": DEFAULT_MIN_SCENE_DURATION_SECONDS,
            "stable_range_kph": DEFAULT_STABLE_RANGE_KPH,
            "reach_margin_kph": DEFAULT_REACH_MARGIN_KPH,
        },
    }


def _as_bool(value: object) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    text = str(value).strip().lower()
    return text not in {"0", "false", "none", ""}
