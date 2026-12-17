"""Evaluation against labels: `python -m logpulse eval [--labels FILE] [--db DB]`.

The ONLY module allowed to read labels (CLAUDE.md §8 rule 5). It scores the latest run and writes
artifacts/eval/<run_id>.json. Nothing here feeds back into detection: no threshold is picked from these numbers.

Labels it finds on its own, next to the run's input:
  session labels  a file with "label" in its name holding VM instance UUIDs or HDFS block ids
                  (txt: ids anywhere in the text; csv: rows whose Label column says Anomaly)
  line labels     BGL / Thunderbird style: the first token of every raw line is "-" (normal) or an alert code
"""
from __future__ import annotations

import csv
import json
import re
from pathlib import Path

import numpy as np
import pandas as pd

from . import store
from .settings import artifacts_dir

UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)
BLK_RE = re.compile(r"blk_-?\d+")
ALERT_RE = re.compile(r"^[A-Z][A-Z0-9_]*$")


def _prf(tp: int, fp: int, fn: int) -> dict:
    p = tp / (tp + fp) if tp + fp else 0.0
    r = tp / (tp + fn) if tp + fn else 0.0
    f = 2 * p * r / (p + r) if p + r else 0.0
    return {"tp": tp, "fp": fp, "fn": fn, "precision": round(p, 3), "recall": round(r, 3), "f1": round(f, 3)}


def bootstrap_ci(pred: list[bool], truth: list[bool], n: int = 500, seed: int = 0) -> dict | None:
    """95% intervals for precision / recall / F1 by resampling the scored items (windows or sessions) with
    replacement. Only when there are >= 10 labelled positives; fewer gives intervals too wide to mean anything."""
    p, t = np.asarray(pred, bool), np.asarray(truth, bool)
    if t.sum() < 10 or len(p) == 0:
        return None
    rng = np.random.default_rng(seed)
    tp_i, fp_i, fn_i = p & t, p & ~t, ~p & t
    stats = []
    for _ in range(n):
        idx = rng.integers(0, len(p), len(p))
        tp, fp, fn = tp_i[idx].sum(), fp_i[idx].sum(), fn_i[idx].sum()
        pr = tp / (tp + fp) if tp + fp else 0.0
        rc = tp / (tp + fn) if tp + fn else 0.0
        stats.append((pr, rc, 2 * pr * rc / (pr + rc) if pr + rc else 0.0))
    lo, hi = np.percentile(np.array(stats), [2.5, 97.5], axis=0)
    return {k: [round(float(lo[i]), 3), round(float(hi[i]), 3)] for i, k in enumerate(("precision", "recall", "f1"))}


def time_slices(times: list, pred: list[bool], truth: list[bool], k: int = 8) -> list[dict]:
    """Items, flagged and labelled-anomalous counts in k equal time slices (is the detector busy where the labels are?)."""
    if not times:
        return []
    ts = pd.to_datetime(pd.Series(times))
    t0, t1 = ts.min(), ts.max()
    span = (t1 - t0) / k if t1 > t0 else pd.Timedelta(seconds=1)
    sl = ((ts - t0) / span).astype(int).clip(upper=k - 1)
    df = pd.DataFrame({"slice": sl, "pred": pred, "truth": truth})
    out = []
    for i in range(k):
        part = df[df["slice"] == i]
        out.append({"slice": i + 1, "start": str(t0 + i * span), "items": int(len(part)),
                    "flagged": int(part["pred"].sum()), "labelled": int(part["truth"].sum()),
                    "flagged_rate": round(float(part["pred"].mean()), 4) if len(part) else 0.0})
    return out


def _label_files(input_path: Path, explicit: str | None) -> list[Path]:
    if explicit:
        return [Path(explicit)]
    if input_path.is_dir():
        return sorted(p for p in input_path.rglob("*") if p.is_file() and "label" in p.name.lower())
    return []


def read_session_labels(path: Path) -> set[str]:
    text = path.read_text(encoding="utf-8", errors="replace")
    if path.suffix.lower() == ".csv":
        rows = list(csv.DictReader(text.splitlines()))
        if rows and "Label" in rows[0]:
            idcol = next(c for c in rows[0] if c != "Label")
            return {r[idcol] for r in rows if str(r["Label"]).strip().lower() in ("anomaly", "abnormal", "1", "true")}
    return {u.lower() for u in UUID_RE.findall(text)} | set(BLK_RE.findall(text))


