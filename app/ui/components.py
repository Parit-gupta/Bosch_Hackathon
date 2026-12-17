"""Reusable pieces (docs/UI-PROMPT.md §4): stat tile, status badge, chips, log viewer, Evidence drawer, pipeline.

All log text goes through html.escape before it is put into HTML.
"""
from __future__ import annotations

import html
import json
import re
from datetime import datetime
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from . import data, theme

VAR_RE = re.compile(r"(\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b|blk_-?\d+|"
                    r"(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?::\d+)?(?![\w.])|\b0x[0-9a-fA-F]+\b|\b[0-9a-f]{16,}\b|"
                    r"(?<![\w.])-?\d+(?:\.\d+)?(?![\w.]))")


def md(s: str) -> None:
    st.markdown(s, unsafe_allow_html=True)


# ---------------------------------------------------------------- formatting
def fmt_metric(metric: str | None, v) -> str:
    if v is None or (isinstance(v, float) and v != v):
        return "–"
    m = metric or ""
    v = float(v)
    if "latency" in m:
        return f"{v / 1000:.1f} s" if v >= 1000 else f"{v:.0f} ms"
    if m in ("error_rate", "warn_rate", "rate_5xx"):
        return f"{100 * v:.1f} %"
    if m.endswith("_pct"):
        return f"{v:.1f} %"
    if m in ("n_logs", "log_volume", "n_error", "n_error_explicit"):
        return f"{v:,.0f} lines"
    return f"{v:,.4g}"


METRIC_LABEL = {"error_rate": "error rate", "warn_rate": "warn rate", "p95_latency_ms": "latency p95",
                "max_latency_ms": "slowest operation", "rate_5xx": "5xx rate", "ram_pct": "RAM used",
                "disk_pct": "disk used", "vcpu_pct": "vCPU used", "log_volume": "log volume", "n_logs": "log volume",
                "n_error": "errors"}


SIG_RE = re.compile(r"([a-z_0-9]+) (-?[\d.]+(?:e[+-]?\d+)?) vs baseline (-?[\d.]+(?:e[+-]?\d+)?)(?: \(z (-?[\d.]+)\))?")


def nice_signal(text) -> str:
    """'p95_latency_ms 3.165e+04 vs baseline 2.106e+04 (z 10.1)' -> 'latency p95 31.6 s vs 21.1 s normal (z 10.1)'."""
    def repl(m: re.Match) -> str:
        metric = m.group(1)
        z = f" (z {m.group(4)})" if m.group(4) else ""
        return (f"{METRIC_LABEL.get(metric, metric)} {fmt_metric(metric, float(m.group(2)))} vs "
                f"{fmt_metric(metric, float(m.group(3)))} normal{z}")
    return SIG_RE.sub(repl, str(text or ""))


def eta_text(p: dict, with_confidence: bool = True) -> str:
    """Time to the alarm level. The upper bound is missing when the trend is too uncertain to cap it."""
    lo, hi = p.get("eta_minutes_low"), p.get("eta_minutes_high")
    if lo is None:
        return "no rising trend"
    if lo == 0 and hi in (0, None):
        return "already above its alarm level"
    rng = f"{lo:.0f}–{hi:.0f} min" if hi is not None else f"{lo:.0f}+ min"
    conf = f" ({p.get('eta_confidence')} confidence)" if with_confidence and p.get("eta_confidence") else ""
    return f"{rng} to threshold{conf}"


def input_label(path) -> str:
    p = str(path or "").replace("\\", "/").rstrip("/")
    if p.endswith("live/snapshot"):
        return "live stream (logs received over the API)"
    return Path(p).name or p


def ts(v) -> str:
    if v is None or (isinstance(v, float) and v != v):
        return "–"
    t = pd.Timestamp(v)
    return t.strftime("%Y-%m-%d %H:%M:%S")


def duration(a, b) -> str:
    s = max(0, int((pd.Timestamp(b) - pd.Timestamp(a)).total_seconds()))
    if s >= 3600:
        return f"{s // 3600} h {s % 3600 // 60} min"
    return f"{s // 60} min {s % 60} s" if s >= 60 else f"{s} s"


