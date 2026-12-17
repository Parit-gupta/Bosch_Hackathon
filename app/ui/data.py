"""Data access for the dashboard: cached reads keyed on the run id, plus the global filters.

Everything comes from the published database (store.read_df: short-lived read-only connections), findings.json,
run traces and the stress/eval artifacts. Nothing here computes detection results: it only reads and reshapes them.
"""
from __future__ import annotations

import json
import os
from collections import defaultdict
from datetime import timedelta
from pathlib import Path

import pandas as pd
import streamlit as st

from logpulse import store, trace
from logpulse.agents import tools
from logpulse.settings import ROOT, artifacts_dir

from . import theme

PRESETS = ["All", "Last 1 h", "Last 15 min", "Custom"]


def q(sql: str, params: list | None = None) -> pd.DataFrame:
    return store.try_read_df(sql, params)


def rq(sql: str, params: list | None = None) -> pd.DataFrame:
    return store.read_df(sql, params)


def run_id() -> str | None:
    r = q("SELECT run_id FROM runs ORDER BY started_at DESC LIMIT 1")
    return None if r.empty else str(r.iloc[0]["run_id"])


# ---------------------------------------------------------------- cached loaders (key = run id)
@st.cache_data(show_spinner=False, max_entries=8)
def run_row(rid: str) -> dict:
    r = tools.latest_run(rq) or {}
    if isinstance(r.get("formats"), str):
        r["formats"] = json.loads(r["formats"] or "{}")
    return r


@st.cache_data(show_spinner=False, max_entries=8)
def findings(rid: str) -> dict:
    p = artifacts_dir() / "findings.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


@st.cache_data(show_spinner=False, max_entries=8)
def windows(rid: str) -> pd.DataFrame:
    return q("SELECT * EXCLUDE (template_counts) FROM windows ORDER BY window_start")


@st.cache_data(show_spinner=False, max_entries=8)
def window_scores(rid: str) -> pd.DataFrame:
    """Every detector's score per service x window (empty for runs made before the table existed)."""
    return q("SELECT * FROM window_scores ORDER BY service, window_start")


@st.cache_data(show_spinner=False, max_entries=8)
def anomalies(rid: str) -> list[dict]:
    return tools.top_anomalies(rq, None, 100_000, include_normal=True)


@st.cache_data(show_spinner=False, max_entries=8)
def incidents(rid: str) -> list[dict]:
    return tools.incidents(rq, 1000)


@st.cache_data(show_spinner=False, max_entries=8)
def predictions(rid: str) -> list[dict]:
    return tools.predictions(rq, 1000)


@st.cache_data(show_spinner=False, max_entries=8)
def templates(rid: str) -> pd.DataFrame:
    return q("SELECT * FROM templates ORDER BY n DESC, template_id")


@st.cache_data(show_spinner=False, max_entries=8)
def services(rid: str) -> list[str]:
    """Services in dataset-profile order (most lines first): this order gives each service its colour slot."""
    prof = (findings(rid).get("profile") or {}).get("services") or {}
    order = list(prof) if isinstance(prof, dict) else []
    rest = q("SELECT service, count(*) AS n FROM events WHERE service IS NOT NULL GROUP BY 1 ORDER BY n DESC, 1")
    return order + [s for s in (rest["service"].tolist() if not rest.empty else []) if s not in order]


@st.cache_data(show_spinner=False, max_entries=8)
def time_bounds(rid: str) -> tuple[pd.Timestamp | None, pd.Timestamp | None]:
    r = q("SELECT min(ts) AS t0, max(ts) AS t1 FROM events")
    if r.empty or pd.isna(r.iloc[0]["t0"]):
        return None, None
    return pd.Timestamp(r.iloc[0]["t0"]), pd.Timestamp(r.iloc[0]["t1"])


@st.cache_data(show_spinner=False, max_entries=8)
def level_volume(rid: str, window_s: float) -> pd.DataFrame:
    """Lines per time window and level (Explore: volume by level)."""
    sec = max(1, int(window_s or 600))
    return q(f"SELECT time_bucket(INTERVAL '{sec} seconds', ts) AS t, coalesce(level, 'NONE') AS level, "
             f"count(*) AS n FROM events WHERE ts IS NOT NULL GROUP BY 1, 2 ORDER BY 1")


