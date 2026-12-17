from __future__ import annotations

import argparse
import json
import math
import os
import queue
import shutil
import sys
import tempfile
import threading
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

import numpy as np
from openpyxl import load_workbook
from openpyxl.drawing.image import Image as WorkbookImage
from openpyxl.styles import Alignment, Font, PatternFill
from PIL import Image, ImageDraw, ImageFont

from DataMining import h5_files_are_continuous, load_config
from mining_common.adaptive_acceleration import (
    HIGH_EXCITATION_MPS2, MID_EXCITATION_MPS2, SATURATION_MPS2, STRONG_FILTER_START_MPS2, VERTICAL_REFERENCE_MPS2,
)
from metric_utils import effective_ttc, jerk_from_acceleration, time_window_moving_average
from metric_display_names import metric_display_name
from signal_preprocessor import SignalFrame, build_signal_frame, stitch_signal_frames


BAD_CASE_SHEET_NAME = "Bad Case提取"
DEFAULT_OUTPUT_NAME = "bad_case_report_with_image.xlsx"
IMAGE_HEADER = "关键信号图"
STATUS_HEADER = "绘图状态"
PLOT_WIDTH = 1180
PLOT_HEIGHT = 650
EXCEL_IMAGE_WIDTH = 930
EXCEL_IMAGE_HEIGHT = 512


@dataclass
class CaseRow:
    row_index: int
    metric_name: str
    source_path: str
    start_s: float
    end_s: float
    severity: Any
    message: str
    values: Dict[str, Any] = field(default_factory=dict)


@dataclass
class PlotLine:
    label: str
    values: np.ndarray
    color: Tuple[int, int, int]
    step: bool = False


@dataclass
class PlotPanel:
    title: str
    unit: str
    lines: List[PlotLine]
    fixed_range: Optional[Tuple[float, float]] = None
    thresholds: List[Tuple[str, float]] = field(default_factory=list)
    highlight: Optional[np.ndarray] = None
    markers: List[Tuple[str, float]] = field(default_factory=list)


class FontSet:
    def __init__(self) -> None:
        self.title = load_font(25, True)
        self.header = load_font(18, True)
        self.normal = load_font(15, False)
        self.small = load_font(12, False)


class FrameCache:
    def __init__(self, config: Mapping[str, Any], manifest: Mapping[str, Any]) -> None:
        self.config = config
        self.manifest = manifest
        self.cache: Dict[str, SignalFrame] = {}

    def get(self, source_path: str, needed_end_s: float) -> SignalFrame:
        normalized = str(Path(source_path).resolve())
        cache_key = "%s|%.1f" % (normalized, math.ceil(max(needed_end_s, 0.0) / 300.0))
        cached = self.cache.get(cache_key)
        if cached is not None and cached.length and needed_end_s > float(cached.time_s[-1]) + 1e-9:
            self.cache.pop(cache_key)
        if cache_key not in self.cache:
            if len(self.cache) >= 2:
                self.cache.pop(next(iter(self.cache)))
            self.cache[cache_key] = self._build_frame(normalized, needed_end_s)
        return self.cache[cache_key]

    def _build_frame(self, source_path: str, needed_end_s: float) -> SignalFrame:
        frame = build_signal_frame(source_path, self.config, for_bad_case=True)
        if frame.length < 2 or needed_end_s <= float(frame.time_s[-1]) + 1e-9:
            return frame

        h5_files = [str(Path(item).resolve()) for item in self.manifest.get("h5_files", [])]
        try:
            current_index = h5_files.index(str(Path(source_path).resolve()))
        except ValueError:
            return frame
        if current_index + 1 >= len(h5_files):
            return frame

        next_path = h5_files[current_index + 1]
        is_continuous, next_offset_s, _boundary_gap_s = h5_files_are_continuous(
            source_path,
            next_path,
            frame,
            float(self.config.get("defaults", {}).get("h5_stitch_max_gap_s", 5.0)),
        )
        if not is_continuous:
            return frame
        next_frame = build_signal_frame(next_path, self.config, for_bad_case=True)
        # A channel can be present only in the second recording.
        for name in next_frame.fields.keys() - frame.fields.keys():
            frame.fields[name] = np.full(frame.length, np.nan)
        return stitch_signal_frames(frame, next_frame, next_offset_s)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Add key signal plots to bad_case_report.xlsx.")
    parser.add_argument("--input", type=Path, help="bad_case_report.xlsx path")
    parser.add_argument("--output", type=Path, default=None, help="output xlsx path")
    args = parser.parse_args(argv)
    if args.input:
        output = generate_report_with_images(args.input, args.output, print)
        print("Output written: %s" % output)
        return 0
    launch_gui()
    return 0


def launch_gui() -> None:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    root = tk.Tk()
    root.title("Bad Case 报告信号图生成工具")
    root.geometry("760x430")
    root.minsize(680, 360)

    selected_path = tk.StringVar()
    status_var = tk.StringVar(value="请选择 bad_case_report.xlsx")
    log_queue: "queue.Queue[Tuple[str, str]]" = queue.Queue()

    def browse_file() -> None:
        path = filedialog.askopenfilename(
            title="选择 bad_case_report.xlsx",
            filetypes=[("Excel 工作簿", "*.xlsx"), ("所有文件", "*.*")],
        )
        if path:
            selected_path.set(path)
            status_var.set("已选择：%s" % path)

    def append_log(text: str) -> None:
        log_text.configure(state="normal")
        log_text.insert("end", text + "\n")
        log_text.see("end")
        log_text.configure(state="disabled")

    def set_running(running: bool) -> None:
        run_button.configure(state=("disabled" if running else "normal"))
        browse_button.configure(state=("disabled" if running else "normal"))
        progress.configure(mode=("indeterminate" if running else "determinate"))
        if running:
            progress.start(12)
        else:
            progress.stop()
            progress["value"] = 0

    def run_worker() -> None:
        input_text = selected_path.get().strip()
        if not input_text:
            messagebox.showwarning("请选择文件", "请先选择 bad_case_report.xlsx")
            return
        input_path = Path(input_text)
        if not input_path.exists():
            messagebox.showerror("文件不存在", str(input_path))
            return
        set_running(True)
        status_var.set("正在生成信号图，请稍等...")
        append_log("开始处理：%s" % input_path)

        def worker() -> None:
            try:
                output = generate_report_with_images(input_path, None, lambda msg: log_queue.put(("log", msg)))
                log_queue.put(("done", str(output)))
            except Exception:
                log_queue.put(("error", traceback.format_exc()))

        threading.Thread(target=worker, daemon=True).start()

    def poll_queue() -> None:
        try:
            while True:
                kind, payload = log_queue.get_nowait()
                if kind == "log":
                    append_log(payload)
                elif kind == "done":
                    set_running(False)
                    status_var.set("完成：%s" % payload)
                    append_log("完成输出：%s" % payload)
                    messagebox.showinfo("生成完成", "已生成：\n%s" % payload)
                elif kind == "error":
                    set_running(False)
                    status_var.set("生成失败")
                    append_log(payload)
                    messagebox.showerror("生成失败", payload[-1800:])
        except queue.Empty:
            pass
        root.after(150, poll_queue)

    frame = ttk.Frame(root, padding=16)
    frame.pack(fill="both", expand=True)
    ttk.Label(frame, text="选择 bad_case_report.xlsx：").grid(row=0, column=0, sticky="w")
    entry = ttk.Entry(frame, textvariable=selected_path)
    entry.grid(row=1, column=0, sticky="ew", padx=(0, 10), pady=(6, 10))
    browse_button = ttk.Button(frame, text="浏览...", command=browse_file)
    browse_button.grid(row=1, column=1, sticky="ew", pady=(6, 10))
    run_button = ttk.Button(frame, text="生成 with_image 报告", command=run_worker)
    run_button.grid(row=2, column=1, sticky="ew", pady=(0, 10))
    progress = ttk.Progressbar(frame)
    progress.grid(row=2, column=0, sticky="ew", padx=(0, 10), pady=(0, 10))
    ttk.Label(frame, textvariable=status_var).grid(row=3, column=0, columnspan=2, sticky="w", pady=(0, 8))
    log_text = tk.Text(frame, height=12, state="disabled", wrap="word")
    log_text.grid(row=4, column=0, columnspan=2, sticky="nsew")
    scrollbar = ttk.Scrollbar(frame, command=log_text.yview)
    scrollbar.grid(row=4, column=2, sticky="ns")
    log_text.configure(yscrollcommand=scrollbar.set)
    frame.columnconfigure(0, weight=1)
    frame.rowconfigure(4, weight=1)
    poll_queue()
    root.mainloop()