def read_line_labels(raw: Path) -> dict[int, str] | None:
    """{line_no: alert code} for alert lines, {} if every line is normal; None if the file has no label column."""
    labels: dict[int, str] = {}
    n = dash = 0
    with open(raw, encoding="utf-8", errors="replace") as f:
        for i, line in enumerate(f, 1):
            tok = line.split(" ", 1)[0].strip()
            if not tok:
                continue
            n += 1
            if tok == "-":
                dash += 1
            elif ALERT_RE.match(tok):
                labels[i] = tok
            if n == 5000 and dash + len(labels) < 0.9 * n:
                return None
    if n == 0 or dash == 0 or dash + len(labels) < 0.95 * n:
        return None
    return labels


def eval_sessions(q, labels: set[str]) -> dict:
    sessions = q("SELECT session_id, service, start_ts, end_ts FROM sessions")
    ids = set(sessions["session_id"])
    truth = {x for x in labels if x in ids}
    a = q("SELECT * FROM anomalies WHERE NOT coalesce(is_normal_spike, false)")
    by_session = set(a.loc[a["scope"] == "session", "session_id"].dropna())
    out = {"labelled": len(labels), "labelled_in_data": len(truth), "sessions": len(ids),
           "session_level": _prf(len(by_session & truth), len(by_session - truth), len(truth - by_session)),
           "normal_sessions_flagged": f"{len(by_session - truth)} of {len(ids) - len(truth)}",
           "missed": sorted(truth - by_session), "false_positives": sorted(by_session - truth)}
    order = sessions.sort_values("start_ts")
    pv = [x in by_session for x in order["session_id"]]
    tv = [x in truth for x in order["session_id"]]
    out["ci95"] = bootstrap_ci(pv, tv)
    out["time_slices"] = time_slices(list(order["start_ts"]), pv, tv)
    out["detector_benchmark_note"] = ("per-detector scores are stored per window, not per session, so a "
                                      "detector-alone score is not available for session labels")
    if truth and not a.empty:
        # an anomaly is only *known* once its evidence is complete: a window anomaly when its first window closes
        # (consecutive anomalous windows are merged into one anomaly, so window_end can be much later), a session
        # anomaly at the session's last event
        rw = q("SELECT window_s FROM runs ORDER BY started_at DESC LIMIT 1")
        wsec = (pd.Timedelta(seconds=float(rw.iloc[0]["window_s"]))
                if not rw.empty and pd.notna(rw.iloc[0]["window_s"]) else None)
        known = a.apply(lambda r: r["window_start"] + wsec if r["scope"] == "window" and wsec is not None
                        else r["window_end"], axis=1)
        first_label = sessions[sessions["session_id"].isin(truth)]["start_ts"].min()
        first_known = known.min()
        out["lead_time_minutes"] = round((first_label - first_known).total_seconds() / 60, 1)
        out["lead_time_note"] = ("first labelled VM's first event minus the moment the first anomaly was known; "
                                 "positive = warned before it started, negative = detected after it started")
    return out


