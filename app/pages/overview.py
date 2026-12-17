"""Overview (docs/UI-PROMPT.md §3.1): in 5 seconds, is anything wrong, where, how bad, how soon and why."""
from __future__ import annotations

import html

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from ui import components as ui
from ui import data, runner, theme

ss = st.session_state
rid = data.run_id()
ui.page_header("Overview", "Is anything wrong, where, how bad, how soon, and why: the whole run on one screen.")
if not rid:
    ui.empty("No analysed run yet. Pick a dataset in the top bar and press Run pipeline, or send logs to the live API.")
    st.stop()

t = theme.tokens()
run = data.run_row(rid)
anoms = [a for a in data.anomalies(rid) if data.keep_anomaly(a, rid)]
real = [a for a in anoms if not a.get("is_normal_spike")]
incs = [i for i in data.incidents(rid) if data.keep_incident(i, rid)]
preds = [p for p in data.predictions(rid) if data.keep_prediction(p, rid)]
w = data.scoped_windows(rid)
order = data.services(rid)

# ---------------------------------------------------------------- demo mode
head = st.columns([6, 2], vertical_alignment="center")
head[0].caption(f"Run {rid} · {ui.input_label(run.get('input_path'))} · finished {ui.ts(run.get('finished_at'))}")
if head[1].container(horizontal=True, horizontal_alignment="right").button(
        "Demo mode", icon=":material/slideshow:", help="Loads the known failure scenario and walks the demo path"):
    known = dict(data.datasets()).get("OpenStack full (known failure)")
    if known and str(run.get("input_path")) != known and not ss.get("job"):
        ss["job"] = runner.start(known)
    ss["demo_step"] = 0
    st.rerun()

# ---------------------------------------------------------------- KPI row
by_sev = {s: sum(1 for a in real if a.get("severity") == s) for s in ("high", "medium", "low")}
vol = w.groupby("window_start")["n_logs"].sum() if not w.empty else pd.Series(dtype=float)
per_win = pd.Series([pd.Timestamp(a["window_start"]).floor(f"{int(run.get('window_s') or 600)}s") for a in real]
                    ).value_counts().sort_index() if real else pd.Series(dtype=float)
base_w = data.windows(rid)
base_w = base_w[base_w["in_baseline"]] if not base_w.empty else base_w
err_now = float(w["n_error"].sum()) / max(1.0, float(w["n_logs"].sum())) if not w.empty else None
err_base = float(base_w["n_error"].sum()) / max(1.0, float(base_w["n_logs"].sum())) if not base_w.empty else None
top = max(preds, key=lambda p: p["risk_score"]) if preds else None

kpis = [
    ui.stat_tile("Lines analysed", f"{int(run.get('n_lines') or 0):,}",
                 sub=f"parse rate {100 * float(run.get('parse_rate') or 0):.1f} %", spark=ui.sparkline(vol.tolist())),
    ui.stat_tile("Services", f"{len(order)}", sub=html.escape(", ".join(order[:3]) + (" …" if len(order) > 3 else ""))),
    ui.stat_tile("Anomalies", f"{len(real)}",
                 sub=f"{by_sev['high']} critical · {by_sev['medium']} major · {by_sev['low']} minor",
                 spark=ui.sparkline(per_win.tolist(), theme.STATUS["critical"][0])),
    ui.stat_tile("Active incidents", f"{len(incs)}", sub=f"{sum(1 for i in incs if i.get('needs_review'))} need human review"),
]
if top:
    role, label = theme.RISK[top["risk"]]
    eta = ui.eta_text(top, with_confidence=False)
    kpis.append(ui.stat_tile("Highest risk", html.escape(top["service"]), sub=f"{ui.badge(role, label)}<br>{eta}",
                             text_value=True,
                             help_text=f"{top['prediction_id']}, as of {(top.get('drivers') or {}).get('as_of')}"))
else:
    kpis.append(ui.stat_tile("Highest risk", "–", sub="no prediction in this range"))
if err_now is not None and err_base is not None:
    d = 100 * (err_now - err_base)
    kpis.append(ui.stat_tile("Error rate", f"{100 * err_now:.2f} %",
                             delta=f"{'▲' if d > 0 else '▼'} {abs(d):.2f} pts vs baseline {100 * err_base:.2f} %",
                             good=d <= 0, help_text="errors / lines in the scope vs the normal period"))
ui.md(ui.tile_grid(kpis))
CARD_H = 228 if theme.projector() else 178
RISK_H = 330 if theme.projector() else 262

# ---------------------------------------------------------------- service health grid
st.subheader("Service health")
end_pred = {}
for p in preds:
    if p["service"] not in end_pred or p["risk_score"] > end_pred[p["service"]]["risk_score"]:
        end_pred[p["service"]] = p