@st.cache_data(show_spinner=False, max_entries=8)
def template_series(rid: str) -> tuple[list, dict]:
    """(sorted window starts, {template_id: counts per window}) from windows.template_counts (all services)."""
    w = q("SELECT window_start, template_counts FROM windows ORDER BY window_start")
    if w.empty:
        return [], {}
    starts = sorted(set(w["window_start"]))
    pos = {t: i for i, t in enumerate(starts)}
    series: dict[str, list] = defaultdict(lambda: [0] * len(starts))
    for t, tc in zip(w["window_start"], w["template_counts"]):
        for tid, n in (json.loads(tc) if isinstance(tc, str) and tc else {}).items():
            series[tid][pos[t]] += int(n)
    return starts, dict(series)


@st.cache_data(show_spinner=False, max_entries=8)
def files_profile(rid: str) -> list[dict]:
    return (findings(rid).get("profile") or {}).get("files") or []


@st.cache_data(show_spinner=False, max_entries=8)
def hosts(rid: str) -> list[str]:
    h = q("SELECT DISTINCT host FROM events WHERE host IS NOT NULL ORDER BY 1 LIMIT 200")
    return h["host"].tolist() if not h.empty else []


@st.cache_data(show_spinner=False, max_entries=32)
def trace_events(rid: str) -> list[dict]:
    return trace.read_trace(rid)


def lines(refs: list[dict], limit: int = 10) -> list[dict]:
    return tools.get_log_lines(rq, refs, limit=limit)


def lines_with_level(refs: list[dict], limit: int = 10) -> list[dict]:
    refs = [r for r in refs if r.get("file") is not None and r.get("line") is not None][:limit]
    if not refs:
        return []
    cond = " OR ".join("(source_file = ? AND line_no = ?)" for _ in refs)
    params = [v for r in refs for v in (r["file"], int(r["line"]))]
    df = q(f"SELECT source_file, line_no, level, level_inferred, message FROM events WHERE {cond} "
           f"ORDER BY source_file, line_no", params)
    return [{"file": r.source_file, "line": int(r.line_no), "level": r.level, "guessed": bool(r.level_inferred),
             "text": r.message} for r in df.itertuples()]


def context_lines(file: str, line: int, around: int = 5) -> list[dict]:
    df = q("SELECT source_file, line_no, level, level_inferred, message FROM events WHERE source_file = ? AND "
           "line_no BETWEEN ? AND ? ORDER BY line_no", [file, int(line) - around, int(line) + around])
    return [{"file": r.source_file, "line": int(r.line_no), "level": r.level, "guessed": bool(r.level_inferred),
             "text": r.message} for r in df.itertuples()]


def template_lines(template_id: str, limit: int = 5) -> list[dict]:
    df = q("SELECT source_file, line_no, level, level_inferred, message FROM events WHERE template_id = ? "
           "ORDER BY ts, line_no LIMIT ?", [template_id, int(limit)])
    return [{"file": r.source_file, "line": int(r.line_no), "level": r.level, "guessed": bool(r.level_inferred),
             "text": r.message} for r in df.itertuples()]


def field_shares(service: str | None, t0, t1, b0, b1, field: str, top: int = 8) -> pd.DataFrame:
    """BubbleUp-style: share of each value of `field` inside [t0, t1] vs the baseline period, same service."""
    svc = "AND service = ?" if service else ""
    params = ([service] if service else [])
    sel = q(f"SELECT {field} AS v, count(*) AS n FROM events WHERE ts >= ? AND ts <= ? {svc} GROUP BY 1",
            [t0, t1] + params)
    base = q(f"SELECT {field} AS v, count(*) AS n FROM events WHERE ts >= ? AND ts <= ? {svc} GROUP BY 1",
             [b0, b1] + params)
    if sel.empty:
        return pd.DataFrame()
    df = sel.merge(base, on="v", how="outer", suffixes=("_sel", "_base")).fillna(0)
    df["selection %"] = 100 * df["n_sel"] / max(1, df["n_sel"].sum())
    df["baseline %"] = 100 * df["n_base"] / max(1, df["n_base"].sum())
    df["diff"] = (df["selection %"] - df["baseline %"]).abs()
    df["v"] = df["v"].astype(str)
    return df.sort_values("diff", ascending=False).head(top)


