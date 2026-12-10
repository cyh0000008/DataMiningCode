"""Resolve reported problem times to the original UNP Planning message stamps."""
import re
from pathlib import Path

from can_unp_gate import MATCH_TOLERANCE_MS
from metrics.can.code.acc_unreasonable_low_speed_count import (
    _find_topic_file, _nearest_frame, _parse_unp_planning_file, _uses_recorded_can_clock,
)


def format_unp_problem_timestamps(details, folders, pipeline_type, can_origin):
    from bad_case_signal_plots import problem_annotations

    detail = "; ".join(map(str, details))
    spans, points = problem_annotations(detail, pipeline_type, 0.0)
    if pipeline_type == "can":
        points.extend(start for start, _ in spans)
        if not points:
            points.extend(float(value) for value in re.findall(
                r"\[Scene\s+start=([\d.]+)", detail
            ))
    if not points:
        return "unp_planning timestamp_ms=无法定位（指标未记录问题时刻）"

    frames = []
    for folder in folders:
        path = _find_topic_file(Path(folder), ["_unp_planning_info.txt", "_unp_planning.txt"],
                                ["unp_planning_info"])
        if path is None:
            path = _find_topic_file(Path(folder), [], ["unp", "planning"])
        if path is not None:
            try:
                frames.extend(_parse_unp_planning_file(path))
            except (OSError, ValueError):
                continue
    aligned = sorted((
        (float(frame["recorded_time_ms"] if _uses_recorded_can_clock(frame, can_origin)
               else frame["timestamp_ms"]), float(frame["timestamp_ms"]))
        for frame in frames
    ))
    axis = [time for time, _ in aligned]
    matches = []
    for point in sorted(set(points)):
        frame, _ = _nearest_frame(aligned, axis, point * 1000, MATCH_TOLERANCE_MS)
        stamp = f"{frame[1]:.6f}" if frame is not None else f"未匹配（问题时刻 {point:.3f}s）"
        if stamp not in matches:
            matches.append(stamp)
    return "unp_planning timestamp_ms=" + "、".join(matches)
