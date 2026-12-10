from pathlib import Path
import sys
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from mining_common.stop_jerk import ControlSample, ChassisSample, UnpSample, detect_stop_times, analyze_event
from metric_utils import BaseMetric, Segment, event_from_segment, result_from_events
from mining_common.jerk_screening import repeated_jerk_events


class StopJerkMetric(BaseMetric):
    name = "stop_jerk"
    category = "CPI"
    uses_h5_stitching = True
    required_fields = ("time_s", "acceleration", "ego_speed_mps", "stationary_flag", "acc_active_flag", "pedal_override_flag")

    def evaluate(self, frame):
        t = frame.time_s * 1000.0
        control = [ControlSample(float(ts), None, float(a)) for ts, a in zip(t, frame.col("acceleration")) if np.isfinite(a) and abs(a) <= 50]
        chassis = [ChassisSample(float(ts), float(v), bool(s), bool(o)) for ts, v, s, o in zip(t, frame.col("ego_speed_mps"), frame.col("stationary_flag"), frame.col("pedal_override_flag")) if np.isfinite(v)]
        active = [UnpSample(float(ts), bool(a)) for ts, a in zip(t, frame.col("acc_active_flag"))]
        primary_end = t[(frame.primary_length or frame.length) - 1]
        total, events = 0, []
        for stop in detect_stop_times(chassis):
            if stop > primary_end:
                continue
            event, reason = analyze_event("J6B", Path(frame.source_path), stop, control, chassis, active, acceleration_prefiltered=True)
            if event is None:
                continue
            total += 1
            start = int(np.searchsorted(t, event.start_time_ms))
            end = min(frame.length - 1, int(np.searchsorted(t, stop)))
            oscillations = repeated_jerk_events(frame.time_s[start:end+1], frame.col("acceleration")[start:end+1],
                                               np.ones(end-start+1,bool), j6b_oscillation=True)
            if oscillations:
                strongest = max(oscillations, key=lambda swing: swing["severity"])
                segment = Segment(start + strongest["start_index"], start + strongest["end_index"])
                events.append(event_from_segment(frame, segment, strongest["severity"],
                    "刹停顿挫：连续≥2个完整周期且强度校验通过", {"stop_time_s": stop / 1000, "oscillations": oscillations}))
        return result_from_events(self.name, self.category, frame, total, events)


def create_metric():
    return StopJerkMetric()