# ---------------------------------------------------------------- colours
def color_of(service: str | None, rid: str | None = None) -> str:
    """Colour follows the service: its slot in dataset-profile order; past 8 services, the neutral 'Other'."""
    order = services(rid or run_id() or "") if (rid or run_id()) else []
    t = theme.tokens()
    if service in order and order.index(service) < 8:
        return t["series"][order.index(service)]
    return theme.OTHER


# ---------------------------------------------------------------- global filters
def selected_range(rid: str) -> tuple[pd.Timestamp | None, pd.Timestamp | None]:
    lo, hi = time_bounds(rid)
    if lo is None:
        return None, None
    preset = st.session_state.get("range_preset") or "All"
    if preset == "Last 1 h":
        return max(lo, hi - timedelta(hours=1)), hi
    if preset == "Last 15 min":
        return max(lo, hi - timedelta(minutes=15)), hi
    if preset == "Custom" and st.session_state.get("custom_range"):
        a, b = st.session_state["custom_range"]
        return max(lo, pd.Timestamp(a)), min(hi, pd.Timestamp(b))
    return lo, hi


def svc_filter() -> list[str]:
    return list(st.session_state.get("svc_filter") or [])


def keep_anomaly(a: dict, rid: str) -> bool:
    t0, t1 = selected_range(rid)
    if t0 is not None and (pd.Timestamp(a["window_end"]) < t0 or pd.Timestamp(a["window_start"]) > t1):
        return False
    f = svc_filter()
    return not f or a["service"] in f


def keep_incident(i: dict, rid: str) -> bool:
    t0, t1 = selected_range(rid)
    if t0 is not None and (pd.Timestamp(i["end_ts"]) < t0 or pd.Timestamp(i["start_ts"]) > t1):
        return False
    f = svc_filter()
    return not f or bool(set(i.get("services") or []) & set(f))


def keep_prediction(p: dict, rid: str) -> bool:
    t0, t1 = selected_range(rid)
    as_of = (p.get("drivers") or {}).get("as_of")
    if t0 is not None and as_of and not (t0 - timedelta(hours=1) <= pd.Timestamp(as_of) <= t1 + timedelta(hours=1)):
        return False
    f = svc_filter()
    return not f or p["service"] in f


def scoped_windows(rid: str) -> pd.DataFrame:
    w = windows(rid)
    if w.empty:
        return w
    t0, t1 = selected_range(rid)
    if t0 is not None:
        w = w[(w["window_end"] >= t0) & (w["window_start"] <= t1)]
    f = svc_filter()
    return w[w["service"].isin(f)] if f else w


# ---------------------------------------------------------------- other artifacts
def latest_json(folder: Path) -> list[Path]:
    return sorted(folder.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True) if folder.exists() else []


def stress_results() -> dict:
    p = artifacts_dir() / "stress" / "latest.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def approvals_path() -> Path:
    return artifacts_dir() / "approvals.jsonl"


def approvals(rid: str) -> dict:
    """{(prediction_id, action): latest decision record} for this run."""
    p = approvals_path()
    out = {}
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if r.get("run_id") == rid:
                out[(r["prediction_id"], r["action"])] = r
    return out


def datasets() -> list[tuple[str, str]]:
    """(label, path) of inputs the Run pipeline button can analyse."""
    out = []
    raw = ROOT / "data" / "raw"
    hosted = bool(os.environ.get("LOGPULSE_HOSTED"))  # small public instance: only the 2k sets fit next to the dashboard
    for name, label in (("OpenStack", "OpenStack full (known failure)"), ("HDFS_100k", "HDFS 100k (block labels)")):
        if (raw / name).exists() and not hosted:
            out.append((label, str(raw / name)))
    for f in sorted((ROOT / "data" / "sample").glob("*.log")):
        out.append((f"{f.stem.replace('_2k', '')} 2k sample", str(f)))
    for f in sorted((ROOT / "data" / "unseen").glob("*.log")):
        out.append((f"{f.stem.replace('_2k', '')} 2k (unseen)", str(f)))
    return out
