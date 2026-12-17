"""Milestone 2 (Anomaly Detection): `python -m logpulse detect <file or folder> [--out out]`.

Runs the Log Analysis Agent (inside the normal pipeline) and writes, all from code:
  out/anomalies.parquet       every anomaly with detector votes, signals vs baseline, evidence references
  out/FINDINGS.md             what the agent did, top anomalies with real log lines, early-warning signals
  out/charts/anomalies_timeline.png, out/charts/signals_with_anomalies.png
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from . import store, trace
from .agents import tools
from .explore import _copy, _lines_block, _series, _table
from .settings import db_path, load_settings

SEV_COLOR = {"high": "tab:red", "medium": "tab:orange", "low": "tab:olive", "info": "tab:gray"}


def _strongest(sig: list) -> dict | None:
    sig = [s for s in (sig or []) if s.get("z") is not None]
    return max(sig, key=lambda s: abs(s["z"])) if sig else None


def _sig_text(sig: list) -> str:
    s = _strongest(sig)
    return f"{s['metric']} {s['observed']:.4g} vs baseline {s['baseline']:.4g} (z {s['z']:.1f})" if s else "-"


def charts(a: pd.DataFrame, w: pd.DataFrame, run: pd.Series, out: Path) -> list[str]:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    out.mkdir(parents=True, exist_ok=True)
    made = []
    b0, b1 = pd.to_datetime(run["baseline_start"]), pd.to_datetime(run["baseline_end"])
    window = pd.Timedelta(seconds=float(run["window_s"] or 60))

    # 1. timeline: one row per service, a marker per anomaly
    services = sorted(set(w["service"]) | set(a["service"])) if not a.empty else sorted(set(w["service"]))
    fig, ax = plt.subplots(figsize=(11, 1.2 + 0.5 * len(services)))
    ypos = {s: i for i, s in enumerate(services)}
    if pd.notna(b0):
        ax.axvspan(b0, b1, color="tab:green", alpha=0.08, label="baseline")
    act = w[w["n_logs"] > 0]
    ax.scatter(act["window_start"], act["service"].map(ypos), s=2, color="lightgray", label="windows with logs")
    for (scope, normal), part in a.groupby(["scope", "is_normal_spike"]) if not a.empty else []:
        marker = "x" if normal else ("o" if scope == "session" else "s")
        label = "normal spike (S5)" if normal else f"{scope} anomaly"
        ax.scatter(part["window_start"], part["service"].map(ypos), marker=marker, s=60,
                   c=[SEV_COLOR.get(v, "black") for v in part["severity"]], label=label, zorder=3)
    ax.set_yticks(range(len(services)))
    ax.set_yticklabels(services, fontsize=8)
    ax.set_title("Anomalies over time (colour = severity: red high, orange medium, olive low)")
    ax.legend(fontsize=7, loc="upper left", ncol=4)
    fig.autofmt_xdate()
    fig.tight_layout()
    fig.savefig(out / "anomalies_timeline.png", dpi=110)
    plt.close(fig)
    made.append("anomalies_timeline.png")

    # 2. the metrics that fired, with anomaly markers
    metrics = [("error_rate", "error rate (windows with >= 5 lines)")]
    if w["p95_latency_ms"].notna().any():
        metrics.append(("p95_latency_ms", "latency p95 (ms)"))
    fig, axes = plt.subplots(len(metrics), 1, figsize=(11, 3.2 * len(metrics)), squeeze=False)
    top = w.groupby("service")["n_logs"].sum().sort_values(ascending=False).head(4).index
    for ax, (col, title) in zip(axes[:, 0], metrics):
        data = w[w["n_logs"] >= 5] if col == "error_rate" else w
        for svc in top:
            part = data[data["service"] == svc].dropna(subset=[col])
            if part.empty:
                continue
            xs, ys = _series(part, col, window)
            ax.plot(xs, ys, linewidth=1, label=svc)
            marks = a[(a["service"] == svc) & ~a["is_normal_spike"]] if not a.empty else a
            for _, r in marks.iterrows():
                if any(sg["metric"] in (col, "max_latency_ms" if col == "p95_latency_ms" else col)
                       for sg in r["signals"] or []):
                    near = part.iloc[(part["window_start"] - r["window_start"]).abs().argsort()[:1]]
                    ax.scatter(near["window_start"], near[col], s=90, facecolors="none",
                               edgecolors=SEV_COLOR.get(r["severity"], "red"), linewidths=2, zorder=3)
                    if r["scope"] == "window":  # session markers stay unlabelled (they cluster)
                        ax.annotate(r["anomaly_id"], (near["window_start"].iloc[0], near[col].iloc[0]),
                                    fontsize=7, xytext=(4, 4), textcoords="offset points")
        if pd.notna(b0):
            ax.axvspan(b0, b1, color="tab:green", alpha=0.08)
        ax.set_title(f"{title}; circles = anomalies whose signal is this metric")
        ax.legend(fontsize=7, loc="upper left")
    fig.autofmt_xdate()
    fig.tight_layout()
    fig.savefig(out / "signals_with_anomalies.png", dpi=110)
    plt.close(fig)
    made.append("signals_with_anomalies.png")
    return made


def write_findings(q, res: dict, a: pd.DataFrame, run: pd.Series, names: list[str], cfg: dict, out: Path) -> Path:
    la = res["summaries"]["log_analysis"]
    ssum = la.get("sessions") or {}
    det = cfg["detectors"]
    conf = a[~a["is_normal_spike"]] if not a.empty else a
    md = [f"# Findings: `{res['profile']['input']}`", "",
          f"Milestone 2 report from run `{res['run_id']}` (`python -m logpulse detect`). Every number comes from code; "
          "every anomaly links to real log lines.", "",
          "## Summary", "", la.get("summary", ""), ""]

    md += ["## How the Log Analysis Agent decides", "",
           f"- **Normal** = baseline, the quietest 35 % of the timeline: {run['baseline_start']} → {run['baseline_end']}.",
           f"- **Windows** of {int(run['window_s'])} s per service. Four window detectors vote: D1 robust z-score "
           f"(≥ {det['z_threshold']} and beyond the baseline's 99.5th percentile) on error rate, volume, latency p95, "
           "5xx and resources · D2 message types never seen in the baseline · D3 unusual mix of known message types "
           "(PCA) · D4 outlier (IsolationForest).",
           "- **Sessions** (all events of one VM instance or HDFS block): D1 on its slowest operation and error count, "
           "D2, D3, and D5, a model of normal event order that flags events it does not expect.",
           f"- **An anomaly needs ≥ {cfg['fusion']['min_votes']} detectors to agree, or D1 alone with z ≥ "
           f"{det['z_extreme']}.** Volume spikes where nothing else moves and that last one window are labelled "
           "normal (S5). Fewer than 3 evidence lines → *needs human review*.", ""]

    steps = [t for t in trace.read_trace(res["run_id"]) if t.get("agent") == "log_analysis" and t.get("event") == "tool"]
    md += ["## What the agent did (from the run trace)", "", _table(pd.DataFrame(
        [{"step": t["tool"], "ms": t["duration_ms"], "output": json.dumps(t["outputs"], default=str)[:150]}
         for t in steps])), ""]

    md += ["## Detector activity", "",
           f"- Window votes: {json.dumps(la.get('windows_fired', {}))} of {la.get('n_windows', 0):,} service-windows.",
           f"- Sessions: {ssum.get('n_sessions', 0):,} ({ssum.get('baseline_sessions', 0):,} start in the baseline"
           + (f"; {ssum['gapped_sessions']} span a collection gap and are judged on D1 only" if ssum.get('gapped_sessions')
              else "") + f"). Votes: {json.dumps(ssum.get('fired', {}))}." + (f" {ssum['note']}." if ssum.get("note") else ""),
           f"- Confirmed anomalies: **{len(conf)}** ({int((conf['scope'] == 'window').sum()) if len(conf) else 0} "
           f"window, {int((conf['scope'] == 'session').sum()) if len(conf) else 0} session); normal spikes: "
           f"{int(a['is_normal_spike'].sum()) if len(a) else 0}.", ""]

    if conf.empty:
        md += ["## Anomalies", "", "No anomaly was confirmed by two or more detectors.", ""]
    else:
        tab = pd.DataFrame([{"id": r["anomaly_id"], "scope": r["scope"], "service": r["service"],
                             "start": str(r["window_start"])[:19], "detectors": ", ".join(r["detectors"]),
                             "severity": r["severity"], "strongest signal": _sig_text(r["signals"]),
                             "review": "yes" if r["needs_review"] else "no"} for _, r in conf.iterrows()])
        md += ["## All confirmed anomalies", "", _table(tab), ""]

        md += ["## Top anomalies with evidence", ""]
        for _, r in conf.sort_values("score", ascending=False).head(6).iterrows():
            lines = tools.get_log_lines(q, r["evidence_line_nos"], limit=6)
            md += [f"### {r['anomaly_id']} · {r['severity']} · {r['service']} · {str(r['window_start'])[:19]} → "
                   f"{str(r['window_end'])[:19]}", ""]
            if r["session_id"]:
                md += [f"Session: `{r['session_id']}`", ""]
            for d, v in r["votes"].items():
                if v.get("fired"):
                    md += [f"- **{d}**: {v['reason']}"]
            md += ["", "Evidence (file:line):", "",
                   _lines_block(pd.DataFrame([{"source_file": x["file"], "line_no": x["line"], "message": x["text"]}
                                              for x in lines])) if lines else "_no lines_", ""]

        md += ["## Early-warning signals", "",
               "The first confirmed anomaly of each service in the timeline, i.e. the earliest point where its "
               "behaviour left the baseline:", ""]
        first = conf.sort_values("window_start").groupby("service").head(1)
        md += [_table(pd.DataFrame([{"service": r["service"], "first anomaly": r["anomaly_id"],
                                     "at": str(r["window_start"])[:19], "signal": _sig_text(r["signals"]),
                                     "detectors": ", ".join(r["detectors"])} for _, r in first.iterrows()])), ""]
        svc = conf.groupby("service").agg(anomalies=("anomaly_id", "count"), first=("window_start", "min"),
                                          last=("window_start", "max")).reset_index()
        svc["first"], svc["last"] = svc["first"].astype(str).str[:19], svc["last"].astype(str).str[:19]
        md += ["## Affected services", "", _table(svc), ""]

    normal = a[a["is_normal_spike"]] if not a.empty else a
    md += ["## Volume spikes classified as normal (S5)", ""]
    md += ([f"- {r['anomaly_id']} {r['service']} {str(r['window_start'])[:19]}: {r['reason']}"
            for _, r in normal.iterrows()] or ["_none_"]) + [""]

    md += _incident_sections(q)

    keys = q("""SELECT count(DISTINCT request_id) AS request_ids, count(DISTINCT instance_id) AS instance_ids,
                       count(DISTINCT CASE WHEN session_id LIKE 'blk_%' THEN session_id END) AS block_ids
                FROM events""").iloc[0]
    md += ["## Linking keys and metrics in these logs", "",
           f"- Keys that link events across services: {int(keys['request_ids']):,} request ids, "
           f"{int(keys['instance_ids']):,} instance ids, {int(keys['block_ids']):,} block ids.",
           f"- Services with confirmed anomalies: {', '.join(sorted(conf['service'].unique())) if len(conf) else 'none'}.",
           f"- Metrics present for trends: {', '.join(m for m in ('p95_latency_ms', 'ram_pct', 'disk_pct', 'vcpu_pct') if q(f'SELECT count({m}) AS n FROM windows').iloc[0]['n']) or 'none'}.",
           ""]
    md += ["## Charts", ""] + [f"![{n}](charts/{n})" for n in names] + [""]
    path = out / "FINDINGS.md"
    path.write_text("\n".join(md), encoding="utf-8")
    return path


def _incident_sections(q) -> list[str]:
    """Milestone 3: incidents (Correlation Agent) and predictions with actions (Prediction Agent)."""
    md = ["## Incidents (Correlation Agent)", "",
          "Anomalies close in time are linked when they share a service, a request/instance/block id in their "
          "evidence, or a dependency learned from shared request ids. Root-cause candidate = earliest anomalous "
          "component.", ""]
    incs = q("SELECT * FROM incidents ORDER BY start_ts")
    if incs.empty:
        md += ["_No incidents._", ""]
    else:
        md += [_table(pd.DataFrame([{"id": r.incident_id, "start": str(r.start_ts)[:19], "title": r.title,
                                     "root cause": r.root_cause_candidate, "confidence": r.confidence,
                                     "anomalies": len(json.loads(r.anomaly_ids)),
                                     "review": "yes" if r.needs_review else "no"} for r in incs.itertuples()])), ""]
        detail = incs.sort_values(["confidence", "start_ts"], ascending=[False, True]).head(5)
        for r in detail.sort_values("start_ts").itertuples():
            cx = json.loads(r.context) if isinstance(r.context, str) else {}
            md += [f"### {r.incident_id}: {r.title} · root cause **{r.root_cause_candidate}** · confidence "
                   f"{r.confidence:.2f}{' · needs human review' if r.needs_review else ''}", "", r.narrative, "",
                   "Context (from the evidence lines): " + "; ".join(
                       f"{k}: {v if not isinstance(v, (list, dict)) else json.dumps(v, default=str)}"
                       for k, v in cx.items() if k != "services"), "",
                   _table(pd.DataFrame([{"time": str(t["ts"])[:19], "anomaly": t["anomaly_id"], "service": t["service"],
                                         "severity": t["severity"], "signal": t["signal"],
                                         "first line": (f"{t['first_line']['file']}:{t['first_line']['line']}"
                                                        if t.get("first_line") else "-")}
                                        for t in json.loads(r.timeline)])), ""]
        if len(incs) > len(detail):
            md += [f"_{len(incs) - len(detail)} more incidents in the table above; details in `incidents`._", ""]
    md += ["## Predictions and recommended actions (Prediction Agent)", "",
           "Risk 0–100 = recent anomalies (max 50) + persistence (20) + rising trend towards the alarm level (20) "
           "+ precursor templates (10) + spread across services (10). High ≥ 70, Medium 40–69, Low < 40. "
           "We recommend; a human approves every action.", ""]
    preds = q("SELECT * FROM predictions ORDER BY prediction_id")
    if not preds.empty:
        md += [_table(pd.DataFrame([{"id": r.prediction_id, "service": r.service,
                                     "as of": json.loads(r.drivers)["as_of"][:19], "risk": r.risk,
                                     "score": r.risk_score,
                                     "risk pattern": ", ".join(json.loads(r.drivers).get("risk_patterns") or []) or "-",
                                     "top action": (json.loads(r.actions) or [{}])[0].get("action", "-")}
                                    for r in preds.itertuples()])), ""]
        for r in preds[preds["risk"].isin(["H", "M"])].head(5).itertuples():
            md += [f"### {r.prediction_id} · {r.service} · {r.risk}", "", r.explanation, ""]
    md += _walkthrough(q)
    return md


def _walkthrough(q) -> list[str]:
    """Day 2 checkpoint: one incident traced from the first signal to the recommended action, evidence at each step."""
    from .agents.advisor_agent import answer_with

    incs = q("SELECT * FROM incidents ORDER BY confidence DESC, start_ts")
    if incs.empty:
        return []
    # trace the incident behind the highest-risk prediction, so every step (and the Advisor) talks about the same one
    top = q("SELECT evidence_ids FROM predictions ORDER BY risk_score DESC LIMIT 1")
    linked = [x for x in (json.loads(top.iloc[0]["evidence_ids"]) if not top.empty else []) if str(x).startswith("I-")]
    pick = incs[incs["incident_id"].isin(linked)]
    i = (pick if not pick.empty else incs).iloc[0]
    tl, cx = json.loads(i["timeline"]), json.loads(i["context"]) if isinstance(i["context"], str) else {}
    first = tl[0]
    a = tools.get_anomaly(q, first["anomaly_id"])
    lines = tools.get_log_lines(q, a["evidence_line_nos"], limit=3) if a else []
    root = i["root_cause_candidate"]
    pred = q("""SELECT * FROM predictions WHERE service = ? AND list_contains(from_json(evidence_ids, '["VARCHAR"]'), ?)
                ORDER BY risk_score DESC LIMIT 1""", [root, i["incident_id"]])
    if pred.empty:
        pred = q("SELECT * FROM predictions WHERE service = ? ORDER BY risk_score DESC LIMIT 1", [root])
    trace_steps = [t for t in trace.read_trace() if t.get("event") == "end" and t.get("agent") != "orchestrator"]
    md = ["## End to end: one incident from the first signal to the recommended action", "",
          "This answers the Day 2 checkpoint: *correlate, predict and recommend with clear evidence*.", "",
          "**Agents in this run:** " + " → ".join(f"{t['agent']} ({t.get('duration_ms', 0):.0f} ms)" for t in trace_steps),
          "", f"1. **Log Analysis Agent** flagged {first['anomaly_id']} in {first['service']} at {first['ts']}: "
          f"{first['signal']} (detectors: {', '.join(first['detectors'])}).", "",
          _lines_block(pd.DataFrame([{"source_file": x["file"], "line_no": x["line"], "message": x["text"]}
                                     for x in lines])) if lines else "", "",
          f"2. **Correlation Agent** linked {len(tl)} anomal{'y' if len(tl) == 1 else 'ies'} into {i['incident_id']} "
          f"({i['title']}) and named **{root}** as the root-cause candidate, confidence {i['confidence']:.2f}. "
          f"Context: {json.dumps({k: v for k, v in cx.items() if k in ('components', 'instances', 'dependencies')}, default=str)}.",
          ""]
    if not pred.empty:
        p = pred.iloc[0]
        acts = json.loads(p["actions"])
        md += [f"3. **Prediction Agent** rated {root} **{ {'H': 'High', 'M': 'Medium', 'L': 'Low'}[p['risk']] }** "
               f"(score {p['risk_score']:g}, {p['prediction_id']}).", "", p["explanation"], "",
               "4. **Recommended actions** (we recommend; a human approves and runs them):", "",
               _table(pd.DataFrame([{"action": x["action"], "confidence": x.get("confidence"), "impact": x.get("impact"),
                                     "recovery time": x.get("recovery_time")} for x in acts])), ""]
    reply = answer_with(q, f"What should I do about {root}?")
    md += [f"5. **Advisor Agent**, asked *\"What should I do about {root}?\"*: {reply['answer']}", ""]
    return md


def run(input_path: str | Path, out_dir: str | Path = "out", db: str | Path | None = None,
        window_s: float | None = None) -> dict:
    from .agents.graph import run_pipeline

    res = run_pipeline(input_path, db=db, window_s=window_s)
    dbp = Path(db) if db else db_path()
    q = lambda sql, params=None: store.read_df(sql, params, dbp)  # noqa: E731
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    _copy(dbp, "SELECT * FROM anomalies ORDER BY window_start", out / "anomalies.parquet")
    a = q("SELECT * FROM anomalies ORDER BY window_start")
    for col in ("detectors", "signals", "votes", "evidence_line_nos"):
        a[col] = a[col].apply(lambda v: json.loads(v) if isinstance(v, str) else v)
    if not a.empty:
        a["is_normal_spike"] = a["is_normal_spike"].fillna(False).astype(bool)
    w = q("SELECT * FROM windows")
    run_row = q("SELECT * FROM runs").iloc[0]
    names = charts(a, w, run_row, out / "charts") if not w.empty else []
    path = write_findings(q, res, a, run_row, names, load_settings(), out)
    return {"run": res, "findings_md": str(path), "charts": names, "parquet": str(out / "anomalies.parquet")}
