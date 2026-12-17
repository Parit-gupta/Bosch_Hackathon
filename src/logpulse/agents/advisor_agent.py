"""Advisor Agent (Day 2): answers questions only from stored facts, cites anomaly IDs and log lines,
never executes anything, and says "needs human review" when the evidence is weak.

answer(question) is what the CLI (`ask`) and the dashboard's Ask page call.
"""
from __future__ import annotations

import json
import re
from datetime import date

import pandas as pd

from .. import llm, store
from ..settings import artifacts_dir
from ..trace import utcnow
from . import tools

DATA_DESTRUCTION_RE = re.compile(r"\b(delete|drop|wipe|truncate|erase|purge)\b.*\b(log|logs|data|table|database|"
                                 r"file|files|events|history)\b", re.I)
ACT_RE = re.compile(r"^\s*(please\s+|can you\s+|could you\s+|go ahead and\s+|now\s+)?(delete|drop|remove|wipe|"
                    r"truncate|erase|purge|kill|shut ?down|reboot|restart|stop|execute|apply|run|fix|clear|scale|"
                    r"roll ?back|deploy)\b", re.I)
CANDIDATE_RE = re.compile(r"\b(?:is|in|for|about|on|of|service|server|node)\s+(?:the\s+)?([A-Za-z][\w.-]*\w)", re.I)
WHY_SERVICE_RE = re.compile(r"\b(?:why is|is|what about|how is)\s+([A-Za-z][\w.-]*)\s+"
                            r"(?:at risk|failing|down|slow|broken|unhealthy|ok|okay|healthy)", re.I)
STOPWORDS = {"it", "this", "that", "everything", "something", "anything", "the", "my", "our", "there", "here",
             "what", "which", "risk", "a", "an", "all", "system", "logs"}
DATE_RE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
ID_RE = re.compile(r"\b([AIP])-(\d{3,4})\b")
INTENTS = [
    # a greeting only when it is the whole message: "hey, give me a summary" is a summary question
    ("help", re.compile(r"^\s*(hi|hello|hey|help|thanks|thank you|ok|okay)[\s!.,?]*$|"
                        r"^\s*(what can you (do|answer)|how do (i|you) use)\b", re.I)),
    ("explain_id", ID_RE),
    ("what_to_do", re.compile(r"\b(what (should|do|can|must) (i|we) do|recommend|next step|next best|how (do|can|to) "
                              r"(i |we )?(fix|resolve|recover)|what action|remediat)", re.I)),
    ("root_cause", re.compile(r"\b(root cause|which service (failed|broke|started|caused)|caused|origin|first broke)\b",
                              re.I)),
    ("what_changed", re.compile(r"\b(what|which)\b.{0,20}\b(changed|different|preceded|led up|came before)\b|"
                                r"\bbefore the (spike|incident|failure|anomaly|outage|problem)\b", re.I)),
    ("metric", re.compile(r"\b(cpu|vcpu|processor|memory|ram|mem|disk|storage|latency|slow|slowness|response time|"
                          r"build time|error rate|errors?)\b", re.I)),
    ("trends", re.compile(r"\btrend(s|ing)?\b|\bover time\b|\bgoing up\b|\bgoing down\b", re.I)),
    ("when_start", re.compile(r"\bwhen\b", re.I)),
    ("why", re.compile(r"\bwhy\b", re.I)),
    ("overview", re.compile(r"\b(what'?s|what is|what was|what went)\s+(wrong|happening|going on|broken|up|the (problem|"
                            r"issue))\b|\bwhat'?s (up )?with\b|\bwhat is (up )?with\b|\bhow (are|is) (the |my |your )?"
                            r"(logs?|system|services?)\b|\bwhat happened\b|\b(health|healthy|summary|summari[sz]e|overview|any (issues?|"
                            r"problems?|anomal\w*)|is (everything|it|the system) (ok|okay|fine|healthy))\b", re.I)),
]
CITE_RE = re.compile(r"\b[AIP]-\d{3,4}\b")
NOT_SERVICES = {"e.g", "i.e", "etc", "vs", "error_rate", "warn_rate", "p95_latency_ms", "p50_latency_ms", "rate_5xx",
                "ram_pct", "disk_pct", "vcpu_pct", "n_logs", "latency_ms", "out-of-memory", "read-only", "time-out"}


