"""Log Analysis Agent (Day 1, Milestones 1 + 2): ingest + detect + evidence + findings.

All numbers come from the tools below; the LLM (if any) only words the findings summary, through the Verifier.
Every tool step writes a trace line (agent=log_analysis, event=tool) so the Agents page shows what the agent did.
"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Callable

import pandas as pd

from .. import llm
from ..analysis import detectors, features, findings, fusion, sequences
from ..ingest import plpe


def _step(ctx, tool: str, fn: Callable[[], Any], brief: Callable[[Any], dict]) -> Any:
    t0 = time.perf_counter()
    result = fn()
    ctx.trace.event(agent="log_analysis", event="tool", tool=tool,
                    duration_ms=round(1000 * (time.perf_counter() - t0), 1), outputs=brief(result))
    return result


def run(state: dict, ctx) -> dict:
    def _brief_ingest(p: dict) -> dict:
        plpe_info = p.get("plpe") or {}
        pm = plpe_info.get("metrics") or {}
        plan = plpe_info.get("plan") or {}
        return {
            "files": p["n_files"],
            "formats": p["formats"],
            "events": p["n_events"],
            "parse_rate": p["parse_rate"],
            "templates": p["n_templates"],
            "plpe_mode": pm.get("mode", "sequential"),
            "plan_reason": plan.get("reason"),
            "workers": pm.get("workers", 1),
            "chunks": pm.get("total_chunks", 1),
            "records_per_s": pm.get("records_per_second"),
            "analyze_s": pm.get("analyze_seconds", 0.0),
            "distribute_s": pm.get("distribute_seconds", 0.0),
            "parse_s": pm.get("parse_seconds"),
            "drain_s": pm.get("drain_seconds"),
            "aggregation_s": pm.get("aggregation_seconds"),
            "validation_s": pm.get("validation_seconds"),
            "total_s": pm.get("total_seconds"),
            "peak_mb": pm.get("peak_memory_mb"),
            "cpu_pct": pm.get("cpu_utilization_pct"),
            "workers_detail": plpe_info.get("workers_detail") or [],
            "chunks_detail": (plpe_info.get("chunks_detail") or [])[:50],
        }

    profile = _step(ctx, "ingest", lambda: plpe.ingest(Path(state["input_path"]), ctx), _brief_ingest)
    ctx.profile = profile
    out = detect(state, ctx)
    out["profile"] = {k: profile[k] for k in ("n_files", "formats", "n_lines", "n_events", "parse_rate",
                                             "ts_rate", "time_start", "time_end", "n_templates")}
    if profile.get("plpe"):
        out["plpe"] = profile["plpe"]["metrics"]
    out["services"] = list(profile["services"])[:10]
    return out


def detect(state: dict, ctx) -> dict:
    for table in ("anomalies", "sessions", "windows"):  # re-runs (`analyze`) start clean
        ctx.con.execute(f"DELETE FROM {table}")
    feats = _step(ctx, "windows_and_baseline", lambda: features.build(ctx),
                  lambda f: {k: ctx.window_info.get(k) for k in ("window_s", "n_windows", "baseline_start",
                                                                 "baseline_end", "n_sessions")})
    det = _step(ctx, "window_detectors_D1_D4", lambda: detectors.run_all(ctx, feats),
                lambda d: {k: int(d["votes"][f"{k}_fired"].sum()) for k in ("D1", "D2", "D3", "D4")}
                if not d.get("empty") else {})
    srec, ssum = _step(ctx, "session_detectors_D1_D2_D3_D5", lambda: sequences.detect(ctx, feats),
                       lambda r: r[1])
    n_anomalies = _step(ctx, "fusion_spikes_evidence", lambda: fusion.fuse_and_store(ctx, det, srec),
                        lambda n: {"confirmed": n, "normal_spikes": ctx.window_info.get("n_normal_spikes", 0)})
    f = _step(ctx, "findings", lambda: findings.build(ctx), lambda f: {"anomalies": f["facts"]["n_anomalies"]})
    exp = llm.explain("findings_summary", f["facts"], f["summary_rules"], ctx=ctx, agent="log_analysis")
    findings.write(ctx, f, exp)
    votes = det.get("votes")
    fired = {d: int(votes[f"{d}_fired"].sum()) for d in ("D1", "D2", "D3", "D4")} if votes is not None else {}
    return {"n_anomalies": n_anomalies, "window_s": ctx.window_info.get("window_s"),
            "n_windows": ctx.window_info.get("n_windows"), "baseline_start": ctx.window_info.get("baseline_start"),
            "baseline_end": ctx.window_info.get("baseline_end"), "windows_fired": fired, "sessions": ssum,
            "summary_source": exp.source, "summary": exp.text}


def zoom(state: dict, ctx) -> dict:
    """Handoff from the Correlation Agent: look again at an incident with windows 4x finer and find, per service,
    the first abnormal line vs the normal period (a real ERROR/FATAL line, an operation slower than the normal
    99.5th percentile, or a message type never seen in the normal period). Results go to ctx.zoom_results, which
    the Correlation Agent reads on its second pass."""
    reqs = state.get("zoom_requests") or []
    if not reqs:
        return {"zoomed": 0}
    window_s = float(ctx.window_info.get("window_s") or 600)
    fine = max(float(ctx.settings["windows"]["min_seconds"]), window_s / 4)
    b0, b1 = ctx.window_info.get("baseline_start"), ctx.window_info.get("baseline_end")
    out = []
    for r in reqs:
        res = {"fine_window_s": fine, "services": {}}
        for svc in r["services"]:
            known, lat_hi = None, None
            if b0 and b1:
                known = set(ctx.q("SELECT DISTINCT template_id FROM events WHERE service = ? AND ts >= ? AND ts < ?",
                                  [svc, pd.Timestamp(b0), pd.Timestamp(b1)])["template_id"])
                q = ctx.q("SELECT quantile_cont(latency_ms, 0.995) AS q FROM events WHERE service = ? AND ts >= ? "
                          "AND ts < ? AND latency_ms IS NOT NULL", [svc, pd.Timestamp(b0), pd.Timestamp(b1)])
                lat_hi = None if q.empty or pd.isna(q.iloc[0]["q"]) else float(q.iloc[0]["q"])
            ev = ctx.q("""SELECT ts, source_file, line_no, level, level_inferred, template_id, latency_ms FROM events
                          WHERE service = ? AND ts >= ? AND ts <= ? ORDER BY ts, line_no""",
                       [svc, pd.Timestamp(r["start"]), pd.Timestamp(r["end"])])
            if ev.empty:
                continue
            err = ev["level"].isin(["ERROR", "FATAL"]) & ~ev["level_inferred"].fillna(False).astype(bool)
            slow = ev["latency_ms"] > lat_hi if lat_hi is not None else pd.Series(False, index=ev.index)
            new = ~ev["template_id"].isin(known) if known else pd.Series(False, index=ev.index)
            abnormal = err | slow.fillna(False) | new
            if not abnormal.any():
                res["services"][svc] = {"onset": None, "why": "no abnormal line at the finer resolution"}
                continue
            i = abnormal.idxmax()
            why = ("a real " + ev.at[i, "level"] + " line" if err[i] else
                   f"an operation took {ev.at[i, 'latency_ms']:.0f} ms (normal 99.5th percentile {lat_hi:.0f} ms)"
                   if slow[i] else "a message type never seen in the normal period")
            buckets = (ev.loc[abnormal, "ts"] - pd.Timestamp(0)) // pd.Timedelta(seconds=fine)
            peak = int(buckets.value_counts().idxmax())
            res["services"][svc] = {"onset": str(ev.at[i, "ts"]), "file": ev.at[i, "source_file"],
                                    "line": int(ev.at[i, "line_no"]), "why": why,
                                    "abnormal_lines": int(abnormal.sum()),
                                    "peak_window": str(pd.Timestamp(0) + pd.Timedelta(seconds=fine * peak))}
        ctx.zoom_results[r["key"]] = res
        out.append({"incident": r["incident"], "reason": r["reason"],
                    "onsets": {s: v.get("onset") for s, v in res["services"].items()}})
    return {"zoomed": len(reqs), "fine_window_s": fine, "results": out}
