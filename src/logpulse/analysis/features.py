"""Windows, sessions and baseline (CLAUDE.md §4).

- Window size: about 150-400 windows over the timeline, snapped to a round size, clamped to 10 s - 1 h.
- Per service x window: volume, error/warn rate, latency p50/p95, 5xx rate, resource %, keyword counts,
  template counts, new/rare templates vs baseline.
- Baseline: the quietest contiguous slice (lowest error+warn rate) holding enough lines; labels never used.
"""
from __future__ import annotations

import json
import math

import numpy as np
import pandas as pd

from .. import store

NICE_SIZES = [10, 15, 20, 30, 60, 120, 180, 300, 600, 900, 1200, 1800, 3600]
KEYWORDS = {
    "kw_restart": r"(?i)\b(restart(ed|ing)?|reboot(ed|ing)?|starting up|shutting down|shutdown)\b",
    "kw_timeout": r"(?i)(timed? ?out|timeout)",
    "kw_conn_refused": r"(?i)(connection refused|connection reset|unreachable|could not connect|cannot connect)",
    "kw_oom": r"(?i)(out of memory|\boom\b|outofmemory|cannot allocate memory)",
    "kw_disk": r"(?i)(no space left|disk full|disk quota|i/o error|read-only file system)",
}
RESOURCES = ["ram_pct", "disk_pct", "vcpu_pct"]


def choose_window(span_s: float, cfg: dict, override: float | None = None) -> float:
    if override:
        return float(override)
    w = cfg["windows"]
    target = (w["target_min"] + w["target_max"]) / 2
    raw = min(max(span_s / target if span_s > 0 else w["min_seconds"], w["min_seconds"]), w["max_seconds"])
    return float(next((n for n in NICE_SIZES if n >= raw), w["max_seconds"]))


def _quietest_slice(grid: pd.DataFrame, fraction: float, mode: str) -> tuple[int, int]:
    """grid: one row per global bucket with n_logs, n_bad. Returns [start, end) bucket indexes."""
    n = len(grid)
    length = max(1, int(math.ceil(fraction * n)))
    if mode != "quietest" or n <= length:
        return 0, min(length, n)
    logs = np.concatenate([[0], np.cumsum(grid["n_logs"].to_numpy(dtype=float))])
    bad = np.concatenate([[0], np.cumsum(grid["n_bad"].to_numpy(dtype=float))])
    starts = np.arange(0, n - length + 1)
    slice_logs = logs[starts + length] - logs[starts]
    slice_bad = bad[starts + length] - bad[starts]
    need = max(20.0, 0.5 * fraction * logs[-1])  # enough lines to learn "normal" from
    ok = slice_logs >= need
    if not ok.any():
        return 0, length
    rate = np.where(ok, slice_bad / np.maximum(slice_logs, 1.0), np.inf)
    best = int(np.flatnonzero(rate <= rate.min() + 1e-12)[0])  # earliest on ties
    return best, best + length