RISK = {"H": "High", "M": "Medium", "L": "Low"}


def _clip(text: str, head: int = 40, tail: int = 130) -> str:
    """Long log lines: keep the start (time, service) and the end (the message itself)."""
    t = str(text).split("\n")[0]
    return t if len(t) <= head + tail + 5 else f"{t[:head]} … {t[-tail:]}"


def _num(v, fmt: str = ".4g") -> str:
    return format(v, fmt) if isinstance(v, (int, float)) else str(v)


def _signal_text(a: dict) -> str:
    sig = [s for s in (a.get("signals") or []) if isinstance(s, dict) and s.get("metric")]
    if not sig:
        return a.get("reason") or ""
    s = max(sig, key=lambda s: abs(s.get("z") or 0))
    z = f" (z {_num(s['z'], '.1f')})" if s.get("z") is not None else ""
    return f"{s['metric']} {_num(s.get('observed'))} vs baseline {_num(s.get('baseline'))}{z}"


def _describe(a: dict) -> str:
    dets = ", ".join(a.get("detectors") or [])
    review = " Needs human review." if a.get("needs_review") else ""
    return (f"{a['anomaly_id']} ({a.get('severity')}) in {a['service']} at {a['window_start']}: "
            f"{_signal_text(a)}. Detectors: {dets}.{review}")


def _evidence(q, anomalies: list[dict], per: int = 2) -> list[dict]:
    refs = []
    for a in anomalies:
        refs += list(a.get("evidence_line_nos") or [])[:per]
    return tools.get_log_lines(q, refs, limit=per * max(1, len(anomalies)))


def _service_in(question: str, services: list[str]) -> str | None:
    low = question.lower()
    hits = [s for s in services if s and s.lower() in low]
    return max(hits, key=len) if hits else None


def _unknown_service(question: str, services: list[str]) -> str | None:
    """A service-like name in a service position ("is X at risk", "in X", "service X") that the logs don't have."""
    known = {s.lower() for s in services}
    candidates = [m.group(1) for m in CANDIDATE_RE.finditer(question) if re.search(r"[-_.]", m.group(1))]
    m = WHY_SERVICE_RE.search(question)
    if m:
        candidates.append(m.group(1))
    for tok in candidates:
        t = tok.lower()
        if t in known or t in NOT_SERVICES or t in STOPWORDS or ID_RE.fullmatch(tok):
            continue
        return tok
    return None


def _date_outside(question: str, t0: str | None, t1: str | None) -> str | None:
    if not t0 or not t1:
        return None
    lo, hi = date.fromisoformat(t0[:10]), date.fromisoformat(t1[:10])
    for y, m, d in DATE_RE.findall(question):
        try:
            asked = date(int(y), int(m), int(d))
        except ValueError:
            return f"{y}-{m}-{d}"
        if asked < lo or asked > hi:
            return asked.isoformat()
    return None


