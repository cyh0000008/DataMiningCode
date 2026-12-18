"""Shared metric calibrations in SI units, keyed by mining profile."""

# J6B corresponds to L2 and MMT corresponds to L2++.
FOLLOW_START_JERK_LIMIT = {"J6B": 3.2, "MMT": 2.7}


POWERTRAIN_SCREENING = {'follow_start_latency': {'J6B': {'BEV': 3.0, 'EREV': 3.0, 'ICE': 3.5, 'PHEV': 3.0},
                          'MMT': {'BEV': 2.5, 'EREV': 2.5, 'ICE': 2.8, 'PHEV': 2.5}},
 'follow_stop_min_frntobj_dis': {'MMT': {'ICE': (3., 4.), 'PHEV': (3., 4.), 'BEV': (3., 4.), 'EREV': (3., 4.)},
                                 'J6B': {'BEV': (3.0, 4.0),
                                         'EREV': (3.0, 4.0),
                                         'ICE': (2.5, 5.0),
                                         'PHEV': (3.0, 4.0)}},
 'follow_stop_min_jerk': {'J6B': {'BEV': -2.3, 'EREV': -2.3, 'ICE': -2.6, 'PHEV': -2.3}},
 'redlight_min_jerk': {'MMT': {'BEV': -2.0, 'EREV': -2.0, 'ICE': -2.3, 'PHEV': -2.0}},
 'slope_no_frnt_vel_fluct': {'J6B': {'BEV': 0.3, 'EREV': 0.3, 'ICE': 0.6, 'PHEV': 0.3}},
 'slope_no_front_scene': {'J6B': {'BEV': 0.3, 'EREV': 0.3, 'ICE': 0.6, 'PHEV': 0.3},
                          'MMT': {'BEV': 0.3, 'EREV': 0.3, 'ICE': 0.6, 'PHEV': 0.3}},
 'stop2go_max_acc_time': {'J6B': {'BEV': 4.0, 'EREV': 4.0, 'ICE': 4.5, 'PHEV': 4.0},
                          'MMT': {'BEV': 3.5, 'EREV': 3.5, 'ICE': 4.0, 'PHEV': 3.5}},
 'stop2go_max_jerk': {'J6B': {'BEV': 4.0, 'EREV': 4.0, 'ICE': 4.5, 'PHEV': 4.0},
                      'MMT': {'BEV': 3.5, 'EREV': 3.5, 'ICE': 4.0, 'PHEV': 3.5}},
 'stop2go_start_time': {'J6B': {'BEV': 3.2, 'EREV': 3.2, 'ICE': 3.5, 'PHEV': 3.2},
                        'MMT': {'BEV': 2.8, 'EREV': 2.8, 'ICE': 3.2, 'PHEV': 2.8}},
 'traffic_light_stop2go_time': {'MMT': {'BEV': 1.5, 'EREV': 1.5, 'ICE': 1.7, 'PHEV': 1.5}}}

def powertrain_threshold(metric, profile, powertrain):
    return POWERTRAIN_SCREENING[metric][profile][powertrain]


# Initial independent scene release values follow the existing platform heavy-brake standard.
HEAVY_BRAKING_SCENE_RELEASE = {
    "J6B": {"跟车刹停重制动": 80, "跟车减速重制动": 80, "无目标重制动": 80, "Cut-in重制动": 80},
    "MMT": {"跟车刹停重制动": 100, "跟车减速重制动": 100, "无目标重制动": 100, "红灯停车重制动": 100},
}