# ---------------------------------------------------------------- badges and chips
def badge(role: str, label: str | None = None) -> str:
    color, ic, default = theme.STATUS[role]
    return (f'<span class="lp-badge" style="background:{color}" role="status">{theme.icon(ic, 13)}'
            f'{html.escape(label or default)}</span>')


def risk_badge(risk: str, extra: str = "") -> str:
    role, label = theme.RISK.get(risk, ("warning", str(risk)))
    return badge(role, label + extra)


def severity_badge(sev: str | None) -> str:
    role, label = theme.SEVERITY.get(sev or "low", ("warning", "Minor"))
    return badge(role, label)


def chip(text: str, new: bool = False) -> str:
    return f'<span class="lp-chip{" lp-chip-new" if new else ""}">{html.escape(str(text))}</span>'


def source_badge(source: str | None) -> str:
    """LLM text that passed the Verifier is 'grounded'; everything else says plainly that rules wrote it."""
    if source == "llm":
        return chip("grounded ✓ · LLM text checked by the Verifier")
    return chip("rules text (LLM off or fallback)")


def sev_text(sev: str | None) -> str:
    role, label = theme.SEVERITY.get(sev or "low", ("warning", "Minor"))
    return f"{theme.SYMBOL[role]} {label}"


def risk_text(risk: str) -> str:
    role, label = theme.RISK.get(risk, ("warning", risk))
    return f"{theme.SYMBOL[role]} {label}"


# ---------------------------------------------------------------- tiles, sparkline, meter
def sparkline(values: list[float], color: str | None = None, w: int = 140, h: int = 28) -> str:
    vals = [float(v) for v in values if v is not None and v == v]
    if len(vals) < 2:
        return ""
    lo, hi = min(vals), max(vals)
    span = (hi - lo) or 1.0
    pts = " ".join(f"{i * (w - 2) / (len(vals) - 1) + 1:.1f},{h - 2 - (v - lo) / span * (h - 4):.1f}"
                   for i, v in enumerate(vals))
    c = color or theme.tokens()["accent"]
    return (f'<svg width="{w}" height="{h}" viewBox="0 0 {w} {h}" aria-hidden="true"><polyline points="{pts}" '
            f'fill="none" stroke="{c}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/></svg>')


def stat_tile(label: str, value: str, sub: str = "", delta: str = "", good: bool | None = None, spark: str = "",
              help_text: str = "", text_value: bool = False) -> str:
    """text_value=True for a name instead of a number (smaller, never wraps mid-word)."""
    cls = "" if good is None else ("lp-delta-good" if good else "lp-delta-bad")
    tip = f' title="{html.escape(help_text)}"' if help_text else ""
    vstyle = (' style="font-size:1.3em;white-space:normal;overflow:visible;word-break:keep-all;overflow-wrap:normal"'
              if text_value else "")
    return (f'<div class="lp-card lp-tile"{tip}><div class="lp-label">{html.escape(label)}</div>'
            f'<div class="lp-value"{vstyle}>{value}</div>'
            + (f'<div class="lp-sub {cls}">{delta}</div>' if delta else "")
            + (f'<div class="lp-sub">{sub}</div>' if sub else "")
            + (f'<div class="lp-spark">{spark}</div>' if spark else "") + "</div>")


def tile_grid(tiles: list[str]) -> str:
    """Tiles side by side with equal heights and even gaps; wraps on narrow screens."""
    return f'<div class="lp-grid n{len(tiles)}">' + "".join(tiles) + "</div>"


def meter(value: float, role: str) -> str:
    color = theme.STATUS[role][0]
    pct = max(0.0, min(100.0, float(value or 0)))
    return f'<div class="lp-meter" aria-label="score {pct:.0f} of 100"><div style="width:{pct:.0f}%;background:{color}"></div></div>'


def page_header(title: str, subtitle: str = "") -> None:
    """Every page starts the same way: the title, then one muted line saying what the page is for."""
    st.title(title)
    if subtitle:
        md(f'<div class="lp-subhead">{subtitle}</div>')


