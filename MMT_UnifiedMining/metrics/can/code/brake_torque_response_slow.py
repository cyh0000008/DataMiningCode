from __future__ import annotations

import numpy as np

from signal_lib import FolderSession, LONGITUDINAL_ACCELERATION_SIGNAL


METRIC_CATEGORY = "MPI"
REQUEST = "ADAS_Command_Ext1.IACCBSCE_ACCTrq1"
HYDRAULIC = "PPEI_Chassis_General_Status_2.ICSTBATS_TrqVl"
AXLE = "PPEI_Engine_Torque_Status_4_08D_M.IActAxleTrq"
HYDRAULIC_VALID = HYDRAULIC + "V"
AXLE_VALID = AXLE + "V"
STATES = (
    "ADAS_Command_Ext1.IACCBSCE_ACCAct1",
    "ADAS_Command_Ext1.IACCBSCE_AutBrkTp1",
    "Automatic_Braking_Status_044_M.IFSRACCBrkngReqDenied",
    "Automatic_Braking_Status_044_M.IBrkSysAutBrkStat",
    "Electric_Park_Brake_Status.IABRS2_ACCAutBkRqPrBsSt",
)
MOTION_PLOT_SIGNALS = (
    "PPEI_Vehicle_Speed_and_Distance_209_M1.IVehSpdAvgDrvn_1",
    LONGITUDINAL_ACCELERATION_SIGNAL,
)
PLOT_SIGNALS = (*MOTION_PLOT_SIGNALS, REQUEST, HYDRAULIC, AXLE, HYDRAULIC_VALID, AXLE_VALID, *STATES,
                "PPEI_Chassis_General_Data_1_031_M.IRegenBrkAxTorqRqst")


DRIVE_REQUEST = "PPEI_Adaptive_Cruise_Axl_Trq_Req_194_M.IACCATC_AxlTrqRq"
DRIVE_STATES = (
    "PPEI_Adaptive_Cruise_Axl_Trq_Req_194_M.IACCATC_ACCAct",
    "PPEI_Propulsion_General_Data_1_0C2_M.IACCATCS_RqStat",
)
DRIVE_PLOT_SIGNALS = (*MOTION_PLOT_SIGNALS, DRIVE_REQUEST, AXLE, AXLE_VALID, *DRIVE_STATES)


def build_measurement_session(context, signals=PLOT_SIGNALS):
    """Read request and response from all CAN shards in the same recording."""
    import h5py

    primary = context.get("primary_h5_file")
    if not primary:
        return None
    siblings = []
    for path in dict.fromkeys([*context["h5_files"], *context.get("continuation_h5_files", [])]):
        if path == primary:
            continue
        try:
            with h5py.File(path) as h5:
                if any("Channel1" in group for group in h5.values() if isinstance(group, h5py.Group)):
                    siblings.append(path)
        except OSError:
            continue
    return FolderSession(
        primary, list(signals), additional_h5_files=siblings,
        context_end_timestamp=context.get("context_end_timestamp"),
    )


def _sample(session, name, axis, state, max_gap):
    record = session.get_store().get_signal(name)
    times = np.asarray(record["timestamps"], dtype=float)
    values = np.asarray(record["values"], dtype=float)
    index = np.searchsorted(times, axis, side="right") - 1
    left = np.maximum(index, 0)
    if state:
        return np.where((index >= 0) & (axis - times[left] <= max_gap), values[left], np.nan)
    right = np.minimum(left + 1, len(times) - 1)
    fresh = (axis >= times[left]) & (axis <= times[right]) & (times[right] - times[left] <= max_gap)
    return np.where(fresh | (axis == times[left]), np.interp(axis, times, values), np.nan)


def _sample_torque(session, name, valid_signal, axis, max_gap):
    values = _sample(session, name, axis, False, max_gap)
    if session.has_signal(valid_signal):
        values[_sample(session, valid_signal, axis, True, max_gap) != 0] = np.nan
    return values


