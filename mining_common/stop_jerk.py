"""Stop jerk algorithm ported verbatim from the supplied Ubuntu v12 reference.
Signal adapters live in each mining pipeline.
"""
from __future__ import annotations
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional
import numpy as np

DEFAULTS = {
    "lookback_s": 8.0,
    "alignment_tolerance_ms": 300.0,
    "stationary_speed_mps": 0.15,
    "stationary_hold_s": 0.50,
    "prior_moving_speed_mps": 1.00,
    "min_braking_duration_s": 0.80,
    "min_control_samples": 20,
    "unp_required_ratio": 0.95,
    "smooth_window_s": 0.30,
    "jerk_fit_window_s": 0.30,
    "error_threshold_mps2": 0.35,
    "residual_display_window_s": 1.20,
    "actual_swing_window_s": 1.0,
    "actual_swing_max_duration_s": 4.0,
    "actual_swing_min_duration_s": 0.50,
    "actual_swing_min_amplitude_mps2": 0.75,
    "actual_swing_jerk_deadband_mps3": 0.80,
    "actual_swing_min_direction_samples": 3,
    "actual_turn_flank_s": 0.45,
    "actual_turn_min_flank_mps2": 0.30,
    "actuator_target_context_s": 0.15,
    "control_max_gap_s": 0.15,
    "max_control_samples_per_event": 2000,
    "topic_folder_timeout_s": 60,
    "recheck_local_neighbors_per_side": 4,
    "topic_max_frame_chars": 2_000_000,
    "topic_max_frames_per_file": 100_000,
    "max_abs_input_acc_mps2": 50.0,
    "max_bad_case_plots_each_group": 30,
    "cross_folder_max_gap_s": 10.0,
}

@dataclass
class ControlSample:
    t_ms: float
    acc_ref: Optional[float]
    acc_real: float

@dataclass
class ChassisSample:
    t_ms: float
    speed: float
    stationary: bool
    override: bool

@dataclass
class UnpSample:
    t_ms: float
    active: bool

@dataclass
class Event:
    group: str
    folder: str
    stop_time_ms: float
    start_time_ms: float
    duration_s: float
    samples: int
    max_speed_mps: float
    unp_ratio: float
    bad: bool
    reason: str
    max_abs_error: Optional[float]
    max_jerk_mismatch: Optional[float]
    max_residual_peak_to_peak: Optional[float]
    longest_error_s: Optional[float]
    worst_time_before_stop_s: Optional[float]
    plot_path: str = ""
    actual_swing: Optional[tuple[float, float, float, float, float]] = None
    actuator_response: Optional[bool] = False
    actuator_reason: str = ""
    actuator_window: Optional[tuple[float, float]] = None
    signal_t: list[float] = field(default_factory=list, repr=False)
    signal_ref: list[float] = field(default_factory=list, repr=False)
    signal_real: list[float] = field(default_factory=list, repr=False)
    signal_error: list[float] = field(default_factory=list, repr=False)

def nearest(times: np.ndarray, t_ms: float, tolerance_ms: float) -> Optional[int]:
    index = int(np.searchsorted(times, t_ms))
    options = [idx for idx in (index - 1, index) if 0 <= idx < len(times)]
    if not options: return None
    best = min(options, key=lambda idx: abs(times[idx] - t_ms))
    return best if abs(times[best] - t_ms) <= tolerance_ms else None

def moving_average(times_s: np.ndarray, values: np.ndarray, window_s: float) -> np.ndarray:
    out = np.empty_like(values, dtype=float)
    half = window_s / 2.0
    left = 0
    right = 0
    for i, t in enumerate(times_s):
        while left < len(times_s) and times_s[left] < t - half - 1e-9: left += 1
        while right < len(times_s) and times_s[right] <= t + half + 1e-9: right += 1
        chunk = values[left:right]
        out[i] = float(np.mean(chunk[np.isfinite(chunk)])) if np.any(np.isfinite(chunk)) else np.nan
    return out

def longest_true_duration(times_s: np.ndarray, mask: np.ndarray, max_gap_s: float = 0.15) -> float:
    best = start = None
    previous = None
    duration = 0.0
    for t, active in zip(times_s, mask):
        if active and (previous is None or t - previous <= max_gap_s):
            start = t if start is None else start
            duration = max(duration, t - start)
        elif active:
            start = t
        else:
            start = None
        previous = t
    return float(duration)