def card(key: str, height: int | None = None):
    """A bordered container painted with the card surface, so charts and tables sit in it seamlessly."""
    return st.container(border=True, key=f"card_{key}", height=height if height else "content")


def split(left: str, right: str, ratio: str = "3fr 2fr") -> str:
    """Two HTML cards side by side with equal heights (one column on narrow screens)."""
    return f'<div class="lp-split" style="grid-template-columns:{ratio}">{left}{right}</div>'


def note(text: str, where=None) -> None:
    """One plain-English line under a chart: what the reader should take from it (idea from Parit's web app)."""
    (where or st).markdown(f'<div class="lp-note"><b>What this tells us:</b> {html.escape(text)}</div>',
                           unsafe_allow_html=True)


def empty(msg: str) -> None:
    md(f'<div class="lp-card lp-muted">{html.escape(msg)}</div>')


# ---------------------------------------------------------------- log line viewer
def _highlight(text: str) -> str:
    out, last = [], 0
    for m in VAR_RE.finditer(text):
        out.append(html.escape(text[last:m.start()]))
        out.append(f'<span class="var">{html.escape(m.group(0))}</span>')
        last = m.end()
    out.append(html.escape(text[last:]))
    return "".join(out)


def template_html(tpl: str) -> str:
    """Template text with its placeholders (<*>, <NUM>, ...) highlighted."""
    parts = re.split(r"(<[^<>\s]{1,12}>)", str(tpl))
    return '<span class="lp-mono lp-tpl">' + "".join(
        f'<span class="var">{html.escape(p)}</span>' if re.fullmatch(r"<[^<>\s]{1,12}>", p) else html.escape(p)
        for p in parts) + "</span>"


def log_viewer(rows: list[dict], focus: set | None = None, key: str = "") -> None:
    """Monospace lines with a file:line gutter, the level as a text tag, variables highlighted, never truncated."""
    if not rows:
        empty("No log lines for this item.")
        return
    focus = focus or set()
    body = []
    for r in rows:
        lvl = (r.get("level") or "").upper() + ("*" if r.get("guessed") else "")
        cls = "row focus" if (r.get("file"), r.get("line")) in focus else "row"
        body.append(f'<div class="{cls}"><span class="gut">{html.escape(str(r.get("file")))}:{r.get("line")}</span>'
                    f'<span class="lvl">{html.escape(lvl)}</span><span class="txt">{_highlight(str(r.get("text")))}</span></div>')
    md('<div class="lp-log" role="log">' + "".join(body) + "</div>")
    if any(r.get("guessed") for r in rows):
        st.caption("* level guessed from words (the line had no level field); guessed levels never vote")
    with st.expander("Plain text (copy)"):
        st.code("\n".join(f"{r.get('file')}:{r.get('line')}  {r.get('text')}" for r in rows), language=None,
                wrap_lines=True)


# ---------------------------------------------------------------- Evidence drawer
def _what_is_different(service, t0, t1, rid: str) -> None:
    run = data.run_row(rid)
    b0, b1 = run.get("baseline_start"), run.get("baseline_end")
    if not b0 or not b1:
        empty("No baseline period in this run, so there is nothing to compare against.")
        return
    t = theme.tokens()
    for field, label in (("template_id", "message type"), ("level", "level"), ("host", "host")):
        df = data.field_shares(service, t0, t1, b0, b1, field)
        if df.empty or (field == "host" and set(df["v"]) <= {"None", "nan"}):
            continue
        fig = go.Figure()
        fig.add_bar(y=df["v"], x=df["baseline %"], name="baseline period", orientation="h",
                    marker=dict(color=t["series"][0], line=dict(color=t["surface"], width=2)),
                    hovertemplate="%{y}: %{x:.1f} % of baseline lines<extra></extra>")
        fig.add_bar(y=df["v"], x=df["selection %"], name="this window", orientation="h",
                    marker=dict(color=t["series"][1], line=dict(color=t["surface"], width=2)),
                    hovertemplate="%{y}: %{x:.1f} % of lines in this window<extra></extra>")
        theme.plotly_layout(fig, height=90 + 26 * len(df), title=f"By {label}: biggest differences first",
                            unified=False)
        fig.update_layout(barmode="group", bargap=0.25, bargroupgap=0.1)
        fig.update_yaxes(autorange="reversed", showgrid=False)
        fig.update_xaxes(title="% of lines", showgrid=True, gridcolor=t["grid"])
        st.plotly_chart(fig, width="stretch", theme=None, config={"displaylogo": False})
        if field == "template_id":
            tpl = data.templates(rid)
            texts = dict(zip(tpl["template_id"], tpl["template"])) if not tpl.empty else {}
            md("".join(f'<div class="lp-muted"><b>{html.escape(v)}</b> {template_html(texts.get(v, ""))}</div>'
                       for v in df["v"].head(5)))


