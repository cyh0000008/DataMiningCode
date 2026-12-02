"""Split oversized result ZIPs for the IM file API, leaving originals untouched."""
from __future__ import annotations

import hashlib
from pathlib import Path
import shlex


# Use decimal bytes, with headroom below the IM upload limit of 30 MB.
DIRECT_LIMIT = 25_000_000
PART_SIZE = 20_000_000


def prepare_volumes(bundle: Path, key: str) -> list[Path]:
    bundle = bundle.resolve(strict=True)
    before = bundle.stat()
    if before.st_size <= DIRECT_LIMIT:
        return [bundle]
    count = (before.st_size + PART_SIZE - 1) // PART_SIZE
    if count > 999:
        raise ValueError("结果包过大，分卷数量超过 999，请缩小本次报告范围")
    identity = hashlib.sha256(key.encode()).hexdigest()[:24]
    directory = bundle.parent / ".feishu_parts" / identity
    directory.mkdir(parents=True, exist_ok=True)
    paths = []
    with bundle.open("rb") as source:
        for number in range(1, count + 1):
            path = directory / f"{bundle.name}.{number:03d}"
            temporary = path.with_suffix(path.suffix + ".tmp")
            try:
                # Bounded memory, no extraction/recompression of potentially huge XLSX files.
                data = source.read(PART_SIZE)
                if not data:
                    raise ValueError("生成分卷时原始 ZIP 发生变化，请稍后重试")
                temporary.write_bytes(data)
                temporary.replace(path)
            finally:
                temporary.unlink(missing_ok=True)
            paths.append(path)
    after = bundle.stat()
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise ValueError("生成分卷时原始 ZIP 发生变化，请稍后重试")
    return paths


def volume_instructions(paths: list[Path], original: str) -> str:
    # Exact names prevent including unrelated/old volumes when restoring a report.
    command = ("cat -- " + shlex.quote(original + ".") + "{001.." + f"{len(paths):03d}" + "} > "
               + shlex.quote(original))
    quote_ps = lambda value: "'" + value.replace("'", "''") + "'"
    windows = (f"$parts=1..{len(paths)} | ForEach-Object {{ " + quote_ps(original + ".")
               + " + $_.ToString('000') }; "
               "$out=[IO.File]::Open((Join-Path $PWD " + quote_ps(original) + "),[IO.FileMode]::CreateNew); "
               "try { foreach($part in $parts) { $src=[IO.File]::OpenRead((Join-Path $PWD $part)); "
               "try { $src.CopyTo($out) } finally { $src.Dispose() } } } finally { $out.Dispose() }")
    return (f"结果包 {original} 已分成 {len(paths)} 卷全部发送。\n"
            "请下载所有分卷到同一目录，合并还原 ZIP 后再解压。\n"
            "Ubuntu 在该目录执行：\n" + command + "\nWindows PowerShell 在该目录执行：\n" + windows)
