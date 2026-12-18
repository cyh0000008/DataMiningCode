"""Embedded signal overviews for MMT's metric/folder-level Bad Case rows."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import re
from typing import Any, Callable

import numpy as np
from PIL import Image, ImageDraw, ImageFont
from mining_common.adaptive_acceleration import (
    HIGH_EXCITATION_MPS2, MID_EXCITATION_MPS2, SATURATION_MPS2, STRONG_FILTER_START_MPS2, VERTICAL_REFERENCE_MPS2,
)

from jerk_utils import jerk_from_acceleration


@dataclass
class PlotSeries:
    label: str
    unit: str
    time_s: np.ndarray
    values: np.ndarray
    group: str = ""


CAN_SIGNALS = {
    "IMU_Yaw_Long_Acc_037_M2.IIMULonAccSec": ("Acceleration", "m/s2"),
    "PPEI_Vehicle_Speed_and_Distance_209_M1.IVehSpdAvgDrvn_1": ("Vehicle speed", "km/h"),
    "Adaptive_Cruise_Disp_Stat.IACCDrvrSeltdSpd": ("Set speed", "km/h"),
    "Adaptive_Cruise_Disp_Stat.IACCAct376": ("ACC active", "state"),
    "PPEI_Propulsion_General_Data_1_0C2_M.IAccPdlOvrrdAtv": ("Pedal override", "state"),
    "PPEI_Engine_Torque_Status_4_08D_M.IActAxleTrq": ("Actual drive torque", "Nm"),
    "PPEI_Chassis_General_Status_2.ICSTBATS_TrqVl": ("Actual brake torque", "Nm"),
}
COLORS = ("#1677c8", "#db463f", "#19865b", "#9d55b5", "#b07716", "#487580")


def excluded_signal(name: str) -> bool:
    return bool(re.search(r"^(?:abs|tcs|vcs|vse)(?:_|$)|\.I?(?:ABS|TCS|VCS|VSE)", name, re.IGNORECASE))


def numeric(value: Any) -> float:
    if value is None:
        return float("nan")
    try:
        return float(value)
    except (TypeError, ValueError):
        return float("nan")


def vertical_series(samples, origin):
    by_timestamp = dict(samples)
    if not by_timestamp:
        return []
    timestamps = sorted(by_timestamp)
    axis = np.asarray(timestamps, dtype=float) / 1000 - origin
    z = np.asarray([by_timestamp[t] for t in timestamps]) * VERTICAL_REFERENCE_MPS2
    excitation = np.abs(z - VERTICAL_REFERENCE_MPS2)
    group = "Z-axis excitation"
    return [
        PlotSeries("Z-axis excitation |az * 9.81 - 9.81|", "m/s2", axis, excitation, group),
        PlotSeries("6 Hz", "m/s2", axis, np.full_like(axis, MID_EXCITATION_MPS2), group),
        PlotSeries("5 Hz", "m/s2", axis, np.full_like(axis, STRONG_FILTER_START_MPS2), group),
        PlotSeries("4 Hz", "m/s2", axis, np.full_like(axis, HIGH_EXCITATION_MPS2), group),
        PlotSeries("1 Hz", "m/s2", axis, np.full_like(axis, SATURATION_MPS2), group),
        PlotSeries("/mla/egopose.acceleration.acceleration_local.az * 9.81", "m/s2", axis, z,
                   "Vertical acceleration"),
    ]


def can_series(session: Any, required_signals: list[str], origin: float,
               unp_gate: Any = None, *, include_common: bool = True) -> tuple[list[PlotSeries], list[str]]:
    from can_unp_gate import ACC_ACTIVE_SIGNALS
    from signal_lib import LONGITUDINAL_ACCELERATION_SIGNAL

    if session is None:
        raise ValueError("未找到可绘制的 CAN H5")
    series = []
    missing = []
    gate_range = session.common_time_range(required_signals) if unp_gate is not None else None
    names = [*CAN_SIGNALS, *required_signals] if include_common else required_signals
    for name in dict.fromkeys(names):
        if excluded_signal(name):
            continue
        if not session.has_signal(name):
            missing.append(name)
            continue
        record = session.get_store().get_signal(name)
        t = np.asarray(record["timestamps"], dtype=float)
        values = np.asarray([numeric(value) for value in record["values"]], dtype=float)
        signal = name.rsplit(".", 1)[-1]
        if include_common:
            label, unit = CAN_SIGNALS.get(name, (signal, "raw"))
        elif name == LONGITUDINAL_ACCELERATION_SIGNAL:
            label, unit = "Raw longitudinal acceleration", "m/s2"
        elif signal == "IVehSpdAvgDrvn_1":
            label, unit = "Vehicle speed", "km/h"
        else:
            label = signal
            unit = "Nm" if signal in {
                "IACCBSCE_ACCTrq1", "IACCATC_AxlTrqRq", "ICSTBATS_TrqVl",
                "IActAxleTrq", "IRegenBrkAxTorqRqst",
            } else "state"
        series.append(PlotSeries(label, unit, t - origin, values))
        if (unp_gate is not None and gate_range is not None
                and name in required_signals and name in ACC_ACTIVE_SIGNALS):
            axis = t[(t >= gate_range[0]) & (t <= gate_range[1])]
            unp = np.asarray(unp_gate.states(axis.tolist()), dtype=float)
            series.append(PlotSeries("Topic UNP on", "state", axis - origin, unp))
        if include_common and name == LONGITUDINAL_ACCELERATION_SIGNAL and len(t) >= 2:
            filtered_t, filtered = session.get_signal_slice(name, t[0], t[-1])
            filtered_t = np.asarray(filtered_t, dtype=float)
            filtered = np.asarray(filtered, dtype=float)
            series.append(PlotSeries("Acceleration (adaptive 7-6-5-4-1 Hz)", "m/s2",
                                     filtered_t - origin, filtered))
            series.append(PlotSeries("Sustained jerk (robust quadratic 0.4s)", "m/s3", filtered_t - origin,
                                     jerk_from_acceleration(filtered_t, filtered)))
            series[0:0] = vertical_series(session.vertical_samples(t[0]), origin)
    return series, missing


def topic_series(frames: list[dict], origin: float, metric_module=None) -> tuple[list[PlotSeries], list[str]]:
    import ast
    import inspect
    keys_used = None
    if metric_module is not None:
        import longitudinal_preprocessor
        sources = [inspect.getsource(metric_module)]
        for name in ("is_front_clear", "is_acc_controlling", "is_driver_override", "is_non_straight_driving_scene"):
            sources.append(inspect.getsource(getattr(longitudinal_preprocessor, name)))
        keys_used = set()
        for source in sources:
            for node in ast.walk(ast.parse(source)):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "get" and node.args:
                    key = node.args[0]
                elif isinstance(node, ast.Subscript):
                    key = node.slice
                else:
                    continue
                if isinstance(key, ast.Constant) and isinstance(key.value, str):
                    keys_used.add(key.value)
    definitions = [
        ("Vehicle speed", "m/s", "matched_chassis", ("vehicle_speed_average",)),
        ("Wheel acceleration (adaptive 7-6-5-4-1 Hz)", "m/s2", "matched_chassis", ("accleration_on_wheel",)),
        ("Slope acceleration", "m/s2", "matched_msd_control", ("slope_acc",)),
        ("Front range", "m", "matched_fusion", ("closest_obj_x",)),
        ("Front TTC", "s", "matched_fusion", ("min_ttc",)),
        ("Front ID", "id", "matched_fusion", ("closest_obj_id",)),
        ("Set speed", "m/s", "unp_frame_data", ("Acc_info", "SetSpeed")),
        ("NP on", "state", "unp_frame_data", ("NP_State", "f_Np_on")),
        ("Pedal override", "state", "matched_chassis", ("throttle_override",)),
        ("Curvature limit enabled", "state", "unp_frame_data", ("curvature_info", "is_curv_v_limit_enable")),
        ("Curvature speed limit", "m/s", "unp_frame_data", ("curvature_info", "curv_velocity_limit")),
    ]
    series = []
    missing = []
    if metric_module is not None and Path(metric_module.__file__).stem.startswith("traffic_light_stop2go_"):
        from longitudinal_preprocessor import debounced_traffic_stop_flags

        traffic = [(frame.get("unp_frame_data") or {}).get("TrafficLight") or {} for frame in frames]
        axis = np.asarray([numeric(frame.get("unp_timestamp_ms")) for frame in frames]) / 1000 - origin
        series.extend([
            PlotSeries("stop_flag (raw)", "state", axis, np.asarray([
                numeric(item.get("f_RedLightOn")) if item.get("has_redlight_state", True) else np.nan
                for item in traffic
            ]), "Traffic stop state"),
            PlotSeries("stop_flag (debounced)", "state", axis,
                       np.asarray([numeric(value) for value in debounced_traffic_stop_flags(frames)]),
                       "Traffic stop state"),
            PlotSeries("Stop-line distance", "m", axis,
                       np.asarray([numeric(item.get("stop_distance")) if item.get("has_stop_distance", True)
                                   else np.nan for item in traffic])),
            PlotSeries("Stationary", "state", axis, np.asarray([
                numeric((frame.get("matched_chassis") or {}).get("stationary")) for frame in frames
            ])),
        ])
        wheel = {
            numeric(chassis.get("timestamp_ms")): numeric(chassis.get("accleration_on_wheel"))
            for frame in frames if (chassis := frame.get("matched_chassis"))
            and np.isfinite(numeric(chassis.get("timestamp_ms")))
        }
        wheel_ms = np.asarray(sorted(wheel), dtype=float)
        if wheel_ms.size:
            values = np.asarray([wheel[stamp] for stamp in wheel_ms])
            series.insert(0, PlotSeries("Wheel jerk (robust quadratic 0.4s)", "m/s3", wheel_ms / 1000 - origin,
                                       jerk_from_acceleration(wheel_ms / 1000, values)))
    if metric_module is not None and hasattr(metric_module, "smooth_samples"):
        from acceleration_smoothing import plot_curves

        curves = []
        token = plot_curves.set(curves)
        try:
            metric_module._core_process(frames)
        finally:
            plot_curves.reset(token)
        if curves:
            # Separate scenes with NaN so the graph never joins unrelated windows.
            times, values = [], []
            for curve in sorted(curves, key=lambda item: next(iter(item))):
                times.extend(t / 1000.0 - origin for t in curve)
                values.extend(curve.values())
                times.append(times[-1])
                values.append(np.nan)
            series.append(PlotSeries("Screening acceleration (adaptive 7-6-5-4-1 Hz)", "m/s2",
                                     np.asarray(times), np.asarray(values)))
    for label, unit, source, keys in definitions:
        samples = {}
        for frame in frames:
            data = frame.get(source) or {}
            timestamp = numeric(data.get("timestamp_ms", frame.get("unp_timestamp_ms")))
            value = data
            for key in keys:
                value = value.get(key) if isinstance(value, dict) else None
            if np.isfinite(timestamp):
                samples[timestamp / 1000.0 - origin] = numeric(value)
        t = np.asarray(sorted(samples), dtype=float)
        values = np.asarray([samples[time] for time in t], dtype=float)
        if np.any(np.isfinite(values)):
            series.append(PlotSeries(label, unit, t, values))
        else:
            missing.append(label)
    raw_wheel = {}
    samples = {}
    for frame in frames:
        chassis = frame.get("matched_chassis") or {}
        control = frame.get("matched_msd_control") or {}
        timestamp = numeric(chassis.get("timestamp_ms"))
        if np.isfinite(timestamp):
            if chassis.get("accleration_on_wheel_raw") is not None:
                raw_wheel[timestamp / 1000.0 - origin] = numeric(chassis["accleration_on_wheel_raw"])
            samples[timestamp / 1000.0 - origin] = (
                numeric(chassis.get("accleration_on_wheel")) + numeric(control.get("slope_acc")))
    if raw_wheel:
        times = np.asarray(sorted(raw_wheel), dtype=float)
        series.append(PlotSeries("Wheel acceleration (raw)", "m/s2", times,
                                 np.asarray([raw_wheel[time] for time in times])))
    t = np.asarray(sorted(samples), dtype=float)
    acceleration = np.asarray([samples[time] for time in t], dtype=float)
    if np.count_nonzero(np.isfinite(acceleration)) >= 2:
        series.append(PlotSeries("Total acceleration (wheel + slope)", "m/s2", t, acceleration))
        series.append(PlotSeries("Total sustained jerk (robust quadratic 0.4s)", "m/s3", t,
                                 jerk_from_acceleration(t, acceleration)))
    else:
        missing.append("Total acceleration / jerk")
    # Keep planning and geometric targets separate rather than implying one selected target.
    for index in (0, 1):
        for key, unit in (("x", "m"), ("ttc", "s"), ("id", "id")):
            samples = {}
            for frame in frames:
                fusion = frame.get("matched_fusion") or {}
                targets = fusion.get("following_candidates", [])
                if len(targets) <= index:
                    value = None
                else:
                    value = targets[index].get(key)
                timestamp = numeric(fusion.get("timestamp_ms", frame.get("unp_timestamp_ms")))
                if np.isfinite(timestamp):
                    samples[timestamp / 1000.0 - origin] = numeric(value)
            t = np.asarray(sorted(samples), dtype=float)
            values = np.asarray([samples[time] for time in t], dtype=float)
            if np.any(np.isfinite(values)):
                series.append(PlotSeries(f"Candidate {index + 1} {key}", unit, t, values))
    # All numeric preprocessed fields remain available as evidence, including
    # nested target candidates and the flags used by shared scene predicates.
    def leaves(value, prefix):
        if isinstance(value, dict):
            for key, child in value.items():
                if key not in {"timestamp_ms", "raw_content"} and not excluded_signal(str(key)):
                    yield from leaves(child, prefix + "." + str(key))
        elif isinstance(value, list):
            for index, child in enumerate(value):
                yield from leaves(child, prefix + f"[{index}]")
        elif isinstance(value, (int, float, bool)):
            key = prefix.rsplit(".", 1)[-1]
            if keys_used is None or key in keys_used:
                yield prefix, numeric(value)

    priority = len(series)
    channels = {}
    for frame in frames:
        for source in ("unp_frame_data", "matched_chassis", "matched_fusion",
                       "matched_msd_control", "matched_body", "matched_mff_info"):
            data = frame.get(source) or {}
            timestamp = numeric(data.get("timestamp_ms", frame.get("unp_timestamp_ms")))
            if not np.isfinite(timestamp):
                continue
            for key, value in leaves(data, source):
                channels.setdefault(key, {})[timestamp / 1000.0 - origin] = value
    for key, samples in sorted(channels.items()):
        axis = np.asarray(sorted(samples), dtype=float)
        series.append(PlotSeries(key, "raw", axis, np.asarray([samples[t] for t in axis])))
    road = vertical_series(
        (sample for frame in frames for sample in frame.get("_road_excitation_samples", [])), origin
    )
    if road:
        series[0:0] = road
    else:
        missing.append("/mla/egopose.acceleration.acceleration_local.az")
    if metric_module is not None and Path(metric_module.__file__).stem == "stop_jerk":
        for source, keys in (
            ("control", (("acc_ego_real", "m/s2"), ("acc_ego_real_raw", "m/s2"), ("acc_ref", "m/s2"))),
            ("chassis", (("vehicle_speed_average", "m/s"), ("stationary", "state"), ("throttle_override", "state"))),
        ):
            for key, unit in keys:
                samples = {row["timestamp_ms"]: numeric(row.get(key))
                           for frame in frames for row in frame.get("_stop_jerk_sources", {}).get(source, [])}
                axis = np.asarray(sorted(samples), dtype=float)
                values = np.asarray([samples[t] for t in axis])
                if np.any(np.isfinite(values)):
                    label = ("Stop jerk actual acceleration (adaptive 7-6-5-4-1 Hz)" if key == "acc_ego_real"
                             else "Stop jerk source: " + key)
                    series.insert(0 if source == "control" else priority, PlotSeries(
                        label, unit, axis / 1000 - origin, values))
                    if key == "acc_ego_real" and np.all(np.isfinite(values)):
                        series.insert(0, PlotSeries("Stop jerk actual jerk", "m/s3", axis / 1000 - origin,
                                                 jerk_from_acceleration(axis / 1000, values)))
                else:
                    missing.append("Stop jerk original samples: " + key)
    return series, missing


def event_spans(detail: str) -> list[tuple[float, float]]:
    number = r"([-+]?\d+(?:\.\d+)?)"
    pattern = (rf"\[Event\b[^\]]*\b(?:start\s*=\s*{number}\s*,\s*end\s*=\s*{number})")
    spans = []
    for start, end in re.findall(pattern, detail, flags=re.IGNORECASE):
        left, right = float(start), float(end)
        if np.isfinite(left) and np.isfinite(right) and 0 <= left <= right:
            spans.append((left, right))
    return spans


def problem_annotations(detail: str, pipeline: str, origin: float, plot_range=None):
    """Translate logged event times to the same axis as the plotted signals."""
    if pipeline == "can":
        def offset(start, end):
            # CAN CSV Event start/end are already relative to the recording.
            # Older details and transition times can still use the CAN clock.
            if plot_range is not None:
                left, right = plot_range
                if left <= end and start <= right:
                    return 0.0
            return origin

        spans = []
        for start, end in event_spans(detail):
            shift = offset(start, end)
            spans.append((start - shift, end - shift))
        transition_times = re.findall(r"\[Event\s+state1_start=[\d.]+,\s*state2_return=([\d.]+)", detail)
        exit_times = re.findall(r"\[Event\s+trigger_time=[\d.]+,\s*acc_exit_time=([\d.]+)", detail)
        torque_times = re.findall(
            r"\[Event\s+start=[\d.]+,\s*end=([\d.]+),\s*(?:delay_ms|target_nm)=",
            detail,
        )
        points = [float(time) for time in transition_times + exit_times + torque_times]
        relative_points = [point - offset(point, point) for point in points]
        relative_points.extend(float(value) / 1000.0 - origin for value in
                               re.findall(r"\[BadPoint\s+time_ms=([-+]?\d+(?:\.\d+)?)\]", detail))
        return spans, relative_points
    number = r"([-+]?\d+(?:\.\d+)?)"
    fields = ("time", "min_decel_time", "min_spd_time", "min_jerk_time",
              "max_jerk_time", "max_acc_val_time", "max_accel_time", "max_acc_time_ms",
              "min_vel_time_ms", "max_vel_time_ms", "ego_car_start_time_ms", "fusion_ttc_time_ms",
              "stop_ms", "t2_time_ms")
    points = [float(value) / 1000.0 - origin for value in
              re.findall(rf"\[BadPoint\s+time_ms={number}\]", detail)]
    launch_spans = []
    for entry in re.findall(r"\[((?:[^\[\]]|\[[^\[\]]*\])+)\]", detail):
        if entry.startswith("GreenLaunch "):
            stamps = dict(re.findall(rf"\b(move_ms|release_ms|end_ms)={number}", entry))
            if {"move_ms", "release_ms", "end_ms"} <= stamps.keys():
                move, release, end = (float(stamps[key]) / 1000 - origin
                                      for key in ("move_ms", "release_ms", "end_ms"))
                launch_spans.append((move, end))
                points.extend((move, release, end))
        if entry.startswith("跟停双口径 "):
            points.extend(float(value) - origin for value in re.findall(
                rf"\b(?:risk_time_s|brake_time_s|peak_time_s)={number}", entry))
        if "Dangerous!" in entry or entry.startswith("刹停顿挫 "):
            points.extend(float(value) / 1000.0 - origin for value in
                          re.findall(rf"\b(?:{'|'.join(fields)})\s*[:=]\s*{number}", entry))
    return launch_spans, sorted(set(points))


def plot_font() -> ImageFont.ImageFont:
    candidates = [
        Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts" / "msyh.ttc",
        Path(os.sep).joinpath("usr", "share", "fonts", "opentype", "noto", "NotoSansCJK-Regular.ttc"),
        Path(os.sep).joinpath("usr", "share", "fonts", "truetype", "wqy", "wqy-zenhei.ttc"),
    ]
    for path in candidates:
        if path.is_file():
            return ImageFont.truetype(str(path), 18)
    return ImageFont.load_default()


def draw_overview(series: list[PlotSeries], title: str, spans: list[tuple[float, float]], path: Path,
                  markers=(), *, problem_label=None) -> None:
    if len(series) > 18:
        for index, start_index in enumerate(range(0, len(series), 18), 1):
            page_path = path if index == 1 else path.with_name(f"{path.stem}_page{index:02d}.png")
            draw_overview(series[start_index:start_index + 18], f"{title} | page {index}", spans, page_path, markers, problem_label=problem_label)
        return
    available = [item for item in series if np.count_nonzero(
        np.isfinite(item.time_s) & np.isfinite(item.values)) >= 2]
    if not available:
        raise ValueError("没有至少两个有效采样点的关键信号")
    groups: dict[str, list[PlotSeries]] = {}
    for item in available:
        groups.setdefault(item.group or item.unit, []).append(item)
    panels = []
    for unit, items in groups.items():
        count = len(items) if items[0].group else (1 if unit == "raw" else 3)
        panels.extend((items[0].unit, items[index:index + count]) for index in range(0, len(items), count))
    width, panel_height = 1500, 260
    image = Image.new("RGB", (width, 110 + len(panels) * panel_height), "#f6f8fc")
    draw = ImageDraw.Draw(image)
    font = plot_font()
    draw.text((20, 15), title, font=font, fill="#202c40")
    draw.text((20, 45), "Folder overview (not an individual event); time relative to primary recording start.",
              font=font, fill="#536176")
    draw.text((20, 72), "Red circles: problem points / event boundaries. Shading: event duration.",
              font=font, fill="#536176")
    start = min(float(np.min(item.time_s[np.isfinite(item.time_s)])) for item in available)
    end = max(float(np.max(item.time_s[np.isfinite(item.time_s)])) for item in available)
    if end <= start:
        raise ValueError("信号时间范围不足")
    for index, (unit, items) in enumerate(panels):
        left, right, top, bottom = 95, width - 25, 185 + index * panel_height, 325 + index * panel_height
        all_values = np.concatenate([item.values[np.isfinite(item.values)] for item in items])
        low, high = float(np.min(all_values)), float(np.max(all_values))
        margin = max((high - low) * .08, .1)
        low, high = low - margin, high + margin
        x = lambda value: left + (value - start) / (end - start) * (right - left)
        y = lambda value: bottom - (value - low) / (high - low) * (bottom - top)
        draw.rectangle((left, top, right, bottom), fill="white", outline="#ced6e2")
        for a, b in spans:
            if b >= start and a <= end:
                draw.rectangle((x(max(a, start)), top, x(min(b, end)), bottom), fill="#ffe5d4")
        marked_times = sorted(set(markers) if problem_label else {
            *markers, *(time for span in spans for time in span),
        })
        for when in marked_times:
            if start <= when <= end:
                draw.line((x(when), top, x(when), bottom), fill="#dc5050", width=2)
                if problem_label:
                    draw.text((min(x(when) + 4, right - 150), top + 3),
                              f"{problem_label} {when:.3f}s", font=font, fill="#a62929")
        for tick in range(5):
            value = low + (high - low) * tick / 4
            draw.text((5, y(value) - 8), f"{value:.2f}", font=font, fill="#536176")
        for tick in range(6):
            value = start + (end - start) * tick / 5
            draw.text((x(value) - 15, bottom + 5), f"{value:.1f}", font=font, fill="#536176")
        for line_index, item in enumerate(items):
            color = COLORS[line_index % len(COLORS)]
            label = f"{item.label} [{unit}]"
            draw.text((left, top - 68 + line_index * 21), label, font=font, fill=color)
            points = []
            previous = None
            t = item.time_s
            gaps = np.diff(t)
            positive = gaps[gaps > 0]
            gap_limit = max(float(np.median(positive)) * 3, .2) if positive.size else .2
            for time, value in zip(t, item.values):
                if (not np.isfinite(time) or not np.isfinite(value)
                        or (previous is not None and time - previous > gap_limit)):
                    if len(points) > 1:
                        draw.line(points, fill=color, width=2)
                    points = []
                if np.isfinite(time) and np.isfinite(value):
                    points.append((x(time), y(value)))
                previous = time
            if len(points) > 1:
                draw.line(points, fill=color, width=2)
            finite = np.flatnonzero(np.isfinite(t) & np.isfinite(item.values))
            for when in marked_times:
                if not t[finite].min() <= when <= t[finite].max():
                    continue
                sample = finite[np.argmin(abs(t[finite] - when))]
                if abs(t[sample] - when) > gap_limit / 2:
                    continue
                px, py = x(when), y(item.values[sample])
                draw.ellipse((px-5, py-5, px+5, py+5), outline="#d32121", width=2)
    image.save(path)


def embed_plots(sheet: Any, rows: list[dict], load_series: Callable[[dict], tuple[list[PlotSeries], list[str]]],
                directory: Path) -> None:
    from copy import copy
    from openpyxl.drawing.image import Image as ExcelImage
    from openpyxl.styles import Alignment

    directory.mkdir(parents=True, exist_ok=True)
    sheet.cell(1, 11, "关键信号图")
    sheet.cell(1, 12, "绘图状态")
    for column in (11, 12):
        sheet.cell(1, column).font = copy(sheet.cell(1, 10).font)
        sheet.cell(1, column).fill = copy(sheet.cell(1, 10).fill)
        sheet.cell(1, column).alignment = copy(sheet.cell(1, 10).alignment)
    sheet.column_dimensions["K"].width = 125
    sheet.column_dimensions["L"].width = 60
    for index, row in enumerate(rows, start=2):
        path = directory / f"case_{index - 1:04d}.png"
        try:
            series, missing = load_series(row)
            missing = list(missing) + [
                item.label for item in series
                if np.count_nonzero(np.isfinite(item.time_s) & np.isfinite(item.values)) < 2
            ]
            finite_axes = [item.time_s[np.isfinite(item.time_s)] for item in series]
            finite_axes = [axis for axis in finite_axes if axis.size]
            plot_range = (min(axis.min() for axis in finite_axes),
                          max(axis.max() for axis in finite_axes)) if finite_axes else None
            spans, markers = problem_annotations(str(row["detail_content"]), row["pipeline_type"],
                                                 row.get("plot_origin_s", 0.0), plot_range)
            if row.get("metric_name") == "follow_stop_max_acc" and row["pipeline_type"] == "topic":
                origin = row.get("plot_origin_s", 0.0)
                for entry in re.findall(r"\[跟停双口径 ([^\]]+)\]", str(row["detail_content"])):
                    fields = dict(re.findall(r"(\w+)=(-?\d+(?:\.\d+)?)", entry))
                    if not {"window_start_s", "window_end_s"} <= fields.keys():
                        continue
                    axis = np.array([float(fields[k]) - origin for k in ("window_start_s", "window_end_s")])
                    for key, label in (("old_limit", "Previous limit"), ("new_limit", "Dynamic limit")):
                        if key in fields:
                            series.insert(1, PlotSeries(label, "m/s2", axis, np.full(2, float(fields[key]))))
            metric_name = row.get("metric_name", "")
            problem_label = None
            if metric_name.startswith(("drive_torque_response_", "brake_torque_response_")):
                problem_label = "响应异常"
            elif metric_name in {"acc_exit_after_abs", "acc_exit_after_tcs", "acc_exit_after_vse"}:
                problem_label = "ACC退出"
            draw_overview(series, f"{row['output_prefix']} | {Path(row['folder_path']).name}",
                          spans, path, markers, problem_label=problem_label)
            image = ExcelImage(path)
            scale = min(880 / image.width, 520 / image.height)
            image.width *= scale
            image.height *= scale
            sheet.add_image(image, f"K{index}")
            sheet.row_dimensions[index].height = image.height * .75
            status = "已生成；文件夹整段概览（非单事件判定图）"
            status += "；红圈标注问题时间" if spans or markers else "；结果未记录问题时间"
            if missing:
                status += "；缺少信号或有效采样不足：" + "、".join(missing)
            sheet.cell(index, 12, status)
            print(f"[信号图] {row['output_prefix']} {status}", flush=True)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            status = f"绘图失败：{exc}"
            sheet.cell(index, 11, status)
            sheet.cell(index, 12, status)
            print(f"[信号图] {row['output_prefix']} {row['folder_path']} {status}", flush=True)
        sheet.cell(index, 12).alignment = Alignment(wrap_text=True, vertical="top")
