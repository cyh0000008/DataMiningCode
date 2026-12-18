import numpy as np

from filters.acc_heavy_braking_count import AccHeavyBrakingCountMetric
from metric_utils import follow_stop_segments, follow_target_valid, result_from_events
from mining_common.heavy_braking_scenes import metric_key, scene_mileage


class HeavyBrakingSceneMetric(AccHeavyBrakingCountMetric):
    uses_scene_mileage = True
    uses_h5_stitching = True
    required_fields = AccHeavyBrakingCountMetric.required_fields + (
        "front_valid", "cutin_valid", "front_target_id", "ego_speed_mps",
        "flt1_cutin_flag", "front_range", "front_velocity_abs", "moving_flag", "stationary_flag",
    )
    optional_stitch_fields = (
        "front_accel", "front_ttc", "cutin_ttc_calc", "heavy_brake_target_signals_available",
    )

    def __init__(self, scene):
        self.braking_scene = scene
        self.name = metric_key(scene)

    def evaluate(self, frame):
        cache_key = ("heavy_braking_scene_metrics", type(self))
        if cache_key not in frame.runtime_cache:
            frame.runtime_cache[cache_key] = self.classify(frame)
        labels, exposure, events = frame.runtime_cache[cache_key]
        selected = [event for event in events if labels[event.values["problem_index"]] == self.braking_scene]
        result = result_from_events(self.name, self.category, frame, len(selected), selected)
        for event in selected:
            event.values["value_time_s"] = float(frame.time_s[event.values["problem_index"]])
        result.distance_km = exposure[self.braking_scene]
        result.distance_status = "OK" if result.distance_km > 0 else "NO_SCENE_MILEAGE"
        return result

    def classify(self, frame):
        valid = frame.col("acc_active_flag").astype(bool) & ~frame.col("pedal_override_flag").astype(bool)
        target = follow_target_valid(frame)
        front_valid = np.asarray(frame.col("front_valid"), dtype=float)
        cutin = np.asarray(frame.col("cutin_valid"), dtype=float)
        target_id = np.asarray(frame.col("front_target_id"), dtype=float)
        raw_cutin = np.asarray(frame.col("flt1_cutin_flag"), dtype=float)
        no_target = np.isfinite(target_id) & (target_id == 0) & (raw_cutin == 0)
        labels = np.full(frame.length, "", dtype="<U16")
        labels[no_target & (front_valid == 0) & (cutin == 0)] = "no_target"
        labels[target] = "follow"
        for segment in follow_stop_segments(frame):
            labels[segment.start:segment.end + 1] = "follow_stop"
        labels[cutin == 1] = "cutin"
        target_signals_available = frame.col("heavy_brake_target_signals_available", 1).astype(bool)
        labels[~(valid & target_signals_available)] = ""
        primary = frame.primary_length if frame.primary_length is not None else frame.length
        exposure = scene_mileage(frame.time_s, frame.col("ego_speed_mps"), labels, primary)
        events = super().evaluate(frame).events
        return labels, exposure, [e for e in events if e.values["start_index"] < primary]
