from pathlib import Path
import sys
import math

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from mining_common.stop_jerk import ControlSample, ChassisSample, UnpSample, detect_stop_times, analyze_event
from longitudinal_preprocessor import is_driver_override
from mining_common.jerk_screening import combined_jerk_events

METRIC_CATEGORY = "CPI"


def __run_haoran_data_run__(frames):
    control, chassis, active = {}, {}, {}
    for frame in frames:
        sources = frame.get("_stop_jerk_sources", {})
        for row in sources.get("control", []):
            value = row.get("acc_ego_real")
            if value is not None and math.isfinite(value) and abs(value) <= 50:
                control[row["timestamp_ms"]] = ControlSample(row["timestamp_ms"], row.get("acc_ref"), value)
        for row in sources.get("chassis", []):
            speed = row.get("vehicle_speed_average")
            if speed is not None and math.isfinite(speed):
                stationary = row.get("stationary")
                chassis[row["timestamp_ms"]] = ChassisSample(row["timestamp_ms"], speed, speed <= .15 if stationary is None else bool(stationary), is_driver_override(row))
        for row in sources.get("unp", []):
            state = row.get("frame_data", {}).get("NP_State", {})
            active[row["timestamp_ms"]] = UnpSample(row["timestamp_ms"], str(state.get("function", "")).upper() == "UNP")
    control = [control[t] for t in sorted(control)]
    chassis = [chassis[t] for t in sorted(chassis)]
    active = [active[t] for t in sorted(active)]
    primary = [f["unp_timestamp_ms"] for f in frames if f.get("_sequence_meta", {}).get("source_index", 0) == 0]
    primary_chassis = [row["timestamp_ms"] for frame in frames
                       if frame.get("_sequence_meta", {}).get("source_index", 0) == 0
                       for row in frame.get("_stop_jerk_sources", {}).get("chassis", [])]
    primary_end = max(primary_chassis or primary) if primary else None
    total, bad, details = 0, 0, []
    for stop in detect_stop_times(chassis):
        if primary_end is None or stop > primary_end:
            continue
        event, reason = analyze_event("MMT", Path("."), stop, control, chassis, active, acceleration_prefiltered=True)
        if event is None:
            details.append(f"[Excluded stop={stop:.3f}ms] {reason}")
            continue
        # Keep stop eligibility and CPI denominator; replace only the bad-case decision.
        actual = [s for s in control if event.start_time_ms <= s.t_ms <= stop]
        times = [(s.t_ms - actual[0].t_ms) / 1000.0 for s in actual]
        oscillations = combined_jerk_events(times, [s.acc_real for s in actual],
                                           [True] * len(actual), interface="Ax")
        event.bad = bool(oscillations)
        total += 1
        if event.bad:
            bad += 1
            for swing in oscillations:
                details.append(f"[BadPoint time_ms={actual[0].t_ms + 1000 * swing['start_timestamp']:.3f}]")
                details.append(f"[BadPoint time_ms={actual[0].t_ms + 1000 * swing['end_timestamp']:.3f}]")
            details.append(f"[刹停顿挫 stop_ms={stop:.3f}, start_ms={event.start_time_ms:.3f}, events={oscillations}]")
    return bool(bad), details, {"All Case Count": total, "Bad Case": bad, "Severity Score": 100.0 if bad else 0.0}
