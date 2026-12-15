"""Persistent delivery of a KPI comparison and its Bad Case attachment."""
from __future__ import annotations

from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time

from .feishu_errors import delivery_error, safe_error_text
from .paths import user_data_dir


ATTACHMENTS = ("版本KPI报告", "Bad Case列表")


def settings_path():
    return user_data_dir() / "feishu_base.json"


def record_fields(vehicle, version, dates, powertrain, interface, kind, aliases):
    match = re.fullmatch(r"(20\d{6})(?:[-~](20\d{6}))?", dates.strip())
    if not match or not vehicle.strip() or not version.strip():
        raise ValueError("回填需要车型、软件版本和明确的统计日期范围")
    start = datetime.strptime(match[1], "%Y%m%d").date()
    end = datetime.strptime(match[2] or match[1], "%Y%m%d").date()
    if end < start:
        raise ValueError("统计结束日期早于开始日期")
    vehicle = re.sub(r"-(?:ES|EU|TU|UM|VH)\d+[A-Z]+\d+$", "", vehicle.strip(), flags=re.I)
    return {
        "车型": [aliases.get(vehicle, vehicle)],
        "软件版本": re.sub(r"^ver\s*", "", version.strip(), flags=re.I),
        "动力形式": [powertrain], "制动接口": [interface],
        "智驾等级": [{"j6b": "L2", "mmt": "L2++"}[kind]],
        "统计开始日期": f"{start}T00:00:00+08:00",
        "统计结束日期": f"{end}T00:00:00+08:00",
        "是否进行KPI报告AI分析": ["是"],
    }


def _save(path, item):
    with tempfile.NamedTemporaryFile(dir=path.parent, encoding="utf-8", mode="w", delete=False) as stream:
        temporary = Path(stream.name)
        json.dump(item, stream, ensure_ascii=False, indent=2)
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def enqueue_comparison(source, comparison):
    config_path = settings_path()
    if os.environ.get("UNIFIED_MINING_DISABLE_PUSH") == "1" or not config_path.is_file():
        return None
    config = json.loads(config_path.read_text(encoding="utf-8"))
    if not config.get("enabled"):
        return None
    if comparison.report_path is None or source.bad_case_report_path is None:
        raise ValueError("需要同时生成对比报告和 Bad Case Excel")
    reports = []
    for path in (comparison.report_path, source.bad_case_report_path):
        path = path.resolve(strict=True)
        if not path.is_file() or path.suffix.lower() != ".xlsx":
            raise ValueError("回填附件应为 XLSX 文件")
        reports.append(str(path))
    archive = source.report_archive or {}
    spec = source.pending_compare["spec"]
    fields = record_fields(archive.get("vehicle", ""), archive.get("version", ""), archive.get("date", ""),
                           spec.powertrain_type, spec.brake_interface, source.kind, config.get("vehicle_aliases", {}))
    directory = config_path.parent / "feishu_base_queue"
    directory.mkdir(exist_ok=True)
    target = {key: config[key] for key in ("base_token", "table_id")}
    # Preserve the queue key for the previous configuration when switching identity.
    legacy_target = {**target, "profile": config.get("profile", "")}
    signature = json.dumps([legacy_target, fields, [(p, Path(p).stat().st_mtime_ns) for p in reports]], sort_keys=True)
    path = directory / (hashlib.sha256(signature.encode()).hexdigest() + ".json")
    if not path.exists():
        _save(path, {"target": target, "fields": fields, "files": reports, "job_id": source.id})
    return path


