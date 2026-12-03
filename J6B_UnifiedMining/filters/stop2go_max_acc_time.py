from __future__ import annotations

from typing import List

from metric_utils import BaseMetric, MetricEvent, MetricResult, event_from_segment, find_scene_segments, measure_segment, result_from_events, severity_outside, within_bounds
from metric_utils import road_excitation_clear_segments
from signal_preprocessor import SignalFrame


from pathlib import Path as CalibrationPath
import sys as calibration_sys
calibration_sys.path.insert(0, str(CalibrationPath(__file__).resolve().parents[2]))
from mining_common.calibration import powertrain_threshold


class Stop2goMaxAccTimeMetric(BaseMetric):
    name = "stop2go_max_acc_time"
    category = "CPI"
    required_fields = ("time_s", "acceleration_total")
    scene = "stop2go"
    measure = "max_acc_time"
    lower = None
    upper = 4.0
    severity_base = 2.0
    bad_when_missing = False

    def evaluate(self, frame: SignalFrame) -> MetricResult:
        segments = find_scene_segments(frame, self.scene)
        segments = road_excitation_clear_segments(frame, segments)
        events: List[MetricEvent] = []
        measured = 0
        for seg in segments:
            value, value_time, extra = measure_segment(frame, seg, self.measure, smooth_acceleration=True)
            if value is None:
                if self.bad_when_missing:
                    events.append(event_from_segment(frame, seg, 100.0, "%s missing" % self.measure, extra))
                continue
            measured += 1
            lower = self.lower
            upper = powertrain_threshold("stop2go_max_acc_time", "J6B", self.powertrain_type)
            if self.measure == "min_acc_dynamic":
                lower = extra.get("dynamic_lower", lower)
            if self.measure == "curvature_min_speed":
                lower = extra.get("lower_bound")
                upper = extra.get("upper_bound")
            if within_bounds(value, lower, upper):
                continue
            severity = severity_outside(value, lower, upper, self.severity_base)
            extra = dict(extra)
            extra.update(screening_measure=self.measure, screening_value=value, screening_lower=lower, screening_upper=upper)
            extra[self.measure] = round(float(value), 6)
            if value_time is not None:
                extra["value_time_s"] = round(float(value_time), 3)
            events.append(
                event_from_segment(
                    frame,
                    seg,
                    severity,
                    "%s=%.6f outside [%s, %s]" % (self.measure, value, lower, upper),
                    extra,
                )
            )
        total_cases = len(segments) if segments else measured
        return result_from_events(self.name, self.category, frame, total_cases, events)


def create_metric() -> BaseMetric:
    return Stop2goMaxAccTimeMetric()