RELEASE_THRESHOLDS = {
    "J6B": {
        "驱动扭矩响应超调": 10,
        "制动扭矩响应超调": 10,
        "驱动扭矩响应不足": 10,
        "制动扭矩响应不足": 10,
        "驱动扭矩响应过慢": 10,
        "制动扭矩响应过慢": 10,
        "ABS触发关联ACC退出": 2000,
        "TCS触发关联ACC退出": 2000,
        "VSE触发关联ACC退出": 2000,
        "刹停顿挫": 30,
        "制动跳变导致的实车加速度抖动": 500,
        "起步最大加速度": 30,
        "起步最大jerk": 30,
        "初段建立时间": 30,
        "起步加速建立时间": 10,
        "弯道安全速度": 1000,
        "弯道限速最大减速度": 1000,
        "弯道限速减速舒适性": 1000,
        "坡道稳速抖动": 30,
        "坡道控速稳定性": 20,
        "坡道控速舒适性": 20,
        "跟车刹停最大减速度": 24,
        "跟车刹停距离": 8,
        "跟车刹停舒适性": 12,
        "跟车刹停反应": 24,
        "跟车刹停风险": 12,
        "跟车起步响应时延": 24,
        "跟车起步舒适性": 16,
        "溜车": 500,
        "无前车稳速未达到SetSpeed": 200,
        "不合理低速": 100,
        "点刹": 80,
        "重制动": 80,
        **HEAVY_BRAKING_SCENE_RELEASE["J6B"],
        "顿挫": 80,
        "Override后顿挫": 500,
        "Override后重制动": 500,
        "行车断握手": 1000,
        "进Override后顿挫": 500,
        "起步顿挫": 320,
    },
    "MMT": {
        "驱动扭矩响应超调": 10,
        "制动扭矩响应超调": 10,
        "驱动扭矩响应不足": 10,
        "制动扭矩响应不足": 10,
        "驱动扭矩响应过慢": 10,
        "制动扭矩响应过慢": 10,
        "ABS触发关联ACC退出": 2000,
        "TCS触发关联ACC退出": 2000,
        "VSE触发关联ACC退出": 2000,
        "刹停顿挫": 30,
        "制动跳变导致的实车加速度抖动": 500,
        "起步最大加速度": 30,
        "起步最大jerk": 30,
        "初段建立时间": 30,
        "起步加速建立时间": 10,
        "弯道安全速度": 30,
        "弯道限速最大减速度": 30,
        "弯道限速减速舒适性": 20,
        "坡道稳速抖动": 30,
        "坡道控速稳定性": 20,
        "坡道控速舒适性": 20,
        "跟车刹停最大减速度": 30,
        "跟车刹停距离": 10,
        "跟车刹停舒适性": 15,
        "跟车刹停反应": 30,
        "跟车刹停风险": 15,
        "跟车起步响应时延": 30,
        "跟车起步舒适性": 20,
        "红灯刹停距停止线距离": 30,
        "红灯刹停舒适性": 10,
        "绿灯起步响应时延": 15,
        "绿灯起步最大加速度": 15,
        "绿灯起步加速时间": 15,
        "绿灯起步舒适性": 15,
        "溜车": 500,
        "无前车稳速未达到SetSpeed": 200,
        "不合理低速": 100,
        "点刹": 80,
        "重制动": 100,
        **HEAVY_BRAKING_SCENE_RELEASE["MMT"],
        "顿挫": 100,
        "Override后顿挫": 500,
        "Override后重制动": 500,
        "行车断握手": 1000,
        "进Override后顿挫": 500,
        "起步顿挫": 400,
    },
}
POWERTRAIN_RELEASE_THRESHOLDS = {
    powertrain: {
        profile: dict(thresholds) for profile, thresholds in RELEASE_THRESHOLDS.items()
    }
    for powertrain in ("ICE", "PHEV", "BEV", "EREV")
}
POWERTRAIN_RELEASE_THRESHOLDS["ICE"]["J6B"].update(
    {"顿挫": 70, "起步顿挫": 280}
)
POWERTRAIN_RELEASE_THRESHOLDS["ICE"]["MMT"].update(
    {"顿挫": 90, "起步顿挫": 360}
)


JERK_INTENSITY = dict(min_complete_cycles=2, min_positive_jerk_peak=9.0,
                  max_negative_jerk_peak=-4.0, min_abs_jerk_p95=3.5,
                  min_highpass_accel_peak=0.4, min_highpass_accel_rms=0.10,
                  min_drive_torque_range=80.0, min_brake_torque_range=120.0,
                  min_drive_rate_peak_near_positive_jerk=1500.0,
                  min_brake_rate_peak_near_negative_jerk=2500.0)


STOP_JERK = {
    "lookback_s": 8.0,
    "alignment_tolerance_ms": 300.0,
    "stationary_speed_mps": 0.15,
    "stationary_hold_s": 0.50,
    "prior_moving_speed_mps": 1.00,
    "min_braking_duration_s": 0.80,
    "min_control_samples": 20,
    "unp_required_ratio": 0.95,
    "smooth_window_s": 0.30,
    "jerk_fit_window_s": 0.40,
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

FOLLOW_STOP_DYNAMICS = {
    "response_delay_s": 0.30,
    "minimum_clearance_m": 1.0,
    "min_braking_mps2": 0.10,
    "max_braking_mps2": 10.0,
    "front_filter_s": 0.30,
    "max_sample_gap_s": 0.30,
    "risk_hold_s": 0.20,
    "front_brake_trigger_mps2": -0.50,
    "ego_brake_trigger_mps2": -0.50,
    "closing_speed_mps": 0.30,
    "risk_braking_mps2": 0.50,
    "front_phase_trigger_mps2": -1.0,
    "front_phase_step_mps2": 1.0,
    "margin_mps2": 0.30,
    "late_review_delta_mps2": 1.0,
}


PROFILE_SCREENING = {
    "follow_start_jerk": FOLLOW_START_JERK_LIMIT,
    "slope_no_frnt_acc": {"J6B": 1.0, "MMT": 0.75},
    "slope_no_frnt_jerk": {"J6B": 1.5, "MMT": 1.0},
    "curvature_min_acc": {"J6B": -2.5, "MMT": -2.0},
    "curvature_min_jerk": {"J6B": -2.5, "MMT": -2.0},
}

J6B_HEAVY_BRAKE_NECESSITY = {
    "onset_threshold_mps2": -0.5,
    "onset_lookback_s": 1.0,
    "evidence_window_s": 0.30,
    "minimum_evidence_s": 0.15,
    "max_sample_gap_s": 0.10,
    "minimum_demand_mps2": 2.0,
    "peak_margin_mps2": 0.30,
}