tiles = []
for s in (data.svc_filter() or order):
    sa = [a for a in real if a["service"] == s]
    roles = [theme.SEVERITY[a.get("severity") or "low"][0] for a in sa]
    p = end_pred.get(s)
    if p:
        roles.append(theme.RISK[p["risk"]][0])
    worst = max(roles, key=lambda r: theme.RANK[r]) if roles else "good"
    tiles.append((theme.RANK[worst], s, worst, sa, p))
tiles.sort(key=lambda x: (-x[0], x[1]))
grid = st.columns(len(tiles) if 1 <= len(tiles) <= 5 else 4)  # up to 5 services on one row, no orphan card
for k, (_, s, worst, sa, p) in enumerate(tiles[:16]):
    sw = w[w["service"] == s].sort_values("window_start") if not w.empty else w
    p95 = sw["p95_latency_ms"].dropna() if not sw.empty else pd.Series(dtype=float)
    with grid[k % len(grid)]:
      with ui.card(f"svc_{k}", height=CARD_H):
        ui.md(f'<div style="display:flex;justify-content:space-between;align-items:center;gap:8px">'
              f'<b><span style="color:{data.color_of(s, rid)}">■</span> {html.escape(s)}</b>'
              f'{ui.badge(worst, theme.STATUS[worst][2])}</div>')
        ui.md('<div class="lp-muted">error rate</div>'
              + ui.sparkline((sw["error_rate"].fillna(0) * 100).tolist() if not sw.empty else [], data.color_of(s, rid), w=220))
        facts = f"{len(sa)} open anomal{'y' if len(sa) == 1 else 'ies'}"
        if len(p95):
            facts += f" · latency p95 {ui.fmt_metric('p95_latency_ms', p95.iloc[-1])} (peak {ui.fmt_metric('p95_latency_ms', p95.max())})"
        if p:
            facts += f" · {theme.RISK[p['risk']][1]} {p['risk_score']:.0f}"
        ui.md(f'<div class="lp-muted">{facts}</div>')
        if st.button("Open anomalies", key=f"svc_{s}", icon=":material/arrow_forward:", type="tertiary"):
            ss["pending_svc"] = [s]
            st.switch_page("pages/anomalies.py")

# ---------------------------------------------------------------- top risks now
st.subheader("Top risks now")
risky = sorted([p for p in preds if p["risk"] in ("H", "M")], key=lambda p: -p["risk_score"])[:3]
if not risky:
    ui.empty("No High or Medium risk in this range. The baseline looks normal.")
else:
    rc = st.columns(3)
    for k, p in enumerate(risky):
        d = p.get("drivers") or {}
        f0 = (d.get("factors") or [{}])[0]
        act = (p.get("actions") or [{}])[0]
        eta = ui.eta_text(p)
        score_badge = ui.risk_badge(p["risk"], f" · {p['risk_score']:.0f}")
        with rc[k].container(border=True, height=RISK_H):
            ui.md(f"<b>{html.escape(p['service'])}</b> · {p['prediction_id']}<br>{score_badge}"
                  f"<div class='lp-muted'>as of {html.escape(str(d.get('as_of')))} ({html.escape(str(d.get('label')))}) · {eta}</div>"
                  f"<div style='margin-top:6px'><b>Why:</b> {html.escape(str(f0.get('detail') or f0.get('factor') or '–'))}</div>"
                  f"<div><b>Next:</b> {html.escape(str(act.get('action') or '–'))} "
                  f"<span class='lp-muted'>(confidence {act.get('confidence', '–')}, recommendation: a human approves)</span></div>")
            b = st.columns(2)
            if b[0].button("Predictions", key=f"risk_{p['prediction_id']}", icon=":material/arrow_forward:", type="tertiary"):
                st.switch_page("pages/predictions.py")
            if b[1].button("Evidence", key=f"ev_{p['prediction_id']}", icon=":material/description:", type="tertiary"):
                ui.open_evidence("prediction", p["prediction_id"])