def _detector_bars(a: dict, rid: str) -> None:
    """How unusual this anomaly looked to each detector: its score as a percentile of the same detector's scores in
    every window of that service (scores differ in scale, percentiles don't). Filled = the detector voted."""
    votes = a.get("votes") or {}
    ws = data.window_scores(rid)
    if a.get("scope") != "window" or ws.empty:
        return
    sw = ws[ws["service"] == a["service"]]
    if len(sw) < 5:
        return
    t = theme.tokens()
    rows = []
    for d in ("D1", "D2", "D3", "D4"):
        v = votes.get(d) or {}
        col = sw[f"{d.lower()}_score"].astype(float)
        score = float(v.get("score") or 0.0)
        pct = 100.0 * float((col < score).mean() + 0.5 * (col == score).mean()) if score > 0 else 0.0
        rows.append((f"{d} {theme.DETECTORS.get(d, '')}", pct, bool(v.get("fired")), score))
    fig = go.Figure(go.Bar(
        y=[r[0] for r in rows], x=[r[1] for r in rows], orientation="h",
        marker=dict(color=[t["accent"] if r[2] else t["axis"] for r in rows]),
        text=[f"{r[1]:.0f}th pct · {'voted' if r[2] else 'no vote'}" for r in rows], textposition="auto",
        customdata=[r[3] for r in rows], hovertemplate="%{y}: raw score %{customdata:.3g}<extra></extra>"))
    theme.plotly_layout(fig, height=190, title="How unusual each detector found it", unified=False)
    fig.update_xaxes(range=[0, 100], ticksuffix="", title_text="percentile among this service's windows")
    fig.update_yaxes(autorange="reversed", showgrid=False)
    st.plotly_chart(fig, width="stretch", theme=None, config={"displaylogo": False})
    n = sum(r[2] for r in rows)
    note(f"{n} of 4 window detectors voted; a bar near 100 means this window was among the most unusual this "
         f"service had for that detector, even if it did not cross the detector's own alarm level.")


