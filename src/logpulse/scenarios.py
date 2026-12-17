"""Failure-scenario injection S1-S5 (CLAUDE.md §1 scenario table; research report T2/T3).

Evaluation only, like evaluate.py: this module knows where it injected each failure; the detectors never see it.
Base: the committed OpenStack 2k sample (15 min, no errors) repeated 24 times = 6 hours of normal traffic, every
copy shifted in time and given fresh request/instance ids. Each scenario is injected into its own copy, in the last
quarter of the timeline (so it is never inside the quietest-slice baseline), and run through all four agents.

  S1 errors ramp up in nova-compute, then a failure burst        -> detected; first warning before the burst
  S2 used_ram climbs to 97 % in resource lines, then API slowness -> detected; warning before the slowdown
  S3 nova-compute errors, then nova-api 500s for the same requests -> one incident, root cause nova-compute
  S4 nova-api latency rises, then 503s, then silence (outage)      -> detected; warning before the outage
  S5 a 5x burst of ordinary INFO requests for one minute          -> must NOT alert
"""
from __future__ import annotations

import json
import random
import re
import tempfile
import uuid
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd

from .settings import ROOT

SAMPLE = ROOT / "data" / "sample" / "OpenStack_2k.log"
LINE_RE = re.compile(r"^(\S+) (\d{4}-\d{2}-\d{2}) (\d{2}:\d{2}:\d{2}\.\d+) (.*)$")
UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
TIME_RE = re.compile(r"time: ([0-9.]+)")
RAM_RE = re.compile(r"used_ram=(\d+)MB")
NS = uuid.UUID("5b7c2a39-7f4e-4c55-9a59-6c1a0f3b2d10")
COMPUTE = "nova-compute.log.1.2017-05-16_13:55:31"
API = "nova-api.log.1.2017-05-16_13:53:08"
TENANT = "113d3a99c3da401fbd62cc2caa5b96d2 54fadb412c4e40cdbaed9335e4c35a9e"


def _fmt(t: datetime) -> str:
    return f"{t:%Y-%m-%d %H:%M:%S}.{t.microsecond // 1000:03d}"


def _parse(line: str):
    m = LINE_RE.match(line)
    if not m:
        return None
    return m.group(1), datetime.strptime(f"{m.group(2)} {m.group(3)}", "%Y-%m-%d %H:%M:%S.%f"), m.group(4)


def base(reps: int = 24) -> tuple[list[list], datetime]:
    """[[record, ts, rest]] for `reps` back-to-back copies of the sample (15 min each), with fresh ids per copy."""
    rows = [p for p in (_parse(l) for l in SAMPLE.read_text(encoding="utf-8").splitlines()) if p]
    t0 = min(r[1] for r in rows)
    span = timedelta(minutes=15)
    out = []
    for k in range(reps):
        def fresh(m: re.Match, k=k) -> str:
            return str(uuid.uuid5(NS, f"{k}:{m.group(0)}"))
        for rec, ts, rest in rows:
            out.append([rec, ts + k * span, UUID_RE.sub(fresh, rest) if k else rest])
    return out, t0


def _rid(tag: str, n: int) -> str:
    return str(uuid.uuid5(NS, f"{tag}:{n}"))


def _compute_error(t: datetime, rid: str, msg: str) -> list:
    return [COMPUTE, t, f"2931 ERROR nova.compute.manager [req-{rid} {TENANT} - - -] [instance: {_rid('vm', uuid.UUID(rid).int % 50)}] "
                        f"{msg}"]


def _api_line(t: datetime, rid: str, status: int, secs: float, method: str = "POST") -> list:
    return [API, t, f"25746 INFO nova.osapi_compute.wsgi.server [req-{rid} {TENANT} - - -] 10.11.10.1 "
                    f"\"{method} /v2/54fadb412c4e40cdbaed9335e4c35a9e/servers HTTP/1.1\" status: {status} len: 220 "
                    f"time: {secs:.7f}"]