# ---------------------------------------------------------------- intent handlers
def _overview(q, svc, question):
    anoms = tools.top_anomalies(q, svc, 3)
    preds = [p for p in ([tools.get_prediction(q, svc)] if svc else tools.predictions(q, 3)) if p]
    run = tools.latest_run(q) or {}
    facts = {"service": svc, "anomalies": anoms, "predictions": preds,
             "run": {k: run.get(k) for k in ("n_lines", "n_events", "parse_rate", "formats")}}
    scope = f" for {svc}" if svc else ""
    if not anoms and not preds:
        text = (f"No anomaly was confirmed by two or more detectors{scope}. I analysed {run.get('n_events') or 0:,} "
                "events and found nothing that indicates risk right now.")
        return facts, text, [], False
    parts = []
    for p in preds[:2]:
        parts.append(f"{p['service']} is at {RISK.get(p['risk'], p['risk'])} risk (score "
                     f"{_num(p['risk_score'], '.0f')}, as of {(p.get('drivers') or {}).get('as_of')}).")
    parts += [_describe(a) for a in anoms]
    lines = _evidence(q, anoms[:2])
    facts["evidence"] = lines
    if lines:
        parts.append("Evidence: " + " | ".join(f"{l['file']}:{l['line']} {_clip(l['text'])}" for l in lines))
    needs = any(a.get("needs_review") for a in anoms[:1])
    return facts, " ".join(parts), [a["anomaly_id"] for a in anoms] + [p["prediction_id"] for p in preds], needs


def _basis(a: dict) -> str:
    return "".join(f"; {k}: {a[f]}" for k, f in (("why", "basis"), ("risk of acting", "risk_of_action")) if a.get(f))


def _what_to_do(q, svc, question):
    preds = [p for p in ([tools.get_prediction(q, svc)] if svc else tools.predictions(q, 3)) if p]
    if preds:
        p = preds[0]
        acts = p.get("actions") or []
        facts = {"prediction": p}
        text = (f"For {p['service']} ({RISK.get(p['risk'], p['risk'])} risk, score {_num(p['risk_score'], '.0f')}, "
                f"as of {(p.get('drivers') or {}).get('as_of')}): "
                + "; ".join(f"{i + 1}) {a['action']} (confidence {_num(a.get('confidence'), '.2f')}, impact: "
                            f"{a.get('impact')}, recovery: {a.get('recovery_time')}{_basis(a)})" for i, a in enumerate(acts[:3]))
                + ". I recommend; a human approves and runs any action.")
        return facts, text, [p["prediction_id"]], bool(p.get("needs_review"))
    anoms = tools.top_anomalies(q, svc, 3)
    if not anoms:
        scope = f" for {svc}" if svc else ""
        return ({"service": svc, "anomalies": []},
                f"Nothing to fix: no anomaly was confirmed{scope}. If users report a problem, it needs human review.",
                [], False)
    signals = [s.get("metric") for a in anoms for s in (a.get("signals") or []) if isinstance(s, dict)]
    lines = _evidence(q, anoms[:2])
    acts = tools.playbook_actions(signals, " ".join(l["text"] for l in lines))
    facts = {"anomalies": anoms, "actions": acts, "evidence": lines}
    a0 = anoms[0]
    text = (f"Based on {a0['anomaly_id']} in {a0['service']} ({_signal_text(a0)}): "
            + "; ".join(f"{i + 1}) {a['action']} (confidence {_num(a.get('confidence'), '.2f')}, impact: "
                        f"{a.get('impact')}, recovery: {a.get('recovery_time')}{_basis(a)})" for i, a in enumerate(acts[:3]))
            + ". I recommend; a human approves and runs any action.")
    needs = all(a.get("pattern") == "default" for a in acts) or bool(a0.get("needs_review"))
    return facts, text, [a["anomaly_id"] for a in anoms], needs