def generate_report_with_images(
    bad_case_report_path: Path,
    output_path: Optional[Path] = None,
    log: Optional[Callable[[str], None]] = None,
    config: Optional[Mapping[str, Any]] = None,
) -> Path:
    logger = log or print
    input_path = Path(bad_case_report_path).resolve()
    if not input_path.exists():
        raise FileNotFoundError("未找到 bad_case_report.xlsx：%s" % input_path)
    if output_path is None:
        output_path = input_path.with_name(DEFAULT_OUTPUT_NAME)
    else:
        output_path = Path(output_path).resolve()

    manifest = load_manifest(input_path.parent)
    if config is None:
        config_path = resolve_config_path(input_path.parent, manifest)
        logger("使用配置：%s" % config_path)
        config = load_config(config_path)
    frame_cache = FrameCache(config, manifest)

    workbook = load_workbook(input_path)
    if "信号图详情" in workbook.sheetnames:
        del workbook["信号图详情"]
    sheet = workbook[BAD_CASE_SHEET_NAME] if BAD_CASE_SHEET_NAME in workbook.sheetnames else workbook.active
    header_map = header_columns(sheet)
    cases = read_cases(sheet, header_map)
    logger("读取到 %d 条 case" % len(cases))

    image_col = ensure_output_columns(sheet)
    page_columns = {cell.column - 1 for cell in sheet[1] if str(cell.value).startswith("信号图第")}
    sheet._images = [
        image for image in sheet._images
        if not (
            hasattr(image.anchor, "_from")
            and image.anchor._from.col in {image_col - 1, *page_columns}
            and image.anchor._from.row >= 1
        )
    ]
    for col in page_columns:
        sheet.column_dimensions[sheet.cell(1, col + 1).column_letter].width = 13
        for row in range(1, sheet.max_row + 1):
            sheet.cell(row, col + 1).value = None
    output_path.parent.mkdir(parents=True, exist_ok=True)
    plot_dir = output_path.parent / (output_path.stem + "_signal_plots")
    plot_dir.mkdir(exist_ok=True)
    temp_dir = Path(tempfile.mkdtemp(prefix="bad_case_signal_plots_", dir=output_path.parent))
    failures = 0
    try:
        for index, case in enumerate(cases, 1):
            logger("[%d/%d] %s %.3f-%.3fs" % (index, len(cases), case.metric_name, case.start_s, case.end_s))
            try:
                needed_end = max([case.end_s] + [stamp for _, stamp in evidence_markers(case)])
                frame = frame_cache.get(case.source_path, needed_end)
                image_path = temp_dir / ("case_%04d.png" % index)
                draw_case_plot(
                    frame, case, image_path,
                    powertrain_type=frame_cache.config.get("powertrain_type"),
                    brake_interface=frame_cache.config.get("brake_interface", "Fx"),
                )
                add_image_to_sheet(sheet, case.row_index, image_col, image_path)
                full_image = plot_dir / image_path.name
                shutil.copy2(image_path, full_image)
                status_cell = sheet.cell(case.row_index, image_col + 1, "已生成")
                status_cell.hyperlink = None
                status_cell.style = "Normal"
            except Exception as exc:
                failures += 1
                sheet.cell(row=case.row_index, column=image_col, value="绘图失败：%s" % exc)
                sheet.cell(case.row_index, image_col + 1, "绘图失败：%s" % exc)
                sheet.cell(row=case.row_index, column=image_col).alignment = Alignment(wrap_text=True, vertical="center")
                logger("  绘图失败：%s" % exc)

        style_output_workbook(sheet, image_col)
        saved_path = temp_dir / "report.xlsx"
        workbook.save(saved_path)
        saved_path.replace(output_path)
        logger("信号图报告保存：%s；成功 %d，失败 %d" % (output_path, len(cases) - failures, failures))
        return output_path
    finally:
        workbook.close()
        shutil.rmtree(temp_dir, ignore_errors=True)


def load_manifest(report_dir: Path) -> Dict[str, Any]:
    manifest_path = report_dir / "run_manifest.json"
    if not manifest_path.exists():
        return {}
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("run_manifest.json 必须为 JSON 对象：%s" % manifest_path)
    return data


def resolve_config_path(report_dir: Path, manifest: Mapping[str, Any]) -> Path:
    candidates: List[Path] = []
    manifest_config = manifest.get("config_path")
    if manifest_config:
        candidates.append(Path(str(manifest_config)))
    candidates.append(report_dir / "config.json")
    candidates.append(Path.cwd() / "config.json")
    bundle_dir = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    candidates.append(bundle_dir / "config.json")
    candidates.append(Path(__file__).resolve().parent / "config.json")
    for candidate in candidates:
        try:
            if candidate.exists():
                return candidate.resolve()
        except OSError:
            continue
    raise FileNotFoundError("未找到 config.json。请确认 bad_case_report.xlsx 同目录有 run_manifest.json，或将工具放在工程目录运行。")