def _call(target, action, args, cwd):
    from .feishu_bot import PROFILE, cli_command, config_path, load_bot_config

    bot = load_bot_config(config_path())
    profile = bot.get("profile") or PROFILE
    cmd = cli_command() + ["--profile", profile, "base", action, "--base-token", target["base_token"],
                           "--table-id", target["table_id"], "--as", "bot", *args]
    result = subprocess.run(cmd, cwd=cwd, capture_output=True, check=False, timeout=900,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.returncode:
        raise RuntimeError(delivery_error(result.stdout, result.stderr, result.returncode))
    answer = json.loads(result.stdout)
    if answer.get("ok") is not True:
        raise RuntimeError(delivery_error(result.stdout, result.stderr, result.returncode))
    return answer["data"]


def deliver(path, item):
    target = item["target"]
    reports = [Path(value) for value in item["files"]]
    if any(not report.is_file() for report in reports):
        raise ValueError("本地报告文件不存在")
    record_id = item.get("record_id")
    if not record_id:
        schema = _call(target, "+field-list", [], path.parent)
        by_name = {field["name"]: field for field in schema["fields"]}
        for name, value in item["fields"].items():
            field = by_name[name]
            if isinstance(value, list):
                options = {option["name"] for option in field.get("options", [])}
                if field["type"] != "select" or not set(value) <= options:
                    raise ValueError(f"{name} 的值 {value} 不在目标表选项中")
        if any(by_name[name]["type"] != "attachment" for name in ATTACHMENTS):
            raise ValueError("目标报告列必须为附件类型")
        # After an ambiguous create response, stop rather than risk creating a second row.
        with tempfile.TemporaryDirectory() as cwd:
            draft = Path(cwd) / "record.json"
            draft.write_text(json.dumps({"create_records": [item["fields"]]}, ensure_ascii=False), encoding="utf-8")
            args = ["--json", "@record.json"]
            _call(target, "+record-batch-create", [*args, "--dry-run"], cwd)
            item["creating"] = True
            _save(path, item)
            answer = _call(target, "+record-batch-create", args, cwd)
            record_id, = answer["record_id_list"]
            item.update(record_id=record_id, creating=False)
            _save(path, item)
    data = _call(target, "+record-get", ["--record-id", record_id, "--format", "json",
                 *[arg for field in ATTACHMENTS for arg in ("--field-id", field)]], path.parent)
    if record_id not in data["record_id_list"]:
        raise RuntimeError("飞书未返回该记录，稍后重试附件")
    cells = dict(zip(data["fields"], data["data"][data["record_id_list"].index(record_id)]))
    for field, report in zip(ATTACHMENTS, reports):
        if field in item.get("uploaded", []):
            continue
        existing = cells[field] or []
        if any(file.get("name") == report.name and file.get("size") == report.stat().st_size for file in existing):
            continue
        if existing:
            raise RuntimeError(f"{field} 已有不同附件，请核对记录")
        _call(target, "+record-upload-attachment", ["--record-id", record_id, "--field-id", field,
              "--file", "./" + report.name], report.parent)
        item.setdefault("uploaded", []).append(field)
        _save(path, item)
    item.update(sent=True, error="")
    _save(path, item)


def drain_queue(notify):
    from PySide6.QtCore import QLockFile

    config_path = settings_path()
    if not config_path.is_file() or os.environ.get("UNIFIED_MINING_DISABLE_PUSH") == "1":
        return
    config = json.loads(config_path.read_text(encoding="utf-8"))
    if not config.get("enabled"):
        return
    lock = QLockFile(str(config_path.with_suffix(".lock")))
    if not lock.tryLock(0):
        return
    try:
        for path in sorted((config_path.parent / "feishu_base_queue").glob("*.json")):
            item = json.loads(path.read_text(encoding="utf-8"))
            if item.get("sent") or item.get("creating") or item.get("retry_at", 0) > time.time():
                continue
            if any(item["target"].get(k, "") != config.get(k, "") for k in ("base_token", "table_id")):
                continue
            try:
                deliver(path, item)
                notify(item["job_id"], "已新增多维表格记录并回填两份报告。")
            except Exception as exc:
                item.update(error=safe_error_text(str(exc)), retry_at=time.time() + 300)
                _save(path, item)
                status = "请先核对飞书是否已创建记录" if item.get("creating") else "稍后自动重试"
                notify(item["job_id"], f"回填失败，{status}。{item['error']}")
    finally:
        lock.unlock()