@st.dialog("Evidence", width="large", position="right")
def evidence_drawer(kind: str, ident: str) -> None:
    rid = data.run_id()
    if not rid:
        st.write("No run.")
        return
    if kind == "anomaly":
        a = next((x for x in data.anomalies(rid) if x["anomaly_id"] == ident), None)
        if not a:
            st.write(f"{ident} is not in the latest run.")
            return
        md(f"### {html.escape(ident)} · {html.escape(a['service'])}")
        md(severity_badge(a.get("severity")) + " "
           + (chip("normal spike") if a.get("is_normal_spike") else chip("real anomaly"))
           + (" " + badge("warning", "needs human review") if a.get("needs_review") else ""))
        st.caption(f"{ts(a['window_start'])} → {ts(a.get('window_end'))} · {a.get('scope')}"
                   + (f" · session {a['session_id']}" if a.get("session_id") else ""))
        tabs = st.tabs(["Signals", "Log lines", "What's different", "Raw JSON"])
        with tabs[0]:
            sig = [s for s in (a.get("signals") or []) if isinstance(s, dict)]
            if sig:
                st.dataframe(pd.DataFrame([{"metric": METRIC_LABEL.get(s["metric"], s["metric"]),
                                            "observed": fmt_metric(s["metric"], s.get("observed")),
                                            "baseline": fmt_metric(s["metric"], s.get("baseline")),
                                            "z-score": s.get("z")} for s in sig]), hide_index=True, width="stretch")
            else:
                st.caption("No metric signal: this anomaly comes from message types (see the detector votes).")
            _detector_bars(a, rid)
            st.dataframe(pd.DataFrame([{"detector": f"{k} {theme.DETECTORS.get(k, '')}",
                                        "voted": "yes" if v.get("fired") else "no", "score": v.get("score"),
                                        "reason": v.get("reason") or ""} for k, v in (a.get("votes") or {}).items()]),
                         hide_index=True, width="stretch")
            if a.get("reason"):
                st.caption(a["reason"])
        with tabs[1]:
            refs = a.get("evidence_line_nos") or []
            rows = data.lines_with_level(refs, limit=10)
            if rows and st.toggle("Show 5 lines of context around the first line", key=f"ctx_{ident}"):
                rows = data.context_lines(rows[0]["file"], rows[0]["line"])
            log_viewer(rows, focus={(r["file"], r["line"]) for r in refs})
        with tabs[2]:
            _what_is_different(a["service"], a["window_start"], a.get("window_end"), rid)
        with tabs[3]:
            st.json(a, expanded=False)
    elif kind == "incident":
        i = next((x for x in data.incidents(rid) if x["incident_id"] == ident), None)
        if not i:
            st.write(f"{ident} is not in the latest run.")
            return
        md(f"### {html.escape(ident)} · {html.escape(i.get('title') or '')}")
        tl = i.get("timeline") or []
        tabs = st.tabs(["Signals", "Log lines", "What's different", "Raw JSON"])
        with tabs[0]:
            st.dataframe(pd.DataFrame([{"anomaly": e["anomaly_id"], "service": e["service"], "time": ts(e["ts"]),
                                        "signal": nice_signal(e.get("signal"))} for e in tl]), hide_index=True, width="stretch")
        with tabs[1]:
            refs = [{"file": e["first_line"]["file"], "line": e["first_line"]["line"]} for e in tl if e.get("first_line")]
            log_viewer(data.lines_with_level(refs, limit=12), focus={(r["file"], r["line"]) for r in refs})
        with tabs[2]:
            _what_is_different(i.get("root_cause_candidate"), i["start_ts"], i["end_ts"], rid)
        with tabs[3]:
            st.json(i, expanded=False)
    elif kind == "prediction":
        p = next((x for x in data.predictions(rid) if x["prediction_id"] == ident), None)
        if not p:
            st.write(f"{ident} is not in the latest run.")
            return
        d = p.get("drivers") or {}
        md(f"### {html.escape(ident)} · {html.escape(p['service'])}")
        md(risk_badge(p["risk"], f" · {p['risk_score']:.0f}"))
        tabs = st.tabs(["Signals", "Log lines", "Raw JSON"])
        with tabs[0]:
            st.dataframe(pd.DataFrame(d.get("factors") or []), hide_index=True, width="stretch")
            if d.get("trends"):
                st.dataframe(pd.DataFrame(d["trends"]), hide_index=True, width="stretch")
        with tabs[1]:
            refs = []
            for aid in p.get("evidence_ids") or []:
                a = next((x for x in data.anomalies(rid) if x["anomaly_id"] == aid), None)
                if a:
                    refs += (a.get("evidence_line_nos") or [])[:3]
            log_viewer(data.lines_with_level(refs, limit=12))
        with tabs[2]:
            st.json(p, expanded=False)
    elif kind == "line":
        file, _, line = ident.rpartition(":")
        md(f"### {html.escape(file)}:{html.escape(line)}")
        log_viewer(data.context_lines(file, int(line)), focus={(file, int(line))})


def open_evidence(kind: str, ident: str) -> None:
    evidence_drawer(kind, ident)


# ---------------------------------------------------------------- tables
def row_height() -> int:
    return 48 if theme.projector() else 40


# ---------------------------------------------------------------- agent pipeline
STAGES = [("ingest", "Ingest"), ("log_analysis", "Log Analysis"), ("correlation", "Correlation"),
          ("prediction", "Prediction"), ("advisor", "Advisor")]


