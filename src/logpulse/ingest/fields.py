"""Field extraction by regex: ids that link events, latency, status codes and resource metrics.

Works on any format; OpenStack-specific shapes (report §3: Drain3 groups OpenStack poorly) are matched directly.
"""
from __future__ import annotations

import re

UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
REQ_RE = re.compile(rf"\breq-{UUID}\b")
INSTANCE_RE = re.compile(rf"\[instance: ({UUID})\]")
BLK_RE = re.compile(r"\bblk_-?\d+\b")
OS_HTTP_RE = re.compile(r"status: (\d{3}) len: (\d+) time: (\d+(?:\.\d+)?)")
STATUS_RE = re.compile(r"\b(?:status|status_code|http_status|statusCode)[\"']?\s*[=:]\s*[\"']?(\d{3})\b", re.I)
LATENCY_RE = re.compile(
    r"\b(?:latency|duration|elapsed|took|response[_ ]time|request[_ ]time|time_ms|rt)\s*[=:]?\s*"
    r"(\d+(?:\.\d+)?)\s*(ms|msec|milliseconds|s|sec|secs|seconds|us|µs)?\b", re.I)
RESOURCE_RE = re.compile(
    r"phys_ram=(\d+)MB used_ram=(\d+)MB phys_disk=(\d+)GB used_disk=(\d+)GB total_vcpus=(\d+) used_vcpus=(\d+)")
PCT_RE = re.compile(r"\b(cpu|mem|memory|disk|heap)\b[^\d%\n]{0,16}?(\d{1,3}(?:\.\d+)?)\s*%", re.I)
PCT_NAMES = {"cpu": "vcpu_pct", "mem": "ram_pct", "memory": "ram_pct", "heap": "ram_pct", "disk": "disk_pct"}
UNIT_MS = {None: 1.0, "ms": 1.0, "msec": 1.0, "milliseconds": 1.0, "s": 1000.0, "sec": 1000.0, "secs": 1000.0,
           "seconds": 1000.0, "us": 0.001, "µs": 0.001}


def _pct(used: float, total: float) -> float | None:
    return round(100.0 * used / total, 3) if total else None


def extract(line: str) -> dict:
    """Return request_id, instance_id, session_id, latency_ms, status_code and metrics [(name, value)]."""
    out = {"request_id": None, "instance_id": None, "session_id": None,
           "latency_ms": None, "status_code": None, "metrics": []}

    if "req-" in line:
        m = REQ_RE.search(line)
        if m:
            out["request_id"] = m.group(0)
    if "[instance:" in line:
        m = INSTANCE_RE.search(line)
        if m:
            out["instance_id"] = m.group(1)
    if "blk_" in line:
        m = BLK_RE.search(line)
        if m:
            out["session_id"] = m.group(0)
    if out["session_id"] is None and out["instance_id"]:
        out["session_id"] = out["instance_id"]

    m = OS_HTTP_RE.search(line) if "status:" in line else None
    if m:
        out["status_code"] = int(m.group(1))
        out["latency_ms"] = round(float(m.group(3)) * 1000.0, 3)
    else:
        if "tatus" in line:
            sm = STATUS_RE.search(line)
            if sm:
                out["status_code"] = int(sm.group(1))
        lm = LATENCY_RE.search(line)
        if lm:
            unit = (lm.group(2) or "").lower() or None
            out["latency_ms"] = round(float(lm.group(1)) * UNIT_MS.get(unit, 1.0), 3)

    if "Final resource view" in line:
        rm = RESOURCE_RE.search(line)
        if rm:
            phys_ram, used_ram, phys_disk, used_disk, total_vcpus, used_vcpus = map(float, rm.groups())
            for name, value in (("ram_pct", _pct(used_ram, phys_ram)), ("disk_pct", _pct(used_disk, phys_disk)),
                                ("vcpu_pct", _pct(used_vcpus, total_vcpus))):
                if value is not None:
                    out["metrics"].append((name, value))
    elif "%" in line:
        for pm in PCT_RE.finditer(line):
            value = float(pm.group(2))
            if value <= 100.0:
                out["metrics"].append((PCT_NAMES[pm.group(1).lower()], value))
    return out
