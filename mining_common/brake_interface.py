BRAKE_INTERFACES = ("Fx", "Ax")
AX_METRICS = frozenset({"stop_jerk", "acc_brake_rapid_toggle_decel_jump_count"})
SHARED_METRICS = frozenset({
    "acc_exit_after_abs", "acc_exit_after_tcs", "acc_exit_after_vse",
    "acc_torque_jerkiness_count", "acc_jerkiness", "acc_jerkiness_after_override_release",
    "acc_override_brake_request_jerkiness", "acc_start_no_override_jerkiness",
    "stop2go_max_acc", "stop2go_max_jerk", "stop2go_start_time", "stop2go_max_acc_time",
    "curvature_min_speed", "curvature_min_acc", "curvature_min_jerk",
    "slope_no_frnt_vel_fluct", "slope_no_frnt_acc", "slope_no_frnt_jerk",
    "follow_stop_max_acc", "follow_stop_min_frntobj_dis", "follow_stop_min_jerk",
    "follow_stop_ttc", "follow_stop_min_ttc_frntobj_dec", "follow_start_latency", "follow_start_jerk",
    "redlight_stop_dis", "redlight_min_jerk", "traffic_light_stop2go_time",
    "traffic_light_stop2go_max_accel", "traffic_light_stop2go_accel_time",
    "traffic_light_stop2go_max_accel_time", "traffic_light_stop2go_max_jerk",
    "acc_rollback_count", "acc_set_speed_reach", "acc_unreasonable_low_speed_count",
    "acc_heavy_braking_cutin_count", "acc_heavy_braking_follow_stop_count",
    "acc_heavy_braking_follow_count", "acc_heavy_braking_no_target_count", "acc_heavy_braking_redlight_count",
    "acc_heavy_braking_count", "acc_heavy_braking_after_override_release_count", "acc_lost_arbitration",
})
MMT_ONLY_METRICS = frozenset({
    "stop2go_max_acc", "stop2go_max_jerk", "stop2go_start_time", "stop2go_max_acc_time",
})
REMOVED_METRICS = frozenset({"tcs_activation_count", "vse_activation_count"})


def normalize_brake_interface(value="Fx"):
    text = str(value).strip().lower()
    if text not in {"fx", "ax"}:
        raise ValueError("制动接口必须为 Fx 或 Ax")
    return "Fx" if text == "fx" else "Ax"


def metric_matches_interface(name, interface="Fx"):
    interface = normalize_brake_interface(interface)
    if name in REMOVED_METRICS:
        return False
    if name in SHARED_METRICS:
        return True
    return (name in AX_METRICS) == (interface == "Ax")