def max_rolling_range(times_s: np.ndarray, values: np.ndarray, window_s: float) -> float:
    best = 0.0
    left = 0
    for right, t in enumerate(times_s):
        while times_s[left] < t - window_s: left += 1
        segment = values[left:right + 1]
        if len(segment) < 3: continue
        finite = segment[np.isfinite(segment)]
        if finite.size >= 2:
            best = max(best, float(np.ptp(finite)))
    return best

def detect_stop_times(chassis: list[ChassisSample]) -> list[float]:
    if not chassis: return []
    t = np.array([s.t_ms for s in chassis], dtype=float)
    speed = np.array([s.speed for s in chassis], dtype=float)
    stationary = np.array([s.stationary and s.speed <= DEFAULTS["stationary_speed_mps"] for s in chassis])
    result = []
    i = 0
    hold_ms = DEFAULTS["stationary_hold_s"] * 1000.0
    while i < len(t):
        if not stationary[i]: i += 1; continue
        j = i
        while j + 1 < len(t) and stationary[j + 1] and t[j + 1] - t[j] <= 300.0: j += 1
        if t[j] - t[i] >= hold_ms:
            prior = np.searchsorted(t, t[i] - DEFAULTS["lookback_s"] * 1000.0)
            if np.any(speed[prior:i] >= DEFAULTS["prior_moving_speed_mps"]): result.append(float(t[i]))
        i = j + 1
    return result

def fitted_jerk(times, acceleration):
    half = DEFAULTS["jerk_fit_window_s"] / 2
    left = np.searchsorted(times, times - half - 1e-9)
    right = np.searchsorted(times, times + half + 1e-9, side="right")
    jerk = np.full(len(times), np.nan)
    for index, (lo, hi) in enumerate(zip(left, right)):
        window = times[lo:hi]
        if len(window) < 3 or window[-1] - window[0] < half - 1e-9:
            continue
        centered = window - window.mean()
        jerk[index] = np.dot(centered, acceleration[lo:hi]) / np.dot(centered, centered)
    return jerk

def oscillation_windows(times, acceleration, jerk, *, local_turn=True):
    """Yield supported short oscillations on one acceleration signal."""
    deadband = DEFAULTS["actual_swing_jerk_deadband_mps3"]
    count = DEFAULTS["actual_swing_min_direction_samples"]
    signs = (jerk > deadband).astype(int) - (jerk < -deadband).astype(int)
    edges = np.r_[0, np.flatnonzero(np.diff(signs)) + 1, len(signs)]
    phases = [(left, end - 1, signs[left]) for left, end in zip(edges, edges[1:])
              if end - left >= count and signs[left] != 0]
    amplitude_window = DEFAULTS["actual_swing_window_s"]
    max_duration = DEFAULTS["actual_swing_max_duration_s"]
    for (left, first_end, first_sign), (second_start, right, second_sign) in zip(phases, phases[1:]):
        if first_sign == second_sign:
            continue
        if times[second_start + count - 1] - times[first_end - count + 1] > max_duration:
            continue
        if times[right] - times[left] > max_duration:
            # Keep both supported directions when narrowing a long candidate.
            left = max(left, int(np.searchsorted(times, times[second_start + count - 1] - max_duration)))
            right = min(right, int(np.searchsorted(times, times[left] + max_duration, side="right")) - 1)
        if times[right] - times[left] <= DEFAULTS["actual_swing_min_duration_s"]:
            continue
        if local_turn:
            turn = first_end + int(np.argmax(first_sign * acceleration[first_end:second_start + 1]))
            flank = DEFAULTS["actual_turn_flank_s"]
            first = max(left, np.searchsorted(times, times[turn] - flank - 1e-9))
            last = min(right + 1, np.searchsorted(times, times[turn] + flank + 1e-9, side="right"))
            incoming = np.max(first_sign * (acceleration[turn] - acceleration[first:turn + 1]))
            outgoing = np.max(first_sign * (acceleration[turn] - acceleration[turn:last]))
            if min(incoming, outgoing) < DEFAULTS["actual_turn_min_flank_mps2"]:
                continue
        best = None
        for start in range(left, right + 1):
            end = min(right + 1, np.searchsorted(times, times[start] + amplitude_window + 1e-9, side="right"))
            chunk = acceleration[start:end]
            low = start + int(np.argmin(chunk))
            high = start + int(np.argmax(chunk))
            amplitude = float(acceleration[high] - acceleration[low])
            if amplitude >= DEFAULTS["actual_swing_min_amplitude_mps2"] and (best is None or amplitude > best[-1]):
                best = (times[left], times[right], times[low], times[high], amplitude)
        if best is not None:
            yield best

