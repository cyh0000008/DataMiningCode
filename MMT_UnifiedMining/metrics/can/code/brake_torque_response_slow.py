from __future__ import annotations

import numpy as np

from signal_lib import FolderSession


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
PLOT_SIGNALS = (REQUEST, HYDRAULIC, AXLE, HYDRAULIC_VALID, AXLE_VALID, *STATES,
                "PPEI_Chassis_General_Data_1_031_M.IRegenBrkAxTorqRqst")


def build_measurement_session(context):
    """Read request and response from all CAN shards in the same recording."""
    import h5py

    primary = context.get("primary_h5_file")
    if not primary:
        return None
    siblings = []
    for path in context["h5_files"]:
        if path == primary:
            continue
        try:
            with h5py.File(path) as h5:
                if any("Channel1" in group for group in h5.values() if isinstance(group, h5py.Group)):
                    siblings.append(path)
        except OSError:
            continue
    return FolderSession(primary, list(PLOT_SIGNALS), additional_h5_files=siblings)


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


def run_brake_response(folder_context, mode):
    from mining_common.brake_torque_response import DELAY_LIMIT_S, MAX_SAMPLE_GAP_S, measure_brake_response

    session = build_measurement_session(folder_context)
    electric = folder_context["powertrain_type"] != "ICE"
    required = [REQUEST, HYDRAULIC, *STATES[:3]]
    if electric:
        required.append(AXLE)
    stats = {"All Case Count": 0, "Bad Case": 0, "Severity Score": 0.0}
    missing = session.missing_signals(required) if session else required
    if session and not any(session.has_signal(signal) for signal in STATES[3:]):
        missing.append(" / ".join(STATES[3:]))
    if missing:
        return False, ["未统计：缺少信号 " + ", ".join(missing)], stats
    record = session.get_store().get_signal(REQUEST)
    axis = np.asarray(record["timestamps"], dtype=float)
    request = np.asarray(record["values"], dtype=float)
    response = _sample_torque(session, HYDRAULIC, HYDRAULIC_VALID, axis, MAX_SAMPLE_GAP_S)
    if electric:
        response += np.maximum(0.0, -_sample_torque(session, AXLE, AXLE_VALID, axis, MAX_SAMPLE_GAP_S))
    states = [
        _sample(session, name, axis, True, MAX_SAMPLE_GAP_S)
        if session.has_signal(name) else np.full(axis.shape, np.nan)
        for name in STATES
    ]
    measured, unavailable = measure_brake_response(axis, request, response, *states, mode=mode)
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
            details.append(f"{prefix}无法评估的制动扭矩变化 {unavailable} 次")
        return bool(bad), details, stats

    bad = [item for item in measured if item.delay_s > DELAY_LIMIT_S + 1e-9]
    stats.update({
        "All Case Count": len(measured), "Bad Case": len(bad),
        "Severity Score": max(((item.delay_s - DELAY_LIMIT_S) * 1000 for item in bad), default=0.0),
    })
    details = [
        f"[Event start={item.request_time:.6f}, end={item.response_time:.6f}, "
        f"delay_ms={item.delay_s * 1000:.1f}, direction={item.direction}, "
        f"request_crossing_nm={item.request_level:.1f}, response_crossing_nm={item.response_level:.1f}]"
        for item in bad
    ]
    if unavailable:
        prefix = "未统计：" if not measured else ""
        details.append(f"{prefix}无法评估的制动扭矩变化 {unavailable} 次")
    return bool(bad), details, stats


def __run_haoran_data_run__(folder_context):
    return run_brake_response(folder_context, "slow")