# ---------------------------------------------------------------- risk and severity by service (idea from Parit's repo)
svcs_rs = sorted({p["service"] for p in preds} | {a["service"] for a in real})
if svcs_rs:
    st.subheader("Where the risk sits")
    cols_rs = st.columns(2, gap="medium")
    for col, kind in zip(cols_rs, ("pred", "anom")):
        fig = go.Figure()
        if kind == "pred":
            levels = [("H", "critical", "High"), ("M", "warning", "Medium"), ("L", "good", "Low")]
            for code, role, lab in levels:
                ys = [sum(1 for p in preds if p["service"] == s and p["risk"] == code) for s in svcs_rs]
                if any(ys):
                    fig.add_bar(y=svcs_rs, x=ys, orientation="h", name=f"{theme.SYMBOL[role]} {lab}",
                                marker=dict(color=theme.STATUS[role][0], line=dict(color=t["surface"], width=1)),
                                hovertemplate="%{y}: %{x} " + lab + " prediction(s)<extra></extra>")
            title = "Predictions by service and risk level"
        else:
            for sev in ("high", "medium", "low"):
                role, lab = theme.SEVERITY[sev]
                ys = [sum(1 for a in real if a["service"] == s and a.get("severity") == sev) for s in svcs_rs]
                if any(ys):
                    fig.add_bar(y=svcs_rs, x=ys, orientation="h", name=f"{theme.SYMBOL[role]} {lab}",
                                marker=dict(color=theme.STATUS[role][0], line=dict(color=t["surface"], width=1)),
                                hovertemplate="%{y}: %{x} " + lab + " anomal(ies)<extra></extra>")
            title = "Anomalies by service and severity"
        theme.plotly_layout(fig, height=150 + 34 * len(svcs_rs), title=title, unified=False)
        fig.update_layout(barmode="stack", legend=dict(y=-0.25, yanchor="top"))
        fig.update_yaxes(autorange="reversed", showgrid=False, type="category")
        fig.update_xaxes(dtick=1 if max([1] + [len(preds), len(real)]) <= 12 else None, title_text="count")
        with col, ui.card(f"rs_{kind}"):
            st.plotly_chart(fig, width="stretch", theme=None, config={"displaylogo": False})
            if kind == "pred":
                hm = sorted({p["service"] for p in preds if p["risk"] in ("H", "M")})
                ui.note((f"{', '.join(hm)} had a High or Medium rating at some point (one rating per service at the end "
                         "of the logs, one after each incident)." if hm else
                         "No service reached Medium or High risk at any rated moment.") + " "
                        "Counts are ratings, not failures.")
            else:
                top_s = max(svcs_rs, key=lambda s: sum(1 for a in real if a["service"] == s))
                n_top = sum(1 for a in real if a["service"] == top_s)
                ui.note(f"{top_s} has {n_top} of the {len(real)} anomalies in this range"
                        + (", so that is where to look first." if len(real) and n_top / max(1, len(real)) >= 0.5
                           else "; anomalies are spread across services."))

# ---------------------------------------------------------------- anomaly timeline strip (brush = time range)
st.subheader("Timeline")
st.caption("Log volume per window with anomalies. Drag across the chart to set the time range for every page.")
if w.empty:
    ui.empty("No windows in this range.")
else:
    tot = w.groupby("window_start", as_index=False)["n_logs"].sum()
    fig = go.Figure()
    fig.add_scatter(x=tot["window_start"], y=tot["n_logs"], mode="lines", name="log volume",
                    line=dict(color=t["ink2"], width=2), hovertemplate="%{y:,} lines<extra>volume</extra>")
    sym = {"critical": "octagon", "serious": "triangle-up", "warning": "diamond"}
    for sev in ("high", "medium", "low"):
        pts = [a for a in real if a.get("severity") == sev]
        if not pts:
            continue
        role, label = theme.SEVERITY[sev]
        ys = []
        for a in pts:
            m = tot[tot["window_start"] <= pd.Timestamp(a["window_start"])].tail(1)
            ys.append(float(m["n_logs"].iloc[0]) if not m.empty else 0.0)
        fig.add_scatter(x=[a["window_start"] for a in pts], y=ys, mode="markers", name=f"{label} anomaly",
                        marker=dict(symbol=sym[role], size=11, color=theme.STATUS[role][0],
                                    line=dict(color=t["surface"], width=2)),
                        customdata=[[a["anomaly_id"], a["service"]] for a in pts],
                        hovertemplate="%{customdata[0]} · %{customdata[1]}<extra>" + label + "</extra>")
    theme.plotly_layout(fig, height=190)
    fig.update_layout(dragmode="select", selectdirection="h")
    ev = st.plotly_chart(fig, width="stretch", theme=None, on_select="rerun", selection_mode="box",
                         key="overview_strip", config={"displaylogo": False})
    box = (ev.selection.get("box") if ev and getattr(ev, "selection", None) else None) or []
    if box and box[0].get("x"):
        x0, x1 = sorted(pd.Timestamp(v) for v in box[0]["x"][:2])
        if (x1 - x0).total_seconds() > 1:
            ss["brush_range"] = (x0.to_pydatetime(), x1.to_pydatetime())
            st.rerun()
    if not theme.projector():
        with st.expander("Table view"):
            st.dataframe(tot.rename(columns={"window_start": "window", "n_logs": "lines"}), hide_index=True,
                         width="stretch", row_height=ui.row_height())