def header_columns(sheet: Any) -> Dict[str, int]:
    mapping: Dict[str, int] = {}
    for cell in sheet[1]:
        value = normalize_header(cell.value)
        if value:
            mapping[value] = int(cell.column)
    return mapping


def normalize_header(value: Any) -> str:
    return "" if value is None else str(value).strip().replace(" ", "")


def read_cases(sheet: Any, header_map: Mapping[str, int]) -> List[CaseRow]:
    source_col = require_header(header_map, "文件路径")
    metric_col = header_map.get("指标Key") or require_header(header_map, "指标名称")
    start_col = require_header(header_map, "开始时间(s)")
    end_col = require_header(header_map, "结束时间(s)")
    severity_col = header_map.get("严重程度得分")
    message_col = header_map.get("问题内容")
    values_col = header_map.get("判定数据")
    cases: List[CaseRow] = []
    for row_index in range(2, sheet.max_row + 1):
        source_path = str(sheet.cell(row=row_index, column=source_col).value or "").strip()
        if not source_path or source_path == "无匹配Bad Case":
            continue
        start_s = as_float(sheet.cell(row=row_index, column=start_col).value)
        end_s = as_float(sheet.cell(row=row_index, column=end_col).value)
        if start_s is None or end_s is None:
            continue
        if end_s < start_s:
            start_s, end_s = end_s, start_s
        values = {}
        if values_col:
            raw_values = sheet.cell(row_index, values_col).value
            if raw_values:
                values = json.loads(str(raw_values))
                if not isinstance(values, dict):
                    raise ValueError("第%d行判定数据必须为 JSON 对象" % row_index)
        cases.append(
            CaseRow(
                row_index=row_index,
                metric_name=str(sheet.cell(row=row_index, column=metric_col).value or "").strip(),
                source_path=source_path,
                start_s=float(start_s),
                end_s=float(end_s),
                severity=sheet.cell(row=row_index, column=severity_col).value if severity_col else "",
                message=str(sheet.cell(row=row_index, column=message_col).value or "") if message_col else "",
                values=values,
            )
        )
    return cases


def require_header(header_map: Mapping[str, int], name: str) -> int:
    key = normalize_header(name)
    if key not in header_map:
        raise KeyError("bad_case_report.xlsx 缺少列：%s" % name)
    return header_map[key]


def as_float(value: Any) -> Optional[float]:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def ensure_output_columns(sheet: Any) -> int:
    existing: Optional[int] = None
    for cell in sheet[1]:
        if normalize_header(cell.value) == IMAGE_HEADER:
            existing = int(cell.column)
            break
    image_col = existing or (sheet.max_column + 1)
    header = sheet.cell(row=1, column=image_col, value=IMAGE_HEADER)
    header.font = Font(bold=True, color="FFFFFF")
    header.fill = PatternFill("solid", fgColor="1F4E78")
    header.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    sheet.column_dimensions[header.column_letter].width = 132
    status = sheet.cell(1, image_col + 1, STATUS_HEADER)
    status.font = Font(bold=True)
    sheet.column_dimensions[status.column_letter].width = 42
    return image_col


def add_image_to_sheet(sheet: Any, row_index: int, image_col: int, image_path: Path) -> None:
    image = WorkbookImage(str(image_path))
    image.width = EXCEL_IMAGE_WIDTH
    with Image.open(image_path) as source:
        image.height = source.height * EXCEL_IMAGE_WIDTH / source.width
    sheet.row_dimensions[row_index].height = min(image.height * 0.75 + 8, 409)
    if image.height > 530:
        image.width *= 530 / image.height
        image.height = 530
    sheet.add_image(image, "%s%d" % (sheet.cell(row=1, column=image_col).column_letter, row_index))
    cell = sheet.cell(row=row_index, column=image_col)
    cell.value = ""
    cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)


def style_output_workbook(sheet: Any, image_col: int) -> None:
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions
    for row in range(2, sheet.max_row + 1):
        for col in range(1, sheet.max_column + 1):
            sheet.cell(row=row, column=col).alignment = Alignment(vertical="center", wrap_text=True)


def draw_case_plot(frame: SignalFrame, case: CaseRow, output_path: Path, *, powertrain_type=None, brake_interface="Fx") -> None:
    if frame.length < 2:
        raise ValueError("H5 信号长度不足")
    t = frame.time_s.astype(float)
    start_s, end_s = case.start_s, case.end_s
    if start_s > float(t[-1]) or end_s < float(t[0]):
        raise ValueError("case 时间 %.3f-%.3fs 不在 H5 时间范围 %.3f-%.3fs 内" % (start_s, end_s, float(t[0]), float(t[-1])))

    window_start, window_end = plot_window_bounds(t, start_s, end_s)
    mask = (t >= window_start) & (t <= window_end)
    if int(np.sum(mask)) < 2:
        raise ValueError("case 附近可绘制采样点不足")

    panels = build_panels(frame, case.metric_name, mask, powertrain_type=powertrain_type,
                          brake_interface=brake_interface)
    if not panels:
        raise ValueError("没有可绘制的关键信号")

    evidence = build_evidence_panel(frame, case, mask)
    measure = case.values.get("screening_measure")
    if ((case.values.get("acceleration_filter") or case.values.get("acceleration_smoothing_window_s"))
            and measure in {"smoothed_decel_range", "ttc_at_ego_decel"}):
        event_mask = (t >= case.start_s) & (t <= case.end_s)
        field = "acceleration" if measure == "smoothed_decel_range" else "acceleration_total"
        raw = frame.col(field).astype(float)[event_mask]
        smoothed = raw
        curve = np.full(t.shape, np.nan)
        curve[event_mask] = np.where(np.isfinite(raw), smoothed, np.nan)
        panels.insert(0, PlotPanel("判定用纵向加速度", "m/s2", [
            PlotLine("区间内加速度（自适应低通）", curve[mask], (226, 139, 29)),
        ], thresholds=[("减速触发阈值", -0.5)] if measure == "ttc_at_ego_decel" else []))
    if evidence is not None:
        panels.insert(0, evidence)
    markers = evidence_markers(case)
    for panel in panels:
        panel.markers = markers
    fonts = FontSet()
    # Excel embeds one image per case. Fit all panels in that image, since
    # external continuation pages are not visible in the workbook.
    columns = max(1, math.ceil(math.sqrt(len(panels) * 240 * EXCEL_IMAGE_WIDTH / (PLOT_WIDTH * 530))))
    panel_rows = math.ceil(len(panels) / columns)
    height = max(PLOT_HEIGHT, 180 + panel_rows * 240)
    image = Image.new("RGB", (columns * PLOT_WIDTH, height), (246, 248, 252))
    draw = ImageDraw.Draw(image)
    draw_plot_header(draw, fonts, case, window_start, window_end)

    panel_count = panel_rows
    panel_top = 150
    panel_gap = 12
    panel_height = int((height - panel_top - 22 - panel_gap * (panel_count - 1)) / panel_count)
    rel_t = t[mask]
    for panel_index, panel in enumerate(panels):
        row, column = divmod(panel_index, columns)
        top = panel_top + row * (panel_height + panel_gap)
        left = column * PLOT_WIDTH
        box = (left + 22, top, left + PLOT_WIDTH - 22, top + panel_height)
        draw_panel(draw, box, panel, rel_t, start_s, end_s, fonts)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    image.save(output_path)


