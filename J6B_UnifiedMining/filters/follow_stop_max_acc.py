from __future__ import annotations

from typing import List

from metric_utils import BaseMetric, MetricEvent, MetricResult, event_from_segment, find_scene_segments, measure_segment, result_from_events, severity_outside, within_bounds
from metric_utils import road_excitation_clear_segments, time_window_moving_average, JERK_SMOOTHING_WINDOW_S
from mining_common.follow_stop_shadow import compare_follow_stop, format_comparison
from signal_preprocessor import SignalFrame


class FollowStopMaxAccMetric(BaseMetric):
    name = "follow_stop_max_acc"
    category = "CPI"
    required_fields = ("time_s", "acceleration_total")
    scene = "follow_stop"
    measure = "min_acc_dynamic"
    lower = None
    upper = None
    severity_base = 2.0
    bad_when_missing = False

    def evaluate(self, frame: SignalFrame) -> MetricResult:
        segments = find_scene_segments(frame, self.scene)
        segments = road_excitation_clear_segments(frame, segments)
        events: List[MetricEvent] = []
        measured = 0
        comparisons = []
        for seg in segments:
            value, value_time, extra = measure_segment(frame, seg, self.measure, smooth_acceleration=True)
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
            window = slice(seg.start, seg.end + 1)
            times = frame.time_s[window]
            smoothed = time_window_moving_average(times, frame.col("acceleration_total")[window], JERK_SMOOTHING_WINDOW_S)
            shadow = compare_follow_stop(zip(times, frame.col("ego_speed_mps")[window],
                frame.col("front_velocity_abs", float("nan"))[window], frame.col("front_range", float("nan"))[window],
                frame.col("front_accel", float("nan"))[window], frame.col("front_target_id", float("nan"))[window],
                smoothed), lower, value, value_time)
            old_limit = lower
            lower = shadow.get("new_limit", old_limit)
            shadow.update(applied_limit=lower, applied_bad=value < lower,
                          applied_rule="动态下限" if "new_limit" in shadow else "旧下限回退")
            comparisons.append(format_comparison(shadow))
            if within_bounds(value, lower, upper):
                continue
            severity = severity_outside(value, lower, upper, self.severity_base)
            extra = dict(extra, follow_stop_shadow=shadow)
            for key in ("risk_time_s", "brake_time_s", "old_limit"):
                if key == "old_limit" and lower == old_limit:
                    continue
                if shadow.get(key) is not None:
                    extra["shadow_" + key] = shadow[key]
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
        result = result_from_events(self.name, self.category, frame, total_cases, events)
        result.details.extend(comparisons)
        return result


def create_metric() -> BaseMetric:
    return FollowStopMaxAccMetric()
