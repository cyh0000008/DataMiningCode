"""Bounded, credential-redacted diagnostics for CLI delivery failures."""
from __future__ import annotations

import json
import re


def safe_error_text(value: str) -> str:
    value = re.sub(r"(?i)\bBearer\s+[^\s\"',;]+", "Bearer [已隐藏]", value)
    value = re.sub(
        r'''(?ix)\b(app[_-]?secret|(?:tenant[_-]?|user[_-]?)?access[_-]?token|
        refresh[_-]?token|authorization|client[_-]?secret)\b["']?\s*[:=]\s*
        ("[^"]*"|'[^']*'|[^\s,;]+)''',
        lambda m: m.group(1) + "=[已隐藏]", value)
    return " ".join(value.split())[:1000]


def delivery_error(stdout: bytes, stderr: bytes, code: int, *, timed_out: bool = False) -> str:
    if timed_out:
        return "发送超过 180 秒，已终止；请检查网络及结果包大小"
    # CLI error envelopes go to stderr; older versions may use stdout.
    for data in (stderr, stdout):
        try:
            envelope = json.loads(data)
        except (ValueError, UnicodeError):
            continue
        error = envelope.get("error") if isinstance(envelope, dict) else None
        if not isinstance(error, dict):
            continue
        fields = [f"{key}={error[key]}" for key in ("type", "subtype", "code", "message", "missing_scopes")
                  if isinstance(error.get(key), (str, int, list))]
        if fields:
            return safe_error_text("；".join(fields))
    detail = safe_error_text(stderr.decode("utf-8", errors="replace"))
    return f"CLI 退出码 {code}" + (f"：{detail}" if detail else "，未返回有效的发送结果")