def plot_window_bounds(t: np.ndarray, start_s: float, end_s: float) -> Tuple[float, float]:
    duration = max(end_s - start_s, 0.2)
    pad = min(max(duration * 0.35, 3.0), 8.0)
    window_start = max(float(t[0]), start_s - pad)
    window_end = min(float(t[-1]), end_s + pad)
    if window_end <= window_start:
        window_end = min(float(t[-1]), window_start + 1.0)
    return window_start, window_end


def draw_plot_header(draw: ImageDraw.ImageDraw, fonts: FontSet, case: CaseRow, window_start: float, window_end: float) -> None:
    title = "%s | %.3f-%.3fs" % (Path(case.source_path).name, case.start_s, case.end_s)
    draw.text((22, 14), title, fill=(15, 23, 42), font=fonts.title)
    subtitle = "指标：%s    严重度：%s    展示窗口：%.1f-%.1fs" % (
        metric_display_name(case.metric_name),
        case.severity,
        window_start,
        window_end,
    )
    draw.text((22, 46), subtitle, fill=(55, 70, 92), font=fonts.normal)
    if case.message:
        draw.text((22, 69), truncate_text(case.message, 130), fill=(78, 88, 105), font=fonts.small)
    summary = evidence_summary(case)
    draw.text((22, 91), truncate_text(summary, 140), fill=(190, 24, 45), font=fonts.small)
    draw.text((22, 113), "粉色：已识别事件窗口；红线/红点：关键时刻或越界采样；阈值线为筛选标准（非准出标准）",
              fill=(78, 88, 105), font=fonts.small)


def evidence_markers(case: CaseRow) -> List[Tuple[str, float]]:
    if case.metric_name.startswith(("drive_torque_response_", "brake_torque_response_")):
        timestamp = as_float(case.values.get("value_time_s"))
        return [("响应异常", case.end_s if timestamp is None else timestamp)]
    if case.metric_name in {"acc_exit_after_abs", "acc_exit_after_tcs", "acc_exit_after_vse"}:
        timestamp = as_float(case.values.get("acc_exit_time_s"))
        return [("ACC退出", case.end_s if timestamp is None else timestamp)]
    labels = {
        "value_time_s": "判定值时刻",
        "shadow_risk_time_s": "风险出现时刻",
        "shadow_brake_time_s": "自车持续减速起点",
        "low_time_s": "加速度谷值",
        "high_time_s": "加速度峰值",
        "accel_build_start_time_s": "加速度建立起点",
        "trigger_time_s": "功能激活",
        "acc_exit_time_s": "ACC退出",
        "positive_jerk_peak_time_s": "正jerk峰值",
        "negative_jerk_peak_time_s": "负jerk峰值",
        "release_timestamp": "override释放",
        "torque_onset_time_s": "扭矩突变开始",
        "torque_confirm_time_s": "扭矩变化达标",
        "stop_time_s": "刹停时刻",
        "stable_window_start_time_s": "稳定取值起点",
        "stable_window_end_time_s": "稳定取值终点",
    }
    return [
        (label, float(case.values[key])) for key, label in labels.items()
        if as_float(case.values.get(key)) is not None
        and math.isfinite(float(case.values[key]))
    ]


def evidence_summary(case: CaseRow) -> str:
    data = case.values
    if "screening_measure" not in data:
        markers = ", ".join("%s=%.3fs" % item for item in evidence_markers(case))
        return "事件判定窗口 %.3f~%.3fs；%s；组合条件详见问题内容和判定数据" % (
            case.start_s, case.end_s, markers or "无单独的数值判定点记录",
        )
    strict = bool(data.get("screening_strict", False))
    bounds = []
    for key, operator in (("screening_lower", ">" if strict else ">="),
                          ("screening_upper", "<" if strict else "<=")):
        if data.get(key) is not None:
            bounds.append("%s %g" % (operator, float(data[key])))
    markers = ", ".join("%s=%.3fs" % item for item in evidence_markers(case))
    return "判定量 %s=%g；合格范围 %s；%s" % (
        data["screening_measure"], float(data["screening_value"]),
        " 且 ".join(bounds), markers or "按整个事件窗口统计",
    )