def eval_lines(q, run: pd.Series) -> list[dict]:
    input_path = Path(run["input_path"])
    wms = int(float(run["window_s"] or 60) * 1000)
    span_h = max((pd.Timestamp(q("SELECT max(ts) AS t FROM events").iloc[0]["t"])
                  - pd.Timestamp(q("SELECT min(ts) AS t FROM events").iloc[0]["t"])).total_seconds() / 3600, 1e-9)
    a = q("SELECT * FROM anomalies WHERE NOT coalesce(is_normal_spike, false) AND scope = 'window'")
    results = []
    for sf in q("SELECT DISTINCT source_file FROM events")["source_file"]:
        raw = input_path if input_path.is_file() else input_path / sf
        labels = read_line_labels(raw) if raw.exists() else None
        if labels is None:
            continue
        ev = q("SELECT line_no, service, ts FROM events WHERE source_file = ?", [sf])
        ev["bucket"] = (ev["ts"] - pd.Timestamp(0)) // pd.Timedelta(milliseconds=1) // wms
        alerts = ev[ev["line_no"].isin(labels)]
        truth = set(zip(alerts["service"], alerts["bucket"]))
        windows = set(zip(ev["service"], ev["bucket"]))  # windows that have lines
        pred, flagged = set(), []
        for r in a.itertuples():
            b0 = (r.window_start - pd.Timestamp(0)) // pd.Timedelta(milliseconds=1) // wms
            b1 = ((r.window_end - pd.Timestamp(0)) // pd.Timedelta(milliseconds=1) - 1) // wms
            cells = {(r.service, b) for b in range(int(b0), int(b1) + 1)} & windows
            pred |= cells
            flagged.append(bool(cells & truth))
        base = q("SELECT service, window_start FROM windows WHERE in_baseline")
        base_cells = set(zip(base["service"], (base["window_start"] - pd.Timestamp(0)) // pd.Timedelta(milliseconds=1)
                             // wms))
        hit_lines = sum(1 for s, b in zip(alerts["service"], alerts["bucket"]) if (s, b) in pred)
        mid = (min(b for _, b in windows) + max(b for _, b in windows)) / 2 if windows else 0

        def half(cells: set, first: bool) -> set:
            return {c for c in cells if (c[1] < mid) == first}

        split = {name: _prf(len(half(pred & truth, first)), len(half(pred - truth, first)),
                            len(half(truth - pred, first)))
                 for name, first in (("first_half", True), ("second_half", False))}
        # each detector on its own vs the fused result, on the same windows (window_scores)
        bench = {"fused (LogPulse)": _prf(len(pred & truth), len(pred - truth), len(truth - pred))}
        ws = q("SELECT * FROM window_scores")
        if not ws.empty:
            ws["bucket"] = (ws["window_start"] - pd.Timestamp(0)) // pd.Timedelta(milliseconds=1) // wms
            for d, name in (("d1", "D1 z-score"), ("d2", "D2 new template"), ("d3", "D3 PCA"), ("d4", "D4 IForest")):
                cells = set(zip(ws.loc[ws[f"{d}_fired"].fillna(False).astype(bool), "service"],
                                ws.loc[ws[f"{d}_fired"].fillna(False).astype(bool), "bucket"])) & windows
                bench[name] = _prf(len(cells & truth), len(cells - truth), len(truth - cells))
        cells_sorted = sorted(windows, key=lambda c: c[1])
        pv = [c in pred for c in cells_sorted]
        tv = [c in truth for c in cells_sorted]
        times = [pd.Timestamp(0) + pd.Timedelta(milliseconds=int(c[1]) * wms) for c in cells_sorted]
        results.append({
            "detector_benchmark": bench, "ci95": bootstrap_ci(pv, tv), "time_slices": time_slices(times, pv, tv),
            "time_split": split,
            "file": sf, "lines": len(ev), "alert_lines": len(labels),
            "alert_lines_mapped": len(alerts), "alert_codes": pd.Series(list(labels.values())).value_counts().to_dict()
            if labels else {},
            "windows_with_lines": len(windows), "alert_windows": len(truth),
            "window_level": _prf(len(pred & truth), len(pred - truth), len(truth - pred)),
            "alert_line_recall": round(hit_lines / len(alerts), 3) if len(alerts) else None,
            "anomalies": len(flagged), "anomalies_with_alerts": int(sum(flagged)),
            "false_alarms_per_hour": round((len(flagged) - sum(flagged)) / span_h, 4),
            "alert_windows_inside_baseline": len(truth & base_cells),
        })
    return results


def run(labels: str | None = None, db: str | None = None) -> dict:
    q = lambda sql, params=None: store.read_df(sql, params, db)  # noqa: E731
    runs = q("SELECT * FROM runs ORDER BY started_at DESC LIMIT 1")
    if runs.empty:
        return {"status": "no_run", "note": "run `python -m logpulse run <logs>` first"}
    run_row = runs.iloc[0]
    input_path = Path(run_row["input_path"])
    out = {"run_id": run_row["run_id"], "input": str(input_path), "session_labels": [], "line_labels": []}
    for lf in _label_files(input_path, labels):
        ids = read_session_labels(lf)
        if ids:
            out["session_labels"].append({"label_file": str(lf), **eval_sessions(q, ids)})
    out["line_labels"] = eval_lines(q, run_row)
    out["status"] = "ok" if out["session_labels"] or out["line_labels"] else "no_labels"
    if out["status"] == "no_labels":
        out["note"] = "no label file next to the input and no BGL-style label column in the raw lines"
    path = artifacts_dir() / "eval" / f"{run_row['run_id']}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out, indent=2, default=str), encoding="utf-8")
    out["written_to"] = str(path)
    return out
