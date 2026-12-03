from __future__ import annotations

from typing import List

from metric_utils import BaseMetric, MetricEvent, MetricResult, event_from_segment, find_scene_segments, measure_segment, result_from_events, severity_outside, within_bounds
from metric_utils import road_excitation_clear_segments
from signal_preprocessor import SignalFrame


from pathlib import Path as CalibrationPath
import sys as calibration_sys
calibration_sys.path.insert(0, str(CalibrationPath(__file__).resolve().parents[2]))
from mining_common.calibration import PROFILE_SCREENING


class SlopeNoFrntAccMetric(BaseMetric):
    name = "slope_no_frnt_acc"
    category = "CPI"
    required_fields = ("time_s", "acceleration_total")
    scene = "slope_no_front"
    measure = "max_abs_smoothed_acc"
    lower = None
    upper = PROFILE_SCREENING["slope_no_frnt_acc"]["J6B"]
    severity_base = 1.0
    bad_when_missing = False

    def evaluate(self, frame: SignalFrame) -> MetricResult:
        segments = find_scene_segments(frame, self.scene, powertrain_type=self.powertrain_type)
        segments = road_excitation_clear_segments(frame, segments)
        events: List[MetricEvent] = []
        measured = 0
        for seg in segments:
            value, value_time, extra = measure_segment(frame, seg, self.measure)
            if value is None:
                if self.bad_when_missing:
                    events.append(event_from_segment(frame, seg, 100.0, "%s missing" % self.measure, extra))
                continue
            measured += 1
            lower = self.lower
            upper = self.upper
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
    return SlopeNoFrntAccMetric()