def run_brake_response(folder_context, mode, *, drive=False):
    from mining_common.brake_torque_response import (
        MAX_SAMPLE_GAP_S, measure_brake_response, measure_drive_response, slow_response_limit,
    )

    session = build_measurement_session(folder_context, DRIVE_PLOT_SIGNALS if drive else PLOT_SIGNALS)
    powertrain_type = folder_context["powertrain_type"]
    electric = powertrain_type != "ICE"
    required = [DRIVE_REQUEST, AXLE, *DRIVE_STATES] if drive else [REQUEST, HYDRAULIC, *STATES[:3]]
    if electric and not drive:
        required.append(AXLE)
    stats = {"All Case Count": 0, "Bad Case": 0, "Severity Score": 0.0}
    missing = session.missing_signals(required) if session else required
    if not drive and session and not any(session.has_signal(signal) for signal in STATES[3:]):
        missing.append(" / ".join(STATES[3:]))
    if missing:
        return False, ["未统计：缺少信号 " + ", ".join(missing)], stats
    record = session.get_store().get_signal(DRIVE_REQUEST if drive else REQUEST)
    axis = np.asarray(record["timestamps"], dtype=float)
    request = np.asarray(record["values"], dtype=float)
    response_name, valid_name = (AXLE, AXLE_VALID) if drive else (HYDRAULIC, HYDRAULIC_VALID)
    response = _sample_torque(session, response_name, valid_name, axis, MAX_SAMPLE_GAP_S)
    if electric and not drive:
        response += np.maximum(0.0, -_sample_torque(session, AXLE, AXLE_VALID, axis, MAX_SAMPLE_GAP_S))
    states = [
        _sample(session, name, axis, True, MAX_SAMPLE_GAP_S)
        if session.has_signal(name) else np.full(axis.shape, np.nan)
        for name in (DRIVE_STATES if drive else STATES)
    ]
    measure = measure_drive_response if drive else measure_brake_response
    measured, unavailable = measure(
        axis, request, response, *states, mode=mode,
        request_end_time=(folder_context.get("primary_end_timestamp")
                          if folder_context.get("continuation_h5_files") else None),
    )
    torque_label = "驱动" if drive else "制动"
    if mode != "slow":
        bad = [item for item in measured if item is not None]
        stats.update({"All Case Count": len(measured), "Bad Case": len(bad),
                      "Severity Score": max((item.excess_nm for item in bad), default=0.0)})
        details = [
            f"[Event start={item.request_time:.6f}, end={item.response_time:.6f}, "
            f"target_nm={item.target_nm:.1f}, response_nm={item.response_nm:.1f}, "
            f"limit_nm={item.limit_nm:.1f}, excess_nm={item.excess_nm:.1f}]"
            for item in bad
        ]
        if unavailable:
            prefix = "未统计：" if not measured else ""
            details.append(f"{prefix}无法评估的{torque_label}扭矩变化 {unavailable} 次")
        return bool(bad), details, stats

    bad = [item for item in measured if item.delay_s > slow_response_limit(item.direction, drive, powertrain_type) + 1e-9]
    stats.update({
        "All Case Count": len(measured), "Bad Case": len(bad),
        "Severity Score": max(((item.delay_s - slow_response_limit(item.direction, drive, powertrain_type)) * 1000 for item in bad), default=0.0),
    })
    details = [
        f"[Event start={item.request_time:.6f}, end={item.response_time:.6f}, "
        f"delay_ms={item.delay_s * 1000:.1f}, direction={item.direction}, "
        f"request_crossing_nm={item.request_level:.1f}, response_crossing_nm={item.response_level:.1f}]"
        for item in bad
    ]
    if unavailable:
        prefix = "未统计：" if not measured else ""
        details.append(f"{prefix}无法评估的{torque_label}扭矩变化 {unavailable} 次")
    return bool(bad), details, stats


def __run_haoran_data_run__(folder_context):
    return run_brake_response(folder_context, "slow")