def acceleration_oscillation_events(times, acceleration, valid):
    """Use the stop-jerk waveform rule within each uninterrupted eligible span.

    Input times are seconds. Scene masks and gaps split spans before smoothing,
    so an excluded sample cannot influence an adjacent valid scene.
    """
    times = np.asarray(times, dtype=float)
    acceleration = np.asarray(acceleration, dtype=float)
    valid = np.asarray(valid, dtype=bool)
    if times.shape != acceleration.shape or times.shape != valid.shape:
        raise ValueError("Oscillation inputs must have matching shapes")
    eligible = valid & np.isfinite(times) & np.isfinite(acceleration)
    events = []
    start = 0
    while start < len(times):
        if not eligible[start]:
            start += 1
            continue
        end = start + 1
        while end < len(times) and eligible[end] and 0 < times[end] - times[end - 1] <= DEFAULTS["control_max_gap_s"] + 1e-9:
            end += 1
        if end - start >= 3:
            axis = times[start:end] - times[start]
            smoothed = moving_average(axis, acceleration[start:end], DEFAULTS["smooth_window_s"])
            jerk = fitted_jerk(axis, smoothed)
            for left, right, low, high, amplitude in oscillation_windows(axis, smoothed, jerk):
                first = start + int(np.searchsorted(axis, left - 1e-9))
                last = start + int(np.searchsorted(axis, right + 1e-9, side="right")) - 1
                events.append({
                    "start_index": first, "end_index": last,
                    "start_timestamp": float(times[first]), "end_timestamp": float(times[last]),
                    "duration": float(times[last] - times[first]), "sample_count": last - first + 1,
                    "amplitude": amplitude, "sign_flips": 1,
                    "low_time_s": float(times[start] + low), "high_time_s": float(times[start] + high),
                    "severity": amplitude / DEFAULTS["actual_swing_min_amplitude_mps2"] * 100,
                    "detection_type": "stop_jerk_waveform",
                })
        start = end
    return events


def classify_actuator_response(times, ref, ref_smoothed, ref_jerk, swings):
    """A confirmed actual oscillation with no target oscillation in its local window."""
    if not swings:
        return False, "实际减速度未达到短时振荡门槛", None
    pad = DEFAULTS["actuator_target_context_s"]
    unknown = False
    for start, end, *_ in sorted(swings, key=lambda window: window[-1], reverse=True):
        window = slice(np.searchsorted(times, start - pad - 1e-9),
                       np.searchsorted(times, end + pad + 1e-9, side="right"))
        if not np.all(np.isfinite(ref[window])):
            unknown = True
            continue
        if next(oscillation_windows(times[window], ref_smoothed[window], ref_jerk[window]), None) is None:
            return True, "实际振荡，目标同期未达到短时振荡门槛", (start, end)
    if unknown:
        return None, "至少一段实际振荡的同期目标数据不完整", None
    return False, "每段实际振荡的同期目标也达到短时振荡门槛", None