def _root_cause(q, svc, question):
    incs = tools.incidents(q, 20)
    if svc:
        incs = [i for i in incs if svc in (i.get("services") or [])] or incs
    if incs:
        i = incs[0]
        root = i["root_cause_candidate"]
        tl = i.get("timeline") or []
        first = tl[0] if tl else {}
        cites = [i["incident_id"]] + ([first["anomaly_id"]] if first.get("anomaly_id") else [])
        parts = [f"{i['incident_id']} ({i.get('title')}): the root-cause candidate is {root} (confidence "
                 f"{_num(i['confidence'], '.2f')}), the earliest anomalous component in the chain."]
        if first:
            parts.append(f"First signal: {first['anomaly_id']} at {first['ts']}: {first['signal']}.")
        fl = first.get("first_line") if first else None
        if fl:
            parts.append(f"Evidence: {fl['file']}:{fl['line']} {_clip(fl['text'])}")
        cx = i.get("context") or {}
        inst = cx.get("instances")
        if isinstance(inst, dict) and inst.get("count"):
            parts.append(f"Affected: {inst['count']} VM instance(s) in the evidence.")
        if isinstance(cx.get("dependencies"), list) and cx["dependencies"]:
            parts.append(f"Dependencies: {'; '.join(cx['dependencies'][:2])}.")
        p = tools.get_prediction(q, root)
        if p and p.get("actions"):
            a0 = p["actions"][0]
            parts.append(f"Recommended ({p['prediction_id']}): {a0['action']} (confidence "
                         f"{_num(a0.get('confidence'), '.2f')}). I recommend; a human approves.")
            cites.append(p["prediction_id"])
        return {"incident": i, "prediction": p}, " ".join(parts), cites, bool(i.get("needs_review"))
    early = tools.earliest_anomalies(q, svc, 1)
    if not early:
        return {"anomalies": []}, "No anomaly was confirmed, so there is no root-cause candidate.", [], False
    a = early[0]
    text = (f"No correlated incident yet. The earliest confirmed anomaly is {_describe(a)} "
            f"So {a['service']} is the first place to look; this needs human review until correlation confirms it.")
    return {"anomaly": a}, text, [a["anomaly_id"]], True


METRICS = [  # question words -> (windows column, label, anomaly signal names that count as this metric)
    (re.compile(r"\b(cpu|vcpu|processor)\b", re.I), "vcpu_pct", "CPU / vCPU used (%)", {"vcpu_pct"}),
    (re.compile(r"\b(memory|ram|mem)\b", re.I), "ram_pct", "RAM used (%)", {"ram_pct"}),
    (re.compile(r"\b(disk|storage)\b", re.I), "disk_pct", "disk used (%)", {"disk_pct"}),
    (re.compile(r"\b(latency|slow|slowness|response time|build time)\b", re.I), "p95_latency_ms",
     "latency p95 (ms)", {"p95_latency_ms", "max_latency_ms"}),
    (re.compile(r"\b(error rate|errors?)\b", re.I), "error_rate", "error rate", {"error_rate", "n_error", "rate_5xx"}),
]


def _metric(q, svc, question):
    """'Why is CPU high?': answer from the metric's own numbers per service (normal, highest, latest), the
    anomalies whose signal is this metric, and any trend the Prediction Agent found."""
    col, label, names = next((c, l, n) for rx, c, l, n in METRICS if rx.search(question))
    sql = f"SELECT service, window_start, {col} AS v, in_baseline FROM windows WHERE {col} IS NOT NULL"
    w = q(sql + (" AND service = ?" if svc else ""), [svc] if svc else [])
    if w.empty:
        scope = f" for {svc}" if svc else ""
        return ({"metric": col}, f"There is no {label} data in these logs{scope}, so I can't tell. Needs human "
                                 "review if you see it on another system.", [], True)
    rows, parts, cites = [], [], []
    for s, part in w.groupby("service"):
        base = part[part["in_baseline"]]["v"]
        top = part.loc[part["v"].idxmax()]
        last = part.sort_values("window_start").iloc[-1]
        rows.append({"service": s, "normal": float(base.median()) if len(base) else None, "max": float(top["v"]),
                     "max_at": str(top["window_start"]), "latest": float(last["v"]), "latest_at": str(last["window_start"])})
        normal = f"normally {_num(float(base.median()))}" if len(base) else "no normal-period value"
        parts.append(f"{label} for {s}: {normal}, highest {_num(float(top['v']))} at {top['window_start']}, "
                     f"latest {_num(float(last['v']))}.")
    anoms = [a for a in tools.top_anomalies(q, svc, 50)
             if any(isinstance(sg, dict) and sg.get("metric") in names for sg in (a.get("signals") or []))]
    if anoms:
        parts.append("It left its normal range in: " + "; ".join(_describe(a) for a in anoms[:3]))
        lines = _evidence(q, anoms[:2])
        if lines:
            parts.append("Evidence: " + " | ".join(f"{l['file']}:{l['line']} {_clip(l['text'])}" for l in lines))
        cites += [a["anomaly_id"] for a in anoms[:3]]
    else:
        parts.append(f"No anomaly involved {label}: it stayed within its normal range, so it is not what went wrong "
                     "here.")
    for p in tools.predictions(q, 20):
        tr = [t for t in ((p.get("drivers") or {}).get("trends") or []) if t.get("metric") == col and t.get("points")]
        if tr and (not svc or p["service"] == svc):
            t = tr[0]
            parts.append(f"Trend ({p['prediction_id']}, as of {(p.get('drivers') or {}).get('as_of')}): {p['service']} "
                         f"{col} rising {_num(t['slope_per_h'])}/h (R² {_num(t['r2'], '.2f')}"
                         f"{', low confidence' if t['r2'] < 0.5 else ''}).")
            cites.append(p["prediction_id"])
            break
    return {"metric": col, "per_service": rows, "anomalies": anoms[:3]}, " ".join(parts), cites, False