def build_evidence_panel(frame: SignalFrame, case: CaseRow, mask: np.ndarray) -> Optional[PlotPanel]:
    data = case.values
    measure = data.get("screening_measure")
    if measure is None:
        return None
    t = frame.time_s.astype(float)
    window = (t >= case.start_s) & (t <= case.end_s)
    units = "m/s2"
    scalar = False
    if measure in {"min_jerk", "max_jerk", "max_abs_jerk"}:
        values = jerk_from_acceleration(t, frame.col("acceleration_total").astype(float))
        if measure == "max_abs_jerk":
            values = np.abs(values)
        units = "m/s3"
    elif measure == "max_acc_time" and (data.get("acceleration_filter") or data.get("acceleration_smoothing_window_s")):
        acceleration = frame.col("acceleration_total").astype(float)[window]
        values = np.full(t.shape, np.nan)
        values[window] = acceleration
    elif measure == "max_abs_smoothed_acc" or (measure in {"min_acc", "min_acc_dynamic", "max_acc"} and (data.get("acceleration_filter") or data.get("acceleration_smoothing_window_s"))):
        acceleration = frame.col("acceleration_total").astype(float)[window]
        smoothed = acceleration
        values = np.full(t.shape, np.nan)
        if measure == "max_abs_smoothed_acc":
            smoothed = np.abs(smoothed)
        values[window] = np.where(np.isfinite(acceleration), smoothed, np.nan)
    elif measure in {"min_acc", "min_acc_dynamic", "max_acc", "max_abs_acc"}:
        values = frame.col("acceleration_total").astype(float)
        if measure == "max_abs_acc":
            values = np.abs(values)
    elif measure in {"min_ttc", "min_ttc_front_decel", "ttc_at_ego_decel"}:
        values = effective_ttc(frame)
        units = "s"
        if measure == "min_ttc_front_decel":
            window &= frame.col("front_accel").astype(float) < -0.5
        elif measure == "ttc_at_ego_decel":
            sample_time = float(data["value_time_s"])
            window[:] = False
            window[int(np.argmin(np.abs(t - sample_time)))] = True
    elif measure in {"min_front_distance", "stop_front_distance"}:
        values = frame.col("front_range").astype(float)
        units = "m"
        if measure == "stop_front_distance":
            if data.get("distance_sample") == "median_1_to_2_seconds_after_stop":
                scalar = True
                window = (
                    (t >= float(data["stable_window_start_time_s"]) - 1e-9)
                    & (t <= float(data["stable_window_end_time_s"]) + 1e-9)
                )
                values = np.where(window, float(data["screening_value"]), np.nan)
            else:
                sample_time = float(data["value_time_s"])
                window[:] = False
                window[int(np.argmin(np.abs(t - sample_time)))] = True
    elif measure == "curvature_min_speed":
        values = frame.col("ego_speed_mps").astype(float)
        units = "m/s"
        window[:] = False
        window[int(np.argmin(np.abs(t - float(data["value_time_s"]))))] = True
    elif measure == "max_acceleration_mps2":
        window = (t >= case.start_s) & (t <= float(data.get("acceleration_window_end_time_s", case.end_s)))
        values = np.full(t.shape, np.nan)
        indices = np.flatnonzero(window)
        if indices.size:
            values[indices] = time_window_moving_average(
                t[indices], frame.col("acceleration").astype(float)[indices], 0.5,
            )
    else:
        scalar = True
        values = np.where(window, float(data["screening_value"]), np.nan)
        if measure in {"max_acc_time", "start_time", "start_latency", "acceleration_build_time_s"}:
            units = "s"
        elif measure == "velocity_fluct":
            units = "m/s"
    thresholds = [
        (label, float(data[key])) for key, label in (
            ("screening_lower", "筛选下限"), ("screening_upper", "筛选上限"),
            ("shadow_old_limit", "旧口径下限")
        ) if data.get(key) is not None
    ]
    bad = np.zeros(t.shape, dtype=bool)
    strict = bool(data.get("screening_strict", False))
    if data.get("screening_lower") is not None:
        lower = float(data["screening_lower"])
        bad |= values <= lower if strict else values < lower
    if data.get("screening_upper") is not None:
        upper = float(data["screening_upper"])
        bad |= values >= upper if strict else values > upper
    title = "判定量（事件统计值，非瞬时曲线）" if scalar else "判定信号（红点为越界采样）"
    return PlotPanel(
        title, units, [PlotLine(str(measure), values[mask], (36, 104, 179))],
        thresholds=thresholds, highlight=(bad & window & np.isfinite(values))[mask],
    )


