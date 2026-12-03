"""Review J6B heavy braking against the observed target before braking."""
import numpy as np

from mining_common.calibration import J6B_HEAVY_BRAKE_NECESSITY as CAL
from mining_common.follow_stop_shadow import required_braking


def review_heavy_brake(frame, event_start, min_acc):
    fields = ("ego_speed_mps", "front_velocity_abs", "front_range", "front_accel", "front_target_id")
    if any(not frame.has(name) for name in fields):
        return {"necessary": False, "reason": "双车信号缺失"}

    times = frame.time_s
    raw = frame.col("acceleration")
    onset = event_start
    while (onset > 0 and times[event_start] - times[onset - 1] <= CAL["onset_lookback_s"]
           and 0 < times[onset] - times[onset - 1] <= CAL["max_sample_gap_s"]
           and raw[onset - 1] <= CAL["onset_threshold_mps2"]):
        onset -= 1
    start = int(np.searchsorted(times, times[onset] - CAL["evidence_window_s"]))
    window = slice(start, onset)
    ego, front, gap, front_acc, target = (frame.col(name)[window] for name in fields)
    front_valid = frame.col("front_valid", 0)[window] == 1
    cutin = frame.col("cutin_valid", 0)[window] == 1
    valid = (np.isfinite(ego) & np.isfinite(front) & np.isfinite(gap) & np.isfinite(front_acc)
             & np.isfinite(target) & (ego > 0) & (front >= 0) & (gap > 0) & (target > 0)
             & (front_valid | cutin))
    # Use the contiguous suffix for the currently tracked target only.
    first = len(target)
    while (first > 0 and valid[first - 1] and target[first - 1] == target[-1]
           and 0 < times[start + first] - times[start + first - 1] <= CAL["max_sample_gap_s"]):
        first -= 1
    if first == len(target) or times[onset - 1] - times[start + first] < CAL["minimum_evidence_s"] - 1e-9:
        return {"necessary": False, "reason": "制动前缺少连续同目标证据"}

    demand = []
    for index in range(first, len(target)):
        # Causal mean, restricted to this target. Ignore predicted acceleration.
        acceleration = float(np.mean(front_acc[first:index + 1]))
        demand.append(required_braking(ego[index], front[index], gap[index], acceleration))
    needed = min(demand)
    necessary = (all(np.isfinite(demand)) and needed >= CAL["minimum_demand_mps2"]
                 and abs(min_acc) <= needed + CAL["peak_margin_mps2"])
    return {
        "necessary": bool(necessary),
        "reason": "Cut-in" if np.any(cutin[first:]) else "跟车",
        "required_braking_mps2": float(needed) if np.isfinite(needed) else None,
        "brake_review_time_s": float(times[onset]),
        "target_id": float(target[-1]),
        "gap_m": float(gap[-1]),
        "closing_speed_mps": float(ego[-1] - front[-1]),
    }
