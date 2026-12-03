"""Offline following-stop comparison. All kinematic inputs use SI units."""
import numpy as np

from mining_common.calibration import FOLLOW_STOP_DYNAMICS as CAL


def required_braking(ego, front, gap, front_acc):
    delay = CAL["response_delay_s"]
    clearance = CAL["minimum_clearance_m"]
    ceiling = CAL["max_braking_mps2"]
    front_brake = max(0., -front_acc)
    horizon = max(5., delay + ego / CAL["min_braking_mps2"])
    # Closest approach occurs at a boundary or where the relative speed is zero.
    def clears(brake):
        ego_stop = delay + ego / brake
        front_stop = front / front_brake if front_brake else horizon
        boundaries = sorted({0., delay, min(front_stop, ego_stop), ego_stop})
        def gap_at(t):
            tf = min(t, front_stop)
            te = min(max(0., t-delay), ego/brake)
            return gap + front*tf - .5*front_brake*tf**2 - ego*min(t, delay) - ego*te + .5*brake*te**2
        if min(map(gap_at, boundaries)) < clearance:
            return False
        for left, right in zip(boundaries, boundaries[1:]):
            def relative_speed(t):
                return max(0., front-front_brake*t) - max(0., ego-brake*max(0., t-delay))
            a, b = relative_speed(left), relative_speed(right)
            if a < 0 < b and gap_at(left + (right-left)*(-a)/(b-a)) < clearance:
                return False
        return True
    if not clears(ceiling):
        return np.inf
    lo, hi = CAL["min_braking_mps2"], ceiling
    for _ in range(14):
        mid = (lo+hi)/2
        if clears(mid):
            hi = mid
        else:
            lo = mid
    return hi


def compare_follow_stop(rows, old_limit, peak, peak_time):
    """Rows contain (seconds, ego speed, front speed, gap, front acceleration, target, smooth ego acceleration)."""
    usable = []
    for row in rows:
        try:
            sample = tuple(map(float, row))
        except (TypeError, ValueError):
            continue
        if np.all(np.isfinite(sample)) and min(sample[1:4]) >= 0 and sample[5] > 0:
            usable.append(sample)
    samples = sorted({row[0]: row for row in usable if row[0] <= peak_time}.values())
    result = dict(old_limit=old_limit, actual_peak=peak, peak_time_s=peak_time)
    if (len(samples) < 3 or peak_time - samples[-1][0] > CAL["max_sample_gap_s"] or
            len({row[5] for row in samples}) != 1 or np.max(np.diff([row[0] for row in samples])) > CAL["max_sample_gap_s"]):
        return dict(result, status="无法评估：前车目标切换或信号缺失/未对齐")
    early = brake_start = None
    history = []
    risk_since = brake_since = None
    previous_front_acc = None
    for t, ego, front, gap, front_acc, _, acc in samples:
        history.append((t, front_acc))
        history = [(ts, a) for ts, a in history if t-ts <= CAL["front_filter_s"] + 1e-9]
        smooth_front = float(np.mean([a for _, a in history]))
        need = required_braking(ego, front, gap, smooth_front)
        risk = smooth_front <= CAL["front_brake_trigger_mps2"] or (ego-front > CAL["closing_speed_mps"] and need >= CAL["risk_braking_mps2"])
        if risk:
            # A distinct deepening of front braking starts another risk phase.
            if (early is not None and smooth_front <= min(CAL["front_phase_trigger_mps2"], early[2]-CAL["front_phase_step_mps2"])
                    and previous_front_acc is not None and smooth_front < previous_front_acc):
                early = risk_since = brake_start = None
            risk_since = risk_since or (t, need, smooth_front)
            if early is None and t-risk_since[0] >= CAL["risk_hold_s"] - 1e-9:
                early = risk_since
        else:
            risk_since = None
        if acc <= CAL["ego_brake_trigger_mps2"] and (early is None or t >= early[0]):
            brake_since = brake_since or (t, need)
            if brake_start is None and t-brake_since[0] >= CAL["risk_hold_s"] - 1e-9:
                brake_start = brake_since
        else:
            brake_since = None
        previous_front_acc = smooth_front
    if early is None:
        return dict(result, status="无法评估：无持续风险触发")
    result.update(risk_time_s=early[0], b_need_early=early[1],
                  brake_time_s=brake_start[0] if brake_start else None,
                  b_need_brake=brake_start[1] if brake_start else None)
    if not np.isfinite(early[1]) or (brake_start and not np.isfinite(brake_start[1])):
        return dict(result, status="制动需求超出评估范围")
    limit = -max(abs(old_limit), early[1] + CAL["margin_mps2"])
    return dict(result, new_limit=limit, old_bad=peak < old_limit, new_bad=peak < limit,
                late_review=bool(brake_start and brake_start[0] > early[0] and brake_start[1]-early[1] >= CAL["late_review_delta_mps2"]),
                status="已评估")


def format_comparison(values):
    return "[跟停双口径 " + ", ".join(
        f"{key}={value:.3f}" if isinstance(value, float) else f"{key}={value}"
        for key, value in values.items()) + "]"
