"""Shared scene selection for the five MMT traffic-light launch KPIs."""

import math

import longitudinal_preprocessor as lonprepro


def find_launches(frames, *, straight, stable, primary):
    flags = lonprepro.debounced_traffic_stop_flags(frames)
    parked = pending = release = None
    first_moving = None
    previous = None
    previous_flag = None
    last_chassis_time = None
    speeds = []
    completed = False
    scenes = []

    def archive():
        if pending is not None and release is not None and len(pending) >= 11:
            first = dict(pending[0], _traffic_launch={
                "move_ms": chassis_time(pending[0]),
                "release_ms": release,
                "end_ms": chassis_time(pending[-1]),
            })
            scenes.append([first, *pending[1:]])

    for frame, flag in zip(frames, flags):
        unp = frame.get("unp_frame_data") or {}
        chassis = frame.get("matched_chassis")
        fusion = frame.get("matched_fusion")
        fusion_time = lonprepro._get_unp_fusion_meta_time(unp)
        valid = bool(chassis and fusion and fusion_time is not None)
        eligible = (valid and lonprepro.is_acc_controlling(frame)
                    and lonprepro.is_front_clear(fusion) and stable(frame, previous))
        turning = valid and not straight(unp)
        rising = flag is True and previous_flag is not True
        falling = flag is False and previous_flag is True
        previous_flag = flag
        if valid:
            previous = frame
        if turning and not rising:
            archive()
        if rising or not eligible or turning:
            parked = pending = release = first_moving = last_chassis_time = None
            speeds = []
            completed = False
        if not eligible or turning:
            continue

        time = chassis_time(frame)
        speed = chassis.get("vehicle_speed_average")
        traffic = unp.get("TrafficLight") or {}
        distance = traffic.get("stop_distance")
        if (flag is True and chassis.get("stationary") is True
                and isinstance(distance, (int, float)) and distance < 5.0
                and isinstance(speed, (int, float)) and 0 <= speed <= 0.2):
            parked = frame
            pending = first_moving = last_chassis_time = None
            speeds = []
            completed = False

        if falling and parked is not None:
            release = fusion_time
            start = pending[0] if pending else (first_moving[0] if first_moving else None)
            if start is not None and chassis_time(start) < release - 5000:
                parked = pending = first_moving = None
            if completed:
                archive()
                parked = pending = release = first_moving = None
                completed = False
        if parked is None or completed:
            continue
        fresh = time is not None and (last_chassis_time is None or time > last_chassis_time)
        moving = isinstance(speed, (int, float)) and math.isfinite(speed) and speed > 0.2
        if pending is None:
            if not moving:
                first_moving = None
            elif first_moving is None:
                if primary(frame):
                    first_moving = [frame]
            else:
                first_moving.append(frame)
                if fresh:
                    pending = first_moving
                    speeds = [pending[0]["matched_chassis"]["vehicle_speed_average"], speed]
        else:
            pending.append(frame)
            if fresh and isinstance(speed, (int, float)) and math.isfinite(speed):
                speeds.append(speed)
        if fresh:
            last_chassis_time = time
        if pending is not None and speeds and (
            speeds[-1] >= 10.0 or len(speeds) >= 3 and speeds[-1] < speeds[-2] < speeds[-3]
        ):
            completed = True
            if release is not None:
                archive()
                parked = pending = release = first_moving = None
                completed = False
    archive()
    return scenes


def chassis_time(frame):
    timestamp = (frame.get("matched_chassis") or {}).get("timestamp_ms")
    if timestamp is not None:
        return timestamp
    unp = frame.get("unp_frame_data") or {}
    return frame.get("unp_timestamp_ms", lonprepro._get_unp_fusion_meta_time(unp))


def launch_annotation(segment):
    scene = segment[0]["_traffic_launch"]
    return ("[GreenLaunch move_ms={move_ms:.3f}, release_ms={release_ms:.3f}, "
            "end_ms={end_ms:.3f}]").format(**scene)