def inject(name: str, rows: list[list], t0: datetime) -> tuple[list[list], dict]:
    """Return (rows with the scenario injected, truth). Times are minutes after the base start."""
    at = lambda minutes: t0 + timedelta(minutes=minutes)  # noqa: E731
    rng = random.Random(42)
    rows = [list(r) for r in rows]
    if name == "S1":  # errors ramp up for 6 minutes, then a 2-minute failure burst
        start, fail, end = at(270), at(276), at(278)
        per_min = [1, 2, 3, 5, 8, 12]
        for i, n in enumerate(per_min):
            for j in range(n):
                rows.append(_compute_error(at(270 + i) + timedelta(seconds=rng.uniform(0, 59)), _rid("s1r", i * 100 + j),
                                           "Failed to allocate network(s): timed out waiting for the network service"))
        for j in range(60):
            rows.append(_compute_error(fail + timedelta(seconds=rng.uniform(0, 119)), _rid("s1f", j),
                                       "Instance failed to spawn: libvirtError: internal error: process exited while "
                                       "connecting to monitor"))
        return rows, {"service": "nova-compute", "start": start, "onset": fail, "end": end}
    if name == "S2":  # used_ram climbs from 4 % to 97 % over 40 minutes, then 10 minutes of slow API calls
        start, fail, end = at(240), at(280), at(290)
        for r in rows:
            if start <= r[1] < fail and "Final resource view" in r[2]:
                frac = (r[1] - start) / (fail - start)
                r[2] = RAM_RE.sub(f"used_ram={int(2560 + frac * (62300 - 2560))}MB", r[2])
            elif fail <= r[1] < end and r[0].startswith("nova-api") and "time: " in r[2]:
                r[2] = TIME_RE.sub(lambda m: f"time: {float(m.group(1)) * 6:.7f}", r[2])
            elif fail <= r[1] < end and "Final resource view" in r[2]:
                r[2] = RAM_RE.sub("used_ram=62300MB", r[2])
        return rows, {"service": "nova-compute", "start": start, "onset": fail, "end": end}
    if name == "S3":  # compute errors first; 2 minutes later the API fails the same requests
        start, end = at(270), at(277)
        for j in range(50):
            t = start + timedelta(seconds=j * 6)
            rid = _rid("s3", j)
            rows.append(_compute_error(t, rid, "Error from libvirt while starting the instance: unable to connect to "
                                               "the hypervisor"))
            if j >= 20:  # from minute 2 on, the API answers these requests with 500s
                rows.append(_api_line(t + timedelta(seconds=2), rid, 500, 0.9 + rng.uniform(0, 0.2)))
                rows.append([API, t + timedelta(seconds=2.1), f"25746 ERROR nova.api.openstack.extensions [req-{rid} "
                                                              f"{TENANT} - - -] Unexpected exception in API method"])
        return rows, {"service": "nova-compute", "also": "nova-api", "start": start, "onset": start, "end": end}
    if name == "S4":  # API latency rises for 6 minutes, 2 minutes of 503s, then 10 minutes of silence
        start, fail, end = at(270), at(276), at(288)
        keep = []
        for r in rows:
            if r[0].startswith("nova-api") and start <= r[1] < at(278):
                if r[1] < fail and "time: " in r[2]:
                    factor = 2 + 18 * (r[1] - start) / (fail - start)
                    r[2] = TIME_RE.sub(lambda m, f=factor: f"time: {float(m.group(1)) * f:.7f}", r[2])
                elif r[1] >= fail and "status: " in r[2]:
                    r[2] = re.sub(r"status: \d+", "status: 503", r[2])
            if r[0].startswith("nova-api") and at(278) <= r[1] < end:
                continue  # outage: the API logs nothing
            keep.append(r)
        return keep, {"service": "nova-api", "start": start, "onset": fail, "end": end}
    if name == "S5":  # one minute of 5x ordinary GET traffic: known message types, status 200, normal latency
        start, end = at(270), at(271)
        minute = [r for r in rows if r[0].startswith("nova-api") and start <= r[1] < end and "GET" in r[2]]
        for c in range(4):
            for r in minute:
                rows.append([r[0], r[1] + timedelta(milliseconds=rng.randint(1, 900)),
                             UUID_RE.sub(lambda m, c=c: str(uuid.uuid5(NS, f"s5{c}:{m.group(0)}")), r[2])])
        return rows, {"service": "nova-api", "start": start, "onset": start, "end": end, "must_not_alert": True}
    raise ValueError(name)


