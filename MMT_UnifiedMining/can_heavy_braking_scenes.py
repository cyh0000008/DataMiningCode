"""Classify CAN heavy braking using the matched UNP scene at peak deceleration."""
import numpy as np

from longitudinal_preprocessor import is_acc_controlling
from metrics.can.code.acc_heavy_braking_count import (
    ACCELERATION_SIGNAL, ACC_ACTIVE_SIGNAL, PEDAL_OVERRIDE_SIGNAL,
    REQUIRED_SIGNALS as DETECTOR_SIGNALS, count_acc_heavy_braking_events,
)
from metrics.topic.code.follow_stop_max_acc import _find_risk_segments as follow_stop_segments
from metrics.topic.code.redlight_stop_dis import _find_risk_segments as redlight_stop_segments
from mining_common.heavy_braking_scenes import scene_mileage

SPEED = "PPEI_Vehicle_Speed_and_Distance_209_M1.IVehSpdAvgDrvn_1"
REQUIRED_SIGNALS = [*DETECTOR_SIGNALS, SPEED]


def _classify(context):
    session = context["session"]
    gate = session.unp_active_gate
    frames = context["braking_scene_frames"]
    def stamp(frame):
        return frame.get("unp_timestamp_ms")

    frames = sorted((frame for frame in frames if stamp(frame) is not None), key=stamp)
    if not frames or gate is None:
        return None

    topic_labels = {}
    for frame in frames:
        fusion = frame.get("matched_fusion")
        if not fusion or not is_acc_controlling(frame) or fusion.get("leadone_unmatched"):
            continue
        target_id = fusion.get("closest_obj_id")
        if target_id is not None and target_id != 0:
            topic_labels[stamp(frame)] = "follow"
        elif not (fusion.get("f_potential_cipv_by_pos") or fusion.get("f_potential_cipv_in_trafficlight")
                  or fusion.get("front_candidates")):
            topic_labels[stamp(frame)] = "no_target"
    for label, find_segments in (("follow_stop", follow_stop_segments), ("redlight", redlight_stop_segments)):
        for segment in find_segments(frames):
            for frame in segment:
                if stamp(frame) in topic_labels:
                    topic_labels[stamp(frame)] = label

    start, end = session.common_time_range(REQUIRED_SIGNALS)
    axis, _ = session.get_signal_slice(ACCELERATION_SIGNAL, start, end)
    if len(axis) < 2:
        return None
    active = session.sample_signal_to_axis(ACC_ACTIVE_SIGNAL, axis, method="nearest",
                                           start_timestamp=start, end_timestamp=end)
    override = session.sample_signal_to_axis(PEDAL_OVERRIDE_SIGNAL, axis, method="nearest",
                                             start_timestamp=start, end_timestamp=end)
    speed = np.asarray(session.sample_signal_to_axis(SPEED, axis, method="nearest",
                                                     start_timestamp=start, end_timestamp=end), dtype=float) / 3.6
    axis = np.asarray(axis, dtype=float)
    samples_ms = axis * 1000.0
    times = np.asarray(gate.timestamps, dtype=float)
    right = np.clip(np.searchsorted(times, samples_ms), 0, len(times) - 1)
    left = np.maximum(0, right - 1)
    nearest = np.where(abs(times[left] - samples_ms) <= abs(times[right] - samples_ms), left, right)
    labels = np.asarray([topic_labels.get(gate.frames[index]["unp_stamp_ms"], "") for index in nearest])
    labels[(abs(times[nearest] - samples_ms) > 300) | ~np.asarray(active, dtype=bool)
           | np.asarray(override, dtype=bool)] = ""
    if not np.any(labels != ""):
        return None
    primary_end = context.get("primary_end_timestamp")
    primary_length = len(axis) if primary_end is None else np.searchsorted(axis, primary_end, side="right")
    mileage = scene_mileage(axis, speed, labels, primary_length)
    detector = count_acc_heavy_braking_events(session)
    selected = []
    for event in detector["events"]:
        if primary_end is not None and event["start_timestamp"] > primary_end:
            continue
        peak = event["peak_timestamp"]
        index = int(np.argmin(abs(axis - peak)))
        if abs(axis[index] - peak) <= 0.05 and labels[index]:
            selected.append((labels[index], event))
    return mileage, selected


def run(context, scene):
    if "braking_scene_result" not in context:
        context["braking_scene_result"] = _classify(context)
    classified = context["braking_scene_result"]
    stats = {"All Case Count": 0, "Bad Case": 0, "Severity Score": 0.0, "Scene Mileage Km": 0.0}
    if classified is None:
        gate = context["session"].unp_active_gate
        if gate is not None and all(frame["np_on"] is False for frame in gate.frames):
            return False, ["未统计：本分包 UNP 未开启"], stats
        return False, ["未统计：无可用于重制动归类的 ACC 有效场景"], stats
    mileage, selected = classified
    events = [event for label, event in selected if label == scene]
    stats.update({"All Case Count": len(events), "Bad Case": len(events),
                  "Severity Score": max((event["severity"] for event in events), default=0.0),
                  "Scene Mileage Km": mileage[scene]})
    details = [
        f"[Event start={event['start_timestamp']:.6f}, end={event['end_timestamp']:.6f}, "
        f"min_acceleration={event['min_acceleration']:.3f}, type={event['detection_type']}, "
        f"severity={event['severity']:.3f}] [BadPoint time_ms={event['peak_timestamp'] * 1000.0:.3f}]"
        for event in events
    ]
    return bool(events), details, stats