def analyze_event(group: str, folder: Path, stop_ms: float, control: list[ControlSample],
                  chassis: list[ChassisSample], unp: list[UnpSample], *,
                  saved_start_ms: Optional[float] = None,
                  manual_bad: Optional[bool] = None) -> tuple[Optional[Event], str]:
    lookback_ms = DEFAULTS["lookback_s"] * 1000.0
    start_ms = stop_ms - lookback_ms
    if saved_start_ms is not None:
        start_ms = max(start_ms, saved_start_ms - 0.0011)
    selected = [s for s in control if start_ms <= s.t_ms <= stop_ms]
    if not DEFAULTS["min_control_samples"] <= len(selected) <= DEFAULTS["max_control_samples_per_event"]:
        return None, "制动区间控制信号样本数异常"
    if any(b.t_ms - a.t_ms > DEFAULTS["control_max_gap_s"] * 1000 for a, b in zip(selected, selected[1:])):
        return None, "制动区间控制信号断帧"
    if stop_ms - selected[-1].t_ms > DEFAULTS["control_max_gap_s"] * 1000:
        return None, "停车时刻前控制信号缺失"
    if (selected[-1].t_ms - selected[0].t_ms) / 1000.0 < DEFAULTS["min_braking_duration_s"]: return None, "制动过程过短"

    unp_times = np.array([s.t_ms for s in unp], dtype=float)
    chassis_times = np.array([s.t_ms for s in chassis], dtype=float)
    if not len(unp_times): return None, "缺少可解析 UNP 状态"
    eligible, overrides = [], []
    for sample in selected:
        ui = nearest(unp_times, sample.t_ms, DEFAULTS["alignment_tolerance_ms"])
        ci = nearest(chassis_times, sample.t_ms, DEFAULTS["alignment_tolerance_ms"])
        eligible.append(ui is not None and unp[ui].active)
        overrides.append(ci is None or chassis[ci].override)
    unp_ratio = sum(eligible) / len(eligible)
    if unp_ratio < DEFAULTS["unp_required_ratio"]: return None, "UNP 覆盖不足或未开启"
    if any(overrides): return None, "存在 override 或底盘无法对齐"

    t_abs = np.array([s.t_ms for s in selected], dtype=float)
    t = (t_abs - stop_ms) / 1000.0
    ref = np.array([s.acc_ref for s in selected], dtype=float)
    real = np.array([s.acc_real for s in selected], dtype=float)
    ref_s = moving_average(t, ref, DEFAULTS["smooth_window_s"])
    real_s = moving_average(t, real, DEFAULTS["smooth_window_s"])
    error = real_s - ref_s
    jerk_ref = fitted_jerk(t, ref_s)
    jerk_real = fitted_jerk(t, real_s)
    mismatch = np.abs(jerk_real - jerk_ref)
    error_mask = np.abs(error) >= DEFAULTS["error_threshold_mps2"]
    longest = longest_true_duration(t, error_mask)
    finite_mismatch = mismatch[np.isfinite(mismatch)]
    max_mismatch = float(finite_mismatch.max()) if finite_mismatch.size else None
    has_reference = np.any(np.isfinite(error))
    max_error = float(np.nanmax(np.abs(error))) if has_reference else None
    peak_to_peak = max_rolling_range(t, error, DEFAULTS["residual_display_window_s"]) if has_reference else None
    swings = list(oscillation_windows(t, real_s, jerk_real))
    if manual_bad is False:
        swings = []
    elif manual_bad is True and not swings:
        swings = list(oscillation_windows(t, real_s, jerk_real, local_turn=False))
    swing = max(swings, key=lambda window: window[-1], default=None)
    bad = manual_bad if manual_bad is not None else swing is not None
    reason = "实际减速度短时振荡" if bad else "实际减速度未达到短时振荡门槛"
    worst_time = float(t[np.nanargmax(np.abs(error))]) if has_reference else None
    event = Event(group, str(folder), stop_ms, selected[0].t_ms, (selected[-1].t_ms-selected[0].t_ms)/1000.0, len(selected), max((s.speed for s in chassis if selected[0].t_ms <= s.t_ms <= stop_ms), default=0.0), unp_ratio, bad, reason, max_error, max_mismatch, peak_to_peak, longest if has_reference else None, worst_time, signal_t=t.tolist(), signal_ref=ref_s.tolist(), signal_real=real_s.tolist(), signal_error=error.tolist())
    event.actual_swing = swing
    event.actuator_response, event.actuator_reason, event.actuator_window = classify_actuator_response(
        t, ref, ref_s, jerk_ref, swings)
    if manual_bad is not None:
        event.reason = "人工复核为顿挫" if manual_bad else "人工复核为正常刹停"
        if manual_bad and not swings:
            event.actuator_response = None
            event.actuator_reason = "已人工确认总顿挫，自动波动区间待复核"
    return event, ""