def build_panels(frame: SignalFrame, metric_name: str, mask: np.ndarray, *, powertrain_type=None, brake_interface="Fx") -> List[PlotPanel]:
    metric = metric_name.lower()
    panels: List[PlotPanel] = []

    trigger_signals = {"acc_exit_after_abs": ("ABS", "abs_active"),
                       "acc_exit_after_tcs": ("TCS", "tcs_active"),
                       "acc_exit_after_vse": ("VSE", "vse_active")}
    if metric in trigger_signals:
        label, field = trigger_signals[metric]
        states = signal_lines(frame, mask, [
            ("IACCAct376", "acc_active", 1.0, (36, 104, 179), True),
            (label + " 激活", field, 1.0, (249, 115, 22), True),
        ])
        return [PlotPanel("状态：功能激活与 ACC 退出", "enum", states)] if states else []

    if metric.startswith(("drive_torque_response_", "brake_torque_response_")):
        for title, unit, spec in (
            ("自车车速", "km/h", ("IVehSpdAvgDrvn_1", "ego_speed", 1.0, (36, 104, 179), False)),
            ("原始纵向加速度", "m/s2", ("原始纵向加速度", "plot_raw_acceleration", 1.0, (129, 141, 155), False)),
        ):
            lines = signal_lines(frame, mask, [spec])
            if lines:
                panels.append(PlotPanel(title, unit, lines))

    if metric.startswith("drive_torque_response_"):
        torque = signal_lines(frame, mask, [
            ("IACCATC_AxlTrqRq", "control_drive_request_torque", 1.0, (36, 104, 179), False),
            ("IActAxleTrq", "actual_drive_torque", 1.0, (249, 115, 22), False),
        ])
        if torque:
            panels.append(PlotPanel("驱动扭矩请求与响应", "Nm", torque))
        states = signal_lines(frame, mask, [
            ("IACCATC_ACCAct", "drive_request_active", 1.0, (36, 104, 179), True),
            ("IACCATCS_RqStat", "acc_request_state", 1.0, (14, 116, 144), True),
        ])
        if states:
            panels.append(PlotPanel("驱动扭矩请求状态", "enum", states))
        return panels

    if metric.startswith("brake_torque_response_"):
        torque = signal_lines(frame, mask, [
            ("IACCBSCE_ACCTrq1", "control_brake_request_torque", 1.0, (36, 104, 179), False),
            ("ICSTBATS_TrqVl", "actual_brake_torque", 1.0, (249, 115, 22), False),
            ("IActAxleTrq", "actual_drive_torque", 1.0, (126, 34, 206), False),
        ])
        if powertrain_type == "ICE":
            torque = [line for line in torque if line.label != "IActAxleTrq"]
        if torque:
            panels.append(PlotPanel("制动扭矩请求与响应分量", "Nm", torque))
        states = signal_lines(frame, mask, [
            ("IACCBSCE_ACCAct1", "brake_request_active", 1.0, (36, 104, 179), True),
            ("IACCBSCE_AutBrkTp1", "brake_request_type", 1.0, (14, 116, 144), True),
            ("IFSRACCBrkngReqDenied", "brake_request_denied", 1.0, (220, 38, 38), True),
            ("IBrkSysAutBrkStat", "brake_system_response", 1.0, (249, 115, 22), True),
            ("IABRS2_ACCAutBkRqPrBsSt", "epb_brake_response", 1.0, (126, 34, 206), True),
        ])
        if states:
            panels.append(PlotPanel("制动请求与响应状态", "enum", states))
        regen = signal_lines(frame, mask, [
            ("IRegenBrkAxTorqRqst", "regen_brake_request_torque", 1.0, (14, 116, 144), False),
        ])
        if regen and powertrain_type != "ICE":
            panels.append(PlotPanel("再生制动扭矩请求", "Nm", regen))
        return panels

    t = frame.time_s
    acceleration = frame.col("acceleration", np.nan).astype(float)
    acc_lines = signal_lines(frame, mask, [
        ("原始纵向加速度", "plot_raw_acceleration", 1.0, (129, 141, 155), False),
        ("纵向加速度", "acceleration", 1.0, (36, 104, 179), False),
        ("MRR_ACCTargetAx", "plot_planned_acceleration", 1.0, (190, 24, 93), False),
    ])
    if frame.has("plot_raw_acceleration"):
        for line in acc_lines:
            if line.label == "纵向加速度":
                line.label = "纵向加速度（7→6→5→4→2 Hz）"
    if acc_lines:
        panels.append(PlotPanel("纵向加速度", "m/s2", acc_lines))
    vertical_lines = signal_lines(frame, mask, [
        ("IIMUVertAccPrim", "vertical_acceleration", 1.0, (14, 116, 144), False),
    ]) or signal_lines(frame, mask, [
        ("IIMUVertAccPrim（原始）", "plot_vertical_acceleration", 1.0, (14, 116, 144), False),
    ])
    if vertical_lines:
        panels.append(PlotPanel("垂向加速度", "m/s2", vertical_lines))
    if frame.has("vertical_acceleration"):
        deviation = np.abs(frame.col("vertical_acceleration", np.nan)[mask] - VERTICAL_REFERENCE_MPS2)
        if np.isfinite(deviation).any():
            panels.append(PlotPanel(
                "Z轴激励", "m/s2",
                [PlotLine("|Z − 9.81|", deviation, (14, 116, 144))],
                thresholds=[("6 Hz", MID_EXCITATION_MPS2), ("5 Hz", STRONG_FILTER_START_MPS2),
                            ("4 Hz", HIGH_EXCITATION_MPS2), ("2 Hz", SATURATION_MPS2)],
            ))
    if frame.has("acceleration"):
        jerk = jerk_from_acceleration(t, acceleration)
        panels.append(PlotPanel(
            "持续 jerk（0.4s稳健二次拟合）", "m/s3",
            [PlotLine("jerk", jerk[mask], (111, 66, 193))],
        ))

    groups = (
        ("车速与设速", "km/h", [
            ("IVehSpdAvgDrvn_1", "ego_speed", 1.0, (5, 150, 105), True),
            ("IVehSpdAvgNDrvn", "ego_speed_non_driven", 1.0, (36, 104, 179), True),
            ("VehSpd_Internal", "plot_eth_speed", 1.0, (111, 66, 193), True),
            ("IACCDrvrSeltdSpd", "set_speed", 1.0, (217, 119, 6), True),
            ("Debug_uint_Reserved_48", "curv_speed_limit", 3.6, (220, 38, 38), True),
        ]),
        ("目标融合与切入状态", "enum", [
            ("FLT1_Fusing_Status", "plot_fusion_status", 1.0, (15, 118, 110), True),
            ("Cut-in flag", "flt1_cutin_flag", 1.0, (220, 38, 38), True),
        ]),
        ("踏板开度", "%", [
            ("IBrkPdlPos", "plot_brake_pedal", 1.0, (220, 38, 38), False),
            ("IAccActPos", "accelerator_pedal_pos", 1.0, (36, 104, 179), False),
        ]),
        ("油门 Override", "enum", [
            ("IAccPdlOvrrdAtv", "pedal_override", 1.0, (220, 38, 38), True),
        ]),
        ("驱动扭矩", "Nm", [
            ("IACCATC_AxlTrqRq", "control_drive_request_torque", 1.0, (22, 101, 52), False),
            ("IActAxleTrq", "actual_drive_torque", 1.0, (36, 104, 179), False),
        ]),
        ("制动扭矩", "Nm", [
            ("IACCBSCE_ACCTrq1", "control_brake_request_torque", 1.0, (37, 99, 235), False),
            ("ICSTBATS_TrqVl", "actual_brake_torque", 1.0, (249, 115, 22), False),
        ]),
        ("变速器挡位", "enum", [
            ("ITransEstGear_TCM", "plot_transmission_gear", 1.0, (36, 104, 179), True),
        ]),
        ("发动机转速", "rpm", [
            ("IEngSpd", "plot_engine_speed", 1.0, (36, 104, 179), False),
        ]),
    )
    for title, unit, specs in groups:
        lines = signal_lines(frame, mask, specs)
        if (title == "制动扭矩" and str(brake_interface).strip().lower() == "fx"
                and str(powertrain_type).strip().upper() in {"BEV", "PHEV", "EREV"}
                and frame.has("actual_brake_torque") and frame.has("actual_drive_torque")):
            hydraulic = frame.col("actual_brake_torque", np.nan)[mask]
            axle = frame.col("actual_drive_torque", np.nan)[mask]
            total = hydraulic + np.maximum(0.0, -axle)
            if np.any(np.isfinite(total)):
                lines.append(PlotLine("总制动扭矩", total, (126, 34, 206)))
        if lines:
            panels.append(PlotPanel(title, unit, lines))

    # Target distance, speed and acceleration are common context for every metric.
    for title, unit, specs in (
        ("距离", "m", [
            ("前车距离", "front_range", 1.0, (15, 118, 110), False),
            ("Cut-in距离", "cutin_range_x", 1.0, (220, 38, 38), False),
        ]),
        ("TTC", "s", [
            ("TTC", "front_ttc", 1.0, (15, 118, 110), False),
            ("Cut-in TTC", "cutin_ttc_calc", 1.0, (220, 38, 38), False),
        ]),
        ("速度", "km/h", [
            ("前车速度", "front_velocity_abs", 3.6, (15, 118, 110), True),
            ("Cut-in速度", "cutin_velocity_abs", 3.6, (220, 38, 38), True),
        ]),
        ("加速度", "m/s2", [
            ("前车加速度", "front_accel", 1.0, (15, 118, 110), False),
            ("Cut-in加速度", "cutin_accel_x", 1.0, (220, 38, 38), False),
        ]),
        ("目标ID", "enum", [
            ("前车ID", "front_target_id", 1.0, (15, 118, 110), True),
            ("Cut-in ID", "cutin_target_id", 1.0, (220, 38, 38), True),
        ]),
        ("有效状态", "enum", [
            ("前车有效", "front_valid", 1.0, (15, 118, 110), True),
            ("Cut-in有效", "cutin_valid", 1.0, (220, 38, 38), True),
        ]),
    ):
        lines = signal_lines(frame, mask, specs)
        visible = []
        for line in lines:
            validity = "cutin_valid" if line.label.startswith("Cut-in") else "front_valid"
            if title != "有效状态" and frame.has(validity):
                line.values = np.where(frame.col(validity)[mask].astype(bool), line.values, np.nan)
            if np.any(np.isfinite(line.values)):
                visible.append(line)
        if visible:
            panels.append(PlotPanel("前车 / Cut-in：" + title, unit, visible))

    common_panels = list(panels)
    extra_titles = {"前车 / Cut-in：TTC", "前车 / Cut-in：目标ID", "前车 / Cut-in：有效状态",
                    "持续 jerk（0.4s稳健二次拟合）"}
    panels = [panel for panel in panels if panel.title not in extra_titles]
    common_count = len(panels)
    panels.extend(panel for panel in common_panels if panel.title in extra_titles)

    road_lines = signal_lines(
        frame,
        mask,
        [
            ("坡度", "slope_deg", 1.0, (217, 119, 6), False),
            ("曲率", "curvature", 1.0, (190, 24, 93), False),
        ],
    )
    if wants_road_panel(metric_name):
        for line in road_lines:
            panels.append(PlotPanel(
                "道路：" + line.label, "deg" if line.label == "坡度" else "1/m", [line],
            ))

    if metric.startswith("curvature_"):
        lcc_lines = signal_lines(frame, mask, [
            ("Debug_uint_Reserved_11", "lateral_lcc_state", 1.0, (14, 116, 144), False),
        ])
        if lcc_lines:
            panels.append(PlotPanel("状态：横向 LCC", "", lcc_lines))

    state_lines = signal_lines(
        frame,
        mask,
        [
            ("ACC active", "acc_active_flag", 1.0, (22, 101, 52), True),
            ("override", "pedal_override_flag", 1.0, (220, 38, 38), True),
            ("brake type", "brake_request_type", 1.0, (37, 99, 235), True),
        ],
    )
    for line in state_lines:
        panels.append(PlotPanel("状态：" + line.label, "enum", [line]))

    if "rollback" in metric:
        for title, unit, specs in (
            ("溜车判定：四轮方向 / 挡位", "enum", [
                ("左前方向", "wheel_dir_lf", 1.0, (36, 104, 179), True),
                ("右前方向", "wheel_dir_rf", 1.0, (111, 66, 193), True),
                ("左后方向", "wheel_dir_lr", 1.0, (5, 150, 105), True),
                ("右后方向", "wheel_dir_rr", 1.0, (245, 158, 11), True),
                ("挡位", "gear", 1.0, (220, 38, 38), True),
            ]),
            ("溜车判定：轮速 / 非驱动轮车速", "raw / kph", [
                ("左前轮速", "wheel_speed_lf", 1.0, (36, 104, 179), False),
                ("右前轮速", "wheel_speed_rf", 1.0, (111, 66, 193), False),
                ("左后轮速", "wheel_speed_lr", 1.0, (5, 150, 105), False),
                ("右后轮速", "wheel_speed_rr", 1.0, (245, 158, 11), False),
                ("非驱动轮车速", "ego_speed_non_driven", 1.0, (220, 38, 38), False),
            ]),
        ):
            lines = signal_lines(frame, mask, specs)
            for line in lines:
                line_unit = unit
                if unit == "raw / kph":
                    line_unit = "km/h" if line.label == "非驱动轮车速" else "raw"
                panels.append(PlotPanel(title + "：" + line.label, line_unit, [line]))

    # Keep the complete preprocessed evidence available even when name-based
    # panel selection misses a scene gate or a metric-specific dependency.
    for field_name, raw_values in frame.fields.items():
        if field_name.startswith("plot_") or field_name in {"time_s", "time_ms", "vertical_acceleration",
                "acceleration", "ego_speed", "ego_speed_non_driven", "set_speed", "curv_speed_limit",
                "flt1_cutin_flag", "accelerator_pedal_pos", "pedal_override",
                "control_drive_request_torque", "actual_drive_torque",
                "control_brake_request_torque", "actual_brake_torque"}:
            continue
        if field_name.lower().startswith(("abs_", "tcs_", "vcs_", "vse_")):
            continue
        try:
            values = np.asarray(raw_values, dtype=float)[mask]
        except (TypeError, ValueError):
            continue
        if not np.any(np.isfinite(values)):
            continue
        panels.append(PlotPanel(
            "判定信号：" + field_name, "raw",
            [PlotLine(field_name, values, (36, 104, 179), step=values.dtype == bool)],
        ))
    return panels[:common_count] + prioritize_panels(metric_name, panels[common_count:])