def pipeline_state(events: list[dict]) -> list[dict]:
    """Per stage: status, seconds, LLM calls, tokens, rows in -> rows out, outputs (from the run trace)."""
    out = []
    tok = {}
    for e in events:
        if e.get("event") == "llm_call":
            a = e.get("agent")
            tok[a] = tok.get(a, 0) + int(e.get("input_tokens") or 0) + int(e.get("output_tokens") or 0)
    for key, label in STAGES:
        if key == "ingest":
            ev = [e for e in events if e.get("event") == "tool" and e.get("tool") == "ingest"]
            la_started = any(e.get("agent") == "log_analysis" and e.get("event") == "start" for e in events)
            o = (ev[0].get("outputs") or {}) if ev else {}
            status = "done" if ev else ("running" if la_started else "pending")
            out.append({"key": key, "label": label, "status": status,
                        "seconds": round(float(ev[0].get("duration_ms") or 0) / 1000, 1) if ev else None,
                        "llm": 0, "tokens": 0, "rows": f"files → {o.get('events', '–'):,} events"
                        if isinstance(o.get("events"), int) else "files → events", "outputs": o})
            continue
        starts = [e for e in events if e.get("agent") == key and e.get("event") == "start"]
        ends = [e for e in events if e.get("agent") == key and e.get("event") == "end"]
        if key == "correlation":  # include the zoom loop's second pass
            pass
        failed = any("error" in (e.get("outputs") or {}) for e in ends)
        status = "failed" if failed else ("done" if ends and len(ends) >= len(starts) else
                                          ("running" if starts else "pending"))
        if key == "log_analysis" and status == "running" and out and out[0]["status"] != "done":
            status = "pending"  # ingest is Log Analysis's first tool: show one running step at a time
        o = (ends[-1].get("outputs") or {}) if ends else {}
        rows = {"log_analysis": f"events → {o.get('n_anomalies', '–')} anomalies",
                "correlation": f"anomalies → {o.get('n_incidents', '–')} incidents",
                "prediction": f"incidents → {o.get('n_predictions', '–')} predictions",
                "advisor": "facts → 2 briefing answers"}.get(key, "")
        out.append({"key": key, "label": label, "status": status,
                    "seconds": round(sum(float(e.get("duration_ms") or 0) for e in ends) / 1000, 1) if ends else None,
                    "llm": sum(int(e.get("llm_calls") or 0) for e in ends), "tokens": tok.get(key, 0),
                    "rows": rows, "outputs": o, "passes": len(ends)})
    return out


STATUS_STAGE = {"pending": ("clock", "pending", None), "running": ("play", "running", "warning"),
                "done": ("check", "done", "good"), "failed": ("x", "failed", "critical")}


def pipeline_html(stages: list[dict], zoomed: bool = False) -> str:
    t = theme.tokens()
    cells = []
    for i, s in enumerate(stages):
        ic, label, role = STATUS_STAGE[s["status"]]
        color = theme.STATUS[role][0] if role else t["ink2"]
        stat = (f'<span class="lp-badge" style="background:{color}">{theme.icon(ic, 13)}{label}</span>' if role else
                f'<span class="lp-chip">{theme.icon(ic, 12)} {label}</span>')
        extra = f" · {s['passes']} passes (zoom loop)" if s.get("passes", 1) and s.get("passes", 1) > 1 else ""
        stats = ("waiting for the previous step" if s["status"] == "pending" else
                 f'{s["seconds"] if s["seconds"] is not None else "…"} s · {s["llm"]} LLM calls · {s["tokens"]:,} tokens')
        cells.append(f'<div class="lp-card stage lp-node"><div><b>{html.escape(s["label"])}</b></div><div>{stat}</div>'
                     f'<div class="lp-muted">{stats}</div><div class="lp-muted">{html.escape(s["rows"])}{extra}</div></div>')
        if i < len(stages) - 1:
            cells.append(f'<div class="link">{"⇄" if (s["key"] == "correlation" and zoomed) else "→"}</div>')
    return '<div class="lp-pipe">' + "".join(cells) + "</div>"