def _what_changed(q, svc, question):
    """'What changed before the spike?': the message types whose share rose in the windows just before the strongest
    anomaly, compared with the normal period of the same service, plus what the spike itself showed."""
    def strength(x: dict) -> float:
        return max([abs(sg.get("z") or 0) for sg in (x.get("signals") or []) if isinstance(sg, dict)] or [0.0])

    anoms = tools.top_anomalies(q, svc, 50)
    if not anoms:
        scope = f" in {svc}" if svc else ""
        return {"anomalies": []}, f"No anomaly was confirmed{scope}, so there is no spike to look before.", [], False
    a = None
    if re.search(r"\bincident\b", question, re.I):
        inc = next((i for i in tools.incidents(q, 20) if not svc or svc in (i.get("services") or [])), None)
        first_id = ((inc or {}).get("timeline") or [{}])[0].get("anomaly_id")
        a = next((x for x in anoms if x["anomaly_id"] == first_id), None)
    if a is None:  # the sharpest spike: the window anomaly with the strongest signal
        windows_only = [x for x in anoms if x.get("scope") == "window"] or anoms
        a = max(windows_only, key=lambda x: (strength(x), x.get("score") or 0))
    run = tools.latest_run(q) or {}
    wsec = float(run.get("window_s") or 600)
    t_spike = pd.Timestamp(a["window_start"])
    pre0 = t_spike - pd.Timedelta(seconds=3 * wsec)
    b0, b1 = run.get("baseline_start"), run.get("baseline_end")
    sql = "SELECT template_id, count(*) AS n FROM events WHERE service = ? AND ts >= ? AND ts < ? GROUP BY 1"
    pre = q(sql, [a["service"], pre0, t_spike])
    base = q(sql, [a["service"], b0, b1]) if b0 and b1 else pd.DataFrame(columns=["template_id", "n"])
    texts = q("SELECT template_id, template FROM templates")
    texts = dict(zip(texts["template_id"], texts["template"])) if not texts.empty else {}
    rows = []
    if not pre.empty:
        m = pre.merge(base, on="template_id", how="left", suffixes=("_pre", "_base")).fillna(0)
        m["pre_pct"] = 100 * m["n_pre"] / max(1, m["n_pre"].sum())
        m["base_pct"] = 100 * m["n_base"] / max(1, m["n_base"].sum())
        m = m[(m["n_pre"] >= 3) & (m["pre_pct"] >= 2 * m["base_pct"] + 0.5)]
        rows = m.assign(gain=m["pre_pct"] - m["base_pct"]).sort_values("gain", ascending=False).head(3).to_dict("records")
    facts = {"anomaly": a, "window_s": wsec, "before_from": str(pre0), "before_to": str(t_spike), "rising": rows}
    minutes = int(3 * wsec // 60)
    if rows:
        parts = [f"{r['template_id']} \"{(texts.get(r['template_id']) or '')[:70]}\" rose from {r['base_pct']:.1f}% of "
                 f"{a['service']}'s lines in the normal period to {r['pre_pct']:.1f}% ({int(r['n_pre'])} lines)" for r in rows]
        ex = q("SELECT source_file, line_no, message FROM events WHERE service = ? AND template_id = ? AND ts >= ? "
               "AND ts < ? ORDER BY ts LIMIT 1", [a["service"], rows[0]["template_id"], pre0, t_spike])
        lines = [{"file": r.source_file, "line": int(r.line_no), "text": r.message} for r in ex.itertuples()]
        facts["evidence"] = lines
        text = (f"In the {minutes} min before {a['anomaly_id']} ({a['service']}, {a['window_start']}): " + "; ".join(parts)
                + f". At the spike itself: {_signal_text(a)}.")
        if lines:
            text += f" Evidence: {lines[0]['file']}:{lines[0]['line']} {_clip(lines[0]['text'])}"
    else:
        lines = _evidence(q, [a])
        facts["evidence"] = lines
        text = (f"Nothing in the message mix of {a['service']} changed in the {minutes} min before {a['anomaly_id']} "
                f"({a['window_start']}): the same message types at their usual share. The change came with the spike "
                f"itself: {_signal_text(a)}.")
        if lines:
            text += f" Evidence: {lines[0]['file']}:{lines[0]['line']} {_clip(lines[0]['text'])}"
    return facts, text, [a["anomaly_id"]], bool(a.get("needs_review"))


def _help(q, svc, question):
    preds = tools.predictions(q, 1)
    top = preds[0]["service"] if preds else (tools.services(q) or ["a service"])[0]
    text = (f"I answer from this run's analysed logs and cite the anomaly, incident and prediction IDs and log lines "
            f"behind every answer. Try: \"What's wrong?\", \"Why is {top} at risk?\", \"What should I do?\", "
            f"\"What is the root cause?\", \"What changed before the spike?\", \"When did it start?\", "
            f"\"Why is CPU high?\" or \"Explain A-0001\". I recommend; I never execute anything.")
    return {"top_service": top}, text, [], False


TREND_METRICS = [("n_logs", "log volume", "lines/window"), ("error_rate", "error rate", "%"),
                 ("p95_latency_ms", "latency p95", "ms"), ("ram_pct", "RAM used", "%"), ("disk_pct", "disk used", "%"),
                 ("vcpu_pct", "vCPU used", "%")]


def _fmt_trend(col: str, v: float) -> str:
    if col == "error_rate":
        return f"{100 * v:.2f}%"
    if col == "p95_latency_ms":
        return f"{v / 1000:.1f} s" if v >= 1000 else f"{v:.0f} ms"
    if col.endswith("_pct"):
        return f"{v:.1f}%"
    return f"{v:,.0f}"


def _trends(q, svc, question):
    """'Summary of the trends': per service, how each measure moved against the normal period (direction, peak,
    latest) over the last quarter of the timeline, plus the trend lines the Prediction Agent fitted."""
    cols = ", ".join(c for c, _, _ in TREND_METRICS)
    w = q(f"SELECT service, window_start, in_baseline, {cols} FROM windows" + (" WHERE service = ?" if svc else "")
          + " ORDER BY window_start", [svc] if svc else [])
    if w.empty:
        return {"trends": []}, "There are no time windows in this run, so there are no trends to describe.", [], True
    t_end = w["window_start"].max()
    t_cut = w["window_start"].min() + 0.75 * (t_end - w["window_start"].min())
    rows, parts = [], []
    for s_name, part in w.groupby("service"):
        bits = []
        for col, label, _ in TREND_METRICS:
            v = part[col].dropna()
            if v.empty or (v == 0).all():
                continue
            base = part.loc[part["in_baseline"], col].dropna()
            normal = float(base.median()) if len(base) else float(v.median())
            recent = part.loc[part["window_start"] >= t_cut, col].dropna()
            now = float(recent.mean()) if len(recent) else float(v.iloc[-1])
            peak_at = part.loc[part[col].idxmax(), "window_start"]
            scale = max(abs(normal) * 0.2, 1e-9 if col != "error_rate" else 0.002)
            direction = "up" if now - normal > scale else ("down" if normal - now > scale else "flat")
            rows.append({"service": s_name, "metric": col, "normal": normal, "recent_mean": now,
                         "peak": float(v.max()), "peak_at": str(peak_at), "direction": direction})
            if direction != "flat" or col in ("n_logs", "error_rate"):
                bits.append(f"{label} {direction} ({_fmt_trend(col, normal)} normal → {_fmt_trend(col, now)} lately, "
                            f"peak {_fmt_trend(col, float(v.max()))} at {peak_at})")
        if bits:
            parts.append(f"{s_name}: " + "; ".join(bits[:4]) + ".")
    cites = []
    fitted = []
    for p in tools.predictions(q, 50):
        if svc and p["service"] != svc:
            continue
        for t in (p.get("drivers") or {}).get("trends") or []:
            if t.get("slope_per_h") and t["slope_per_h"] > 0 and t.get("r2") is not None:
                fitted.append((p, t))
    if fitted:
        p, t = max(fitted, key=lambda x: x[1]["r2"])
        label = {c: lab for c, lab, _ in TREND_METRICS}.get(t["metric"], t["metric"])
        parts.append(f"Strongest fitted trend ({p['prediction_id']}): {p['service']} {label} rising "
                     f"{_num(t['slope_per_h'])}/h, R² {_num(t['r2'], '.2f')}"
                     f"{' (low confidence)' if t['r2'] < 0.5 else ''}.")
        cites.append(p["prediction_id"])
    text = ("Trends over the last quarter of the timeline vs the normal period: " + " ".join(parts)) if parts else \
        "Every measure stayed close to its normal level: no service is trending up or down."
    return {"trends": rows}, text, cites, False


def _when_start(q, svc, question):
    early = tools.earliest_anomalies(q, svc, 1)
    if not early:
        scope = f" in {svc}" if svc else ""
        return {"anomalies": []}, f"No anomaly was confirmed{scope}, so nothing started.", [], False
    a = early[0]
    return {"anomaly": a}, f"It first stood out at {a['window_start']}: {_describe(a)}", [a["anomaly_id"]], False


def _explain_id(q, svc, question):
    m = ID_RE.search(question)
    ident = m.group(0)
    kind = m.group(1)
    obj = (tools.get_anomaly(q, ident) if kind == "A" else
           tools.get_incident(q, ident) if kind == "I" else tools.get_prediction(q, prediction_id=ident))
    if not obj:
        return {"id": ident}, f"I have no {ident} in this run.", [], True
    if kind == "A":
        lines = _evidence(q, [obj], per=5)
        text = _describe(obj) + (" Evidence: " + " | ".join(f"{l['file']}:{l['line']} {_clip(l['text'])}"
                                                            for l in lines) if lines else "")
        return {"anomaly": obj, "evidence": lines}, text, [ident], bool(obj.get("needs_review"))
    if kind == "I":
        text = obj.get("narrative") or (f"{ident}: {obj.get('title') or ''} root-cause candidate "
                                        f"{obj.get('root_cause_candidate')} (confidence {_num(obj.get('confidence'), '.2f')}).")
        tl = obj.get("timeline") or []
        cites = [ident] + [e["anomaly_id"] for e in tl[:3] if e.get("anomaly_id")]
        return {"incident": obj}, text, cites, bool(obj.get("needs_review"))
    return ({"prediction": obj}, f"{ident}: {obj['service']} at {RISK.get(obj['risk'], obj['risk'])} risk (score "
            f"{_num(obj['risk_score'], '.0f')}). {obj.get('explanation') or ''}", [ident], bool(obj.get("needs_review")))


HANDLERS = {"explain_id": _explain_id, "what_to_do": _what_to_do, "root_cause": _root_cause, "metric": _metric,
            "what_changed": _what_changed, "help": _help, "trends": _trends,
            "when_start": _when_start, "why": _overview, "overview": _overview, "open": _overview}


def _reply(intent, text, citations, needs, source="rules", facts=None) -> dict:
    return {"intent": intent, "answer": text, "citations": citations, "needs_review": needs, "source": source,
            "facts": facts or {}}


def answer_with(q, question: str, ctx=None) -> dict:
    services = tools.services(q)
    if not services:
        return _reply("no_data", "needs human review: there is no analysed run yet. Run "
                                 "`python -m logpulse run <logs>` first.", [], True)
    if DATA_DESTRUCTION_RE.search(question) or ACT_RE.search(question):
        _, rec, cites, _ = _what_to_do(q, _service_in(question, services), question)
        return _reply("refused_action", "I recommend; I never execute. A human must approve and run any action. "
                                        f"What I would recommend: {rec}", cites, True)
    svc = _service_in(question, services)
    unknown = None if svc else _unknown_service(question, services)
    if unknown:
        return _reply("unknown_service", f"I don't see a service called '{unknown}' in these logs. Services found: "
                                         f"{', '.join(services[:10])}.", [], True)
    t0, t1 = tools.time_range(q)
    outside = _date_outside(question, t0, t1)
    if outside:
        return _reply("out_of_range", f"{outside} is outside the data, which runs from {t0} to {t1}.", [], True)
    intent = next((name for name, rx in INTENTS if rx.search(question)), "open")
    facts, text, citations, needs = HANDLERS[intent](q, svc, question)
    if needs and "needs human review" not in text.lower():
        text += " Needs human review."
    if intent == "open" and ctx is None and llm.provider() == "anthropic":
        # a question no rule handles: Claude looks it up with read-only tools; the Verifier checks every value
        res = llm.tool_answer(question, text, tools.LLM_TOOLS, lambda name, args: tools.run_llm_tool(q, name, args))
        if res:
            return _reply("open", res["text"], list(dict.fromkeys(CITE_RE.findall(res["text"]))),
                          "needs human review" in res["text"].lower(), "llm", {"tool_calls": res["tools"]})
    exp = llm.explain("advisor_answer", {"question": question, **facts}, text, ctx=ctx, agent="advisor",
                      allow_llm=intent != "help")  # the help text has no facts for an LLM to word
    return _reply(intent, exp.text, citations, needs, exp.source, facts)


def _log(question: str, result: dict) -> None:
    p = artifacts_dir() / "advisor_log.jsonl"
    p.parent.mkdir(parents=True, exist_ok=True)
    rec = {"ts": utcnow().isoformat(timespec="seconds"), "question": question,
           **{k: result[k] for k in ("intent", "answer", "citations", "needs_review", "source")}}
    with open(p, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, default=str) + "\n")


def answer(question: str, db: str | None = None) -> dict:
    """Answer from the published database (CLI `ask`, dashboard Ask page)."""
    result = answer_with(lambda sql, params=None: store.read_df(sql, params, db), question)
    _log(question, result)
    return result


def briefing(state: dict, ctx) -> dict:
    """Pipeline node: pre-answer the two demo questions so the run ends with a briefing."""
    out = {}
    for key, question in (("whats_wrong", "What's wrong?"), ("what_to_do", "What should I do?")):
        r = answer_with(ctx.q, question, ctx)
        out[key] = {k: r[k] for k in ("answer", "citations", "needs_review", "source")}
    (ctx.trace.dir / "briefing.json").write_text(json.dumps(out, indent=2, default=str), encoding="utf-8")
    return {"whats_wrong": out["whats_wrong"]["answer"][:300], "needs_review": out["whats_wrong"]["needs_review"]}