def wants_road_panel(metric_name: str) -> bool:
    text = metric_name.lower()
    return any(token in text for token in ("slope", "curv", "弯道", "坡道"))


def prioritize_panels(metric_name: str, panels: List[PlotPanel]) -> List[PlotPanel]:
    metric = metric_name.lower()
    if "curv" in metric:
        order = ["车速", "道路", "加速度", "前车", "状态", "扭矩"]
    elif "slope" in metric:
        order = ["加速度", "车速", "道路", "状态", "前车", "扭矩"]
    elif any(token in metric for token in ("brake", "shake", "jerk", "torque", "顿挫", "重制动", "点刹")):
        order = ["加速度", "扭矩", "车速", "前车", "状态", "道路"]
    else:
        order = ["加速度", "车速", "前车", "扭矩", "状态", "道路"]

    def rank(panel: PlotPanel) -> int:
        for index, token in enumerate(order):
            if panel.title.startswith(token) or token in panel.title:
                return index
        return len(order)

    return sorted(panels, key=rank)


def signal_lines(
    frame: SignalFrame,
    mask: np.ndarray,
    specs: Iterable[Tuple[str, str, float, Tuple[int, int, int], bool]],
) -> List[PlotLine]:
    lines: List[PlotLine] = []
    for label, field_name, scale, color, step in specs:
        if not frame.has(field_name):
            continue
        values = frame.col(field_name).astype(float) * float(scale)
        sliced = values[mask]
        finite = sliced[np.isfinite(sliced)]
        if finite.size == 0:
            continue
        lines.append(PlotLine(label, sliced, color, step))
    return lines