def write(rows: list[list], path: Path) -> Path:
    rows = sorted(rows, key=lambda r: r[1])
    path.write_text("\n".join(f"{rec} {_fmt(ts)} {rest}" for rec, ts, rest in rows) + "\n", encoding="utf-8")
    return path


def score(db: Path, truth: dict) -> dict:
    from . import store

    a = store.read_df("SELECT anomaly_id, service, window_start, window_end, scope, is_normal_spike, detectors "
                      "FROM anomalies", path=db)
    run = store.read_df("SELECT window_s FROM runs", path=db)
    window_s = float(run.iloc[0]["window_s"]) if not run.empty else 60.0
    pad = timedelta(seconds=window_s)
    services = {truth["service"], truth.get("also")} - {None}
    hit = a[(a["window_start"] < truth["end"] + pad) & (a["window_end"] > truth["start"] - pad)
            & a["service"].isin(services)] if not a.empty else a
    real = hit[~hit["is_normal_spike"].fillna(False).astype(bool)] if not hit.empty else hit
    out = {"window_s": window_s, "anomalies_in_window": int(len(real)),
           "normal_spikes_in_window": int(len(hit) - len(real)), "anomalies_total": int(len(a)),
           "ids": real["anomaly_id"].tolist() if not real.empty else []}
    if truth.get("must_not_alert"):
        out["passed"] = len(real) == 0
        return out
    out["detected"] = len(real) > 0
    if len(real):
        # known when the first anomalous window closes (consecutive windows are merged into one anomaly)
        known = real.apply(lambda r: r["window_start"] + pad if r["scope"] == "window" else r["window_end"], axis=1)
        first_known = pd.Timestamp(known.min())
        lead = (pd.Timestamp(truth["onset"]) - first_known).total_seconds()
        out["lead_minutes"] = round(lead / 60, 1)
        out["lead_windows"] = round(lead / window_s, 1)
    if truth.get("also"):  # S3: the incident must name the right root cause
        inc = store.read_df("SELECT incident_id, services, root_cause_candidate FROM incidents", path=db)
        linked = [r for r in inc.itertuples() if set(services) <= set(json.loads(r.services))]
        out["incident"] = linked[0].incident_id if linked else None
        out["root_cause"] = linked[0].root_cause_candidate if linked else None
        out["passed"] = bool(linked) and linked[0].root_cause_candidate == truth["service"]
    else:
        out["passed"] = out["detected"]
    return out


def run(names: list[str] | None = None, keep_dir: Path | None = None) -> dict:
    """Inject, run all agents, score. Each scenario in its own temp database and artifacts folder."""
    from .checks import _run_isolated

    rows, t0 = base()
    results = {}
    with tempfile.TemporaryDirectory(prefix="logpulse-scen-") as tmp:
        d = Path(keep_dir) if keep_dir else Path(tmp)
        d.mkdir(parents=True, exist_ok=True)
        for name in names or ["S1", "S2", "S3", "S4", "S5"]:
            scen_rows, truth = inject(name, rows, t0)
            path = write(scen_rows, d / f"{name}_openstack.log")
            res = _run_isolated(path, inspect=lambda db, truth=truth: score(db, truth))
            res["truth"] = {k: (str(v) if isinstance(v, datetime) else v) for k, v in truth.items()}
            results[name] = res
    found = [n for n in ("S1", "S2", "S3", "S4") if n in results and results[n].get("detected")]
    leads = {n: results[n].get("lead_windows") for n in ("S1", "S2", "S4") if n in results}
    return {"scenarios": results,
            "summary": {"detected": found, "s3_root_cause_ok": bool(results.get("S3", {}).get("passed")),
                        "s5_silent": bool(results.get("S5", {}).get("passed")), "lead_windows": leads}}