def build(ctx) -> dict:
    """Write `windows` and `sessions`; return the frames the detectors need."""
    con, cfg = ctx.con, ctx.settings
    t0, t1, n_events = con.execute("SELECT min(ts), max(ts), count(*) FROM events").fetchone()
    if not n_events or t0 is None:
        ctx.window_info = {"window_s": None, "n_windows": 0, "note": "no events"}
        return {"empty": True}
    span = (t1 - t0).total_seconds()
    # size windows on the time that actually has logs, so a long collection gap doesn't coarsen them
    active_minutes = con.execute("SELECT count(DISTINCT CAST(floor(epoch_ms(ts) / 60000) AS BIGINT)) "
                                 "FROM events").fetchone()[0]
    active = min(span, 60.0 * active_minutes)
    window_s = choose_window(active if active < 0.8 * span else span, cfg, ctx.window_s)
    wms = int(window_s * 1000)

    kw_sql = ", ".join(f"sum(CASE WHEN regexp_matches(message, '{p}') THEN 1 ELSE 0 END) AS {k}"
                       for k, p in KEYWORDS.items())
    agg = con.execute(f"""
        SELECT service, CAST(floor(epoch_ms(ts) / {wms}) AS BIGINT) AS bucket,
               count(*) AS n_logs,
               count(*) FILTER (WHERE level IN ('ERROR', 'FATAL')) AS n_error,
               count(*) FILTER (WHERE level = 'WARN') AS n_warn,
               count(*) FILTER (WHERE level IN ('ERROR', 'FATAL') AND NOT coalesce(level_inferred, false))
                   AS n_error_explicit,
               count(*) FILTER (WHERE level = 'WARN' AND NOT coalesce(level_inferred, false)) AS n_warn_explicit,
               count(latency_ms) AS n_latency,
               quantile_cont(latency_ms, 0.5) AS p50_latency_ms,
               quantile_cont(latency_ms, 0.95) AS p95_latency_ms,
               avg(CASE WHEN status_code >= 500 THEN 1.0 WHEN status_code IS NOT NULL THEN 0.0 END) AS rate_5xx,
               {kw_sql}
        FROM events GROUP BY 1, 2
    """).df()
    res = con.execute(f"""
        SELECT service, CAST(floor(epoch_ms(ts) / {wms}) AS BIGINT) AS bucket, name, avg(value) AS v
        FROM metrics WHERE ts IS NOT NULL GROUP BY 1, 2, 3
    """).df()
    tpl = con.execute(f"""
        SELECT service, CAST(floor(epoch_ms(ts) / {wms}) AS BIGINT) AS bucket, template_id, count(*) AS c
        FROM events GROUP BY 1, 2, 3
    """).df()

    b_min, b_max = int(agg["bucket"].min()), int(agg["bucket"].max())
    # global grid -> baseline slice
    g = agg.groupby("bucket")[["n_logs", "n_error", "n_warn"]].sum().reindex(range(b_min, b_max + 1), fill_value=0)
    g["n_bad"] = g["n_error"] + g["n_warn"]
    s0, s1 = _quietest_slice(g, float(cfg["baseline"]["fraction"]), cfg["baseline"]["mode"])
    base_lo, base_hi = b_min + s0, b_min + s1  # [lo, hi)
    base_active = int((g["n_logs"].iloc[s0:s1] > 0).sum())

    # per-service grid: every window with logs plus up to 3 empty windows after each one, so silence right
    # after activity shows (an outage) while long collection gaps don't blow up the table
    frames = []
    for svc, part in agg.groupby("service"):
        nz = part["bucket"].to_numpy()
        idx = np.unique(np.concatenate([nz + k for k in range(4)]))
        idx = idx[idx <= b_max]
        f = part.set_index("bucket").reindex(idx)
        f["service"] = svc
        for c in ["n_logs", "n_error", "n_warn", "n_error_explicit", "n_warn_explicit", "n_latency", *KEYWORDS]:
            f[c] = f[c].fillna(0).astype(int)
        # first window of a service and the last window of the data are usually partial
        f["partial"] = False
        f.loc[f.index.min(), "partial"] = True
        if b_max in f.index:
            f.loc[b_max, "partial"] = True
        frames.append(f.reset_index().rename(columns={"index": "bucket"}))
    w = pd.concat(frames, ignore_index=True)
    with np.errstate(divide="ignore", invalid="ignore"):
        w["error_rate"] = np.where(w["n_logs"] > 0, w["n_error"] / w["n_logs"].clip(lower=1), np.nan)
        w["warn_rate"] = np.where(w["n_logs"] > 0, w["n_warn"] / w["n_logs"].clip(lower=1), np.nan)
        # detection uses levels the program wrote; levels guessed from words are shown but never vote
        w["error_rate_explicit"] = np.where(w["n_logs"] > 0, w["n_error_explicit"] / w["n_logs"].clip(lower=1), np.nan)
        w["warn_rate_explicit"] = np.where(w["n_logs"] > 0, w["n_warn_explicit"] / w["n_logs"].clip(lower=1), np.nan)
    if not res.empty:
        piv = res.pivot_table(index=["service", "bucket"], columns="name", values="v").reset_index()
        w = w.merge(piv, on=["service", "bucket"], how="left")
    for r in RESOURCES:
        if r not in w:
            w[r] = np.nan
    w["in_baseline"] = (w["bucket"] >= base_lo) & (w["bucket"] < base_hi)
    w["window_start"] = pd.to_datetime(w["bucket"] * wms, unit="ms")
    w["window_end"] = pd.to_datetime((w["bucket"] + 1) * wms, unit="ms")
    w = w.sort_values(["service", "bucket"]).reset_index(drop=True)

    # template matrix aligned with w, baseline template counts, new/rare per window
    key = pd.MultiIndex.from_frame(w[["service", "bucket"]])
    mat = tpl.pivot_table(index=["service", "bucket"], columns="template_id", values="c", aggfunc="sum",
                          fill_value=0).reindex(key, fill_value=0)
    mat.index = w.index
    base_counts = mat[w["in_baseline"].to_numpy()].sum(axis=0)
    rare_max = int(cfg["detectors"]["rare_max_count"])
    present = mat > 0
    new_cols = base_counts[base_counts == 0].index
    rare_cols = base_counts[(base_counts > 0) & (base_counts <= rare_max)].index
    w["n_new_templates"] = present[new_cols].sum(axis=1).astype(int) if len(new_cols) else 0
    w["n_rare_templates"] = present[rare_cols].sum(axis=1).astype(int) if len(rare_cols) else 0
    cols = list(mat.columns)
    w["template_counts"] = [json.dumps({c: int(v) for c, v in zip(cols, r) if v}) for r in mat.to_numpy()]
    store.insert_df(con, "windows", w)

    sessions = _sessions(con, base_lo * wms, base_hi * wms)
    ctx.window_info = {
        "window_s": window_s, "n_windows": int(len(w)), "n_buckets": int(b_max - b_min + 1),
        "baseline_start": str(pd.to_datetime(base_lo * wms, unit="ms")),
        "baseline_end": str(pd.to_datetime(base_hi * wms, unit="ms")),
        "baseline_mode": cfg["baseline"]["mode"], "n_sessions": int(len(sessions)),
        "baseline_minutes": round((base_hi - base_lo) * window_s / 60, 1), "baseline_active_windows": base_active,
    }
    return {"empty": False, "windows": w, "matrix": mat, "base_counts": base_counts, "sessions": sessions,
            "window_s": window_s}


def _sessions(con, base_lo_ms: int, base_hi_ms: int) -> pd.DataFrame:
    s = con.execute(f"""
        SELECT session_id, mode(service) AS service, min(ts) AS start_ts, max(ts) AS end_ts,
               count(*) AS n_events, count(*) FILTER (WHERE level IN ('ERROR', 'FATAL')) AS n_error,
               to_json(list(template_id ORDER BY ts, line_no))::VARCHAR AS event_seq,
               (epoch_ms(min(ts)) >= {base_lo_ms} AND epoch_ms(min(ts)) < {base_hi_ms}) AS in_baseline
        FROM events WHERE session_id IS NOT NULL GROUP BY session_id
    """).df()
    store.insert_df(con, "sessions", s)
    return s