def draw_panel(
    draw: ImageDraw.ImageDraw,
    box: Tuple[int, int, int, int],
    panel: PlotPanel,
    t: np.ndarray,
    event_start: float,
    event_end: float,
    fonts: FontSet,
) -> None:
    x0, y0, x1, y1 = box
    draw.rectangle(box, fill=(255, 255, 255), outline=(209, 213, 219))
    draw.text((x0 + 10, y0 + 7), panel.title, fill=(17, 24, 39), font=fonts.header)
    plot_x0, plot_y0, plot_x1, plot_y1 = x0 + 92, y0 + 65, x1 - 18, y1 - 28
    ymin, ymax = panel.fixed_range or y_range(panel.lines)
    if panel.thresholds:
        ymin = min(ymin, *(value for _label, value in panel.thresholds))
        ymax = max(ymax, *(value for _label, value in panel.thresholds))
        padding = max((ymax - ymin) * 0.1, 0.1)
        ymin, ymax = ymin - padding, ymax + padding
    if math.isclose(ymin, ymax):
        ymax = ymin + 1.0

    shade_x0 = x_scale(event_start, t, plot_x0, plot_x1)
    shade_x1 = x_scale(event_end, t, plot_x0, plot_x1)
    draw.rectangle((shade_x0, plot_y0, max(shade_x1, shade_x0 + 1), plot_y1), fill=(254, 226, 226))
    draw.line((shade_x0, plot_y0, shade_x0, plot_y1), fill=(239, 68, 68), width=2)

    for index in range(4):
        y = plot_y1 - (plot_y1 - plot_y0) * index / 3
        value = ymin + (ymax - ymin) * index / 3
        draw.line((plot_x0, y, plot_x1, y), fill=(238, 242, 248))
        draw.text((x0 + 8, y - 7), format_tick(value, (ymax - ymin) / 3),
                  fill=(75, 85, 99), font=fonts.small)
    for index in range(5):
        x = plot_x0 + (plot_x1 - plot_x0) * index / 4
        time_value = float(t[0]) + (float(t[-1]) - float(t[0])) * index / 4
        draw.line((x, plot_y1, x, plot_y1 + 4), fill=(160, 170, 185))
        draw.text((x - 24, plot_y1 + 7), "%.1fs" % time_value, fill=(75, 85, 99), font=fonts.small)
    draw.line((plot_x0, plot_y1, plot_x1, plot_y1), fill=(160, 170, 185))
    draw.line((plot_x0, plot_y0, plot_x0, plot_y1), fill=(160, 170, 185))
    draw.text((x0 + 11, y0 + 34), panel.unit, fill=(75, 85, 99), font=fonts.small)

    for line in panel.lines:
        draw_series(draw, t, line, ymin, ymax, (plot_x0, plot_y0, plot_x1, plot_y1))
    for label, value in panel.thresholds:
        y = plot_y1 - (value - ymin) / (ymax - ymin) * (plot_y1 - plot_y0)
        draw.line((plot_x0, y, plot_x1, y), fill=(220, 38, 38), width=2)
        draw.text((plot_x1 - 150, y - 15), "%s %g" % (label, value),
                  fill=(190, 24, 45), font=fonts.small)
    if panel.highlight is not None:
        for timestamp, sample in zip(t[panel.highlight], panel.lines[0].values[panel.highlight]):
            x = x_scale(float(timestamp), t, plot_x0, plot_x1)
            y = plot_y1 - (float(sample) - ymin) / (ymax - ymin) * (plot_y1 - plot_y0)
            draw.ellipse((x - 3, y - 3, x + 3, y + 3), fill=(220, 38, 38))
    for index, (label, timestamp) in enumerate(panel.markers):
        if not float(t[0]) <= timestamp <= float(t[-1]):
            continue
        x = x_scale(timestamp, t, plot_x0, plot_x1)
        draw.line((x, plot_y0, x, plot_y1), fill=(190, 24, 45), width=1)
        if panel.thresholds or panel.title.startswith("状态") or label in {"响应异常", "ACC退出"}:
            draw.text((min(x + 2, plot_x1 - 170), plot_y0 + 2 + (index % 2) * 14),
                      "%s %.3fs" % (label, timestamp), fill=(190, 24, 45), font=fonts.small)

    legend_x, legend_y = plot_x0, y0 + 33
    for line in panel.lines:
        draw.line((legend_x, legend_y + 8, legend_x + 23, legend_y + 8), fill=line.color, width=4)
        draw.text((legend_x + 29, legend_y), line.label, fill=(40, 48, 62), font=fonts.small)
        legend_x += 31 + int(draw.textlength(line.label, font=fonts.small)) + 22
        if legend_x > x1 - 210:
            legend_x = plot_x0
            legend_y += 16


def draw_series(
    draw: ImageDraw.ImageDraw,
    t: np.ndarray,
    line: PlotLine,
    ymin: float,
    ymax: float,
    plot_box: Tuple[int, int, int, int],
) -> None:
    plot_x0, plot_y0, plot_x1, plot_y1 = plot_box
    points: List[Tuple[float, float]] = []
    for time_value, sample in zip(t, line.values):
        if not (np.isfinite(time_value) and np.isfinite(sample)):
            if len(points) >= 2:
                draw.line(step_points(points) if line.step else points, fill=line.color, width=2)
            points = []
            continue
        x = x_scale(float(time_value), t, plot_x0, plot_x1)
        clipped = min(max(float(sample), ymin), ymax)
        y = plot_y1 - (clipped - ymin) / (ymax - ymin) * (plot_y1 - plot_y0)
        points.append((x, y))
    if len(points) >= 2:
        draw.line(step_points(points) if line.step else points, fill=line.color, width=2)


def step_points(points: List[Tuple[float, float]]) -> List[Tuple[float, float]]:
    stepped: List[Tuple[float, float]] = []
    for index in range(len(points) - 1):
        stepped.append(points[index])
        stepped.append((points[index + 1][0], points[index][1]))
    stepped.append(points[-1])
    return stepped


def x_scale(value: float, t: np.ndarray, x0: int, x1: int) -> float:
    left, right = float(t[0]), float(t[-1])
    if right <= left:
        return float(x0)
    return x0 + (value - left) / (right - left) * (x1 - x0)


def y_range(lines: Sequence[PlotLine]) -> Tuple[float, float]:
    values: List[float] = []
    for line in lines:
        finite = np.asarray(line.values, dtype=float)
        finite = finite[np.isfinite(finite)]
        if finite.size:
            values.extend(finite.tolist())
    if not values:
        return -1.0, 1.0
    low = float(np.min(values))
    high = float(np.max(values))
    if math.isclose(low, high):
        pad = max(abs(low) * 0.1, 1e-6) if low else 1.0
        return low - pad, high + pad
    span = high - low
    return low - span * 0.12, high + span * 0.12


def format_tick(value: float, step: Optional[float] = None) -> str:
    if step is not None and 0 < step < 1:
        decimals = max(0, 1 - math.floor(math.log10(step)))
        return ("%.*f" % (decimals, value)) if decimals <= 6 else "%.3g" % value
    if 0 < abs(value) < 0.01:
        return "%.3g" % value
    if abs(value) >= 100:
        return "%.0f" % value
    if abs(value) >= 10:
        return "%.1f" % value
    return "%.2f" % value


def truncate_text(text: str, max_len: int) -> str:
    return text if len(text) <= max_len else text[: max_len - 3] + "..."


def load_font(size: int, bold: bool = False) -> ImageFont.ImageFont:
    candidates = [
        r"C:\Windows\Fonts\msyhbd.ttc" if bold else r"C:\Windows\Fonts\msyh.ttc",
        r"C:\Windows\Fonts\simhei.ttf",
        r"C:\Windows\Fonts\simsun.ttc",
        str(Path(os.sep).joinpath("usr", "share", "fonts", "opentype", "noto", "NotoSansCJK-Regular.ttc")),
        str(Path(os.sep).joinpath("usr", "share", "fonts", "truetype", "wqy", "wqy-zenhei.ttc")),
        r"C:\Windows\Fonts\arialbd.ttf" if bold else r"C:\Windows\Fonts\arial.ttf",
    ]
    for path_text in candidates:
        path = Path(path_text)
        if path.exists():
            try:
                return ImageFont.truetype(str(path), size)
            except Exception:
                pass
    return ImageFont.load_default()


if __name__ == "__main__":
    raise SystemExit(main())
