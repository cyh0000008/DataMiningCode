"""Read road excitation from /mla/egopose acceleration_local.az."""
import json
import math
from pathlib import Path
import re


def parse_egopose(content, *, recorded_clock=False):
    samples = []
    records = re.split(r'(?m)^\s*(?=\d{19}\s+)', content)
    for record in records:
        if not record.strip():
            continue
        stamp = re.search(r'stamp:\s*\n\s*secs:\s*(\d+)\s*\n\s*nsecs:\s*(\d+)', record)
        prefix = re.match(r'\s*(\d{19})\s+', record)
        if recorded_clock and prefix:
            timestamp = int(prefix[1]) / 1e6
        elif stamp:
            timestamp = int(stamp[1]) * 1000 + int(stamp[2]) / 1e6
        elif prefix:
            timestamp = int(prefix[1]) / 1e6
        else:
            continue
        # ROS text messages use indentation to identify the exact field path.
        stack = []
        az = None
        for line in record.splitlines():
            match = re.match(r'^(\s*)(\w+):\s*(.*?)\s*$', line)
            if not match:
                continue
            indent, key, value = len(match[1]), match[2], match[3]
            while stack and stack[-1][0] >= indent:
                stack.pop()
            path = [item[1] for item in stack] + [key]
            if path[-3:] == ['acceleration', 'acceleration_local', 'az']:
                try:
                    az = float(value)
                except ValueError:
                    pass
            if not value:
                stack.append((indent, key))
        # Some exports store the message body as JSON.
        if az is None:
            start = record.find('{')
            if start >= 0:
                try:
                    body, _ = json.JSONDecoder().raw_decode(record[start:])
                    az = float(body['acceleration']['acceleration_local']['az'])
                except (ValueError, KeyError, TypeError):
                    pass
        if az is not None and math.isfinite(az):
            samples.append((timestamp, az))
    return samples



def load_vertical_samples(folder, *, recorded_clock=False):
    exact = Path(folder) / "_mla_egopose.txt"
    paths = [exact] if exact.is_file() else sorted(Path(folder).glob("*mla_egopose*.txt"))
    return [sample for path in paths for sample in parse_egopose(
        path.read_text(encoding="utf-8-sig", errors="replace"), recorded_clock=recorded_clock
    )]


def filter_topic_acceleration(rows, field, vertical_samples):
    import numpy as np
    from mining_common.adaptive_acceleration import filter_longitudinal

    unique = {row["timestamp_ms"]: row[field] for row in rows
              if row.get(field) is not None}
    if not unique:
        return
    stamps = sorted(unique)
    vertical_t = [t / 1000 for t, _ in vertical_samples]
    vertical_z = [z * 9.81 for _, z in vertical_samples]
    result = filter_longitudinal(np.asarray(stamps) / 1000, [unique[t] for t in stamps], vertical_t, vertical_z)
    filtered = dict(zip(stamps, result))
    for row in rows:
        if row.get(field) is not None:
            row[field + "_raw"] = row[field]
            row[field] = float(filtered[row["timestamp_ms"]])
