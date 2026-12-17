"""Predictions (docs/UI-PROMPT.md §3.5, Day 2): risk per service, the forecast with its widening band, why, and
what next with Approve / Dismiss (recorded with a timestamp; nothing is ever executed)."""
from __future__ import annotations

import html
import json
from datetime import datetime

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from logpulse.settings import load_settings
from ui import components as ui
from ui import data, theme

ss = st.session_state
rid = data.run_id()
ui.page_header("Predictions", "Which service is heading for trouble, how soon, why, and what to do about it. "
               "Approving only records your decision.")
if not rid:
    ui.empty("No analysed run yet. Pick a dataset in the top bar and press Run pipeline.")
    st.stop()

t = theme.tokens()
preds = sorted([p for p in data.predictions(rid) if data.keep_prediction(p, rid)], key=lambda p: -p["risk_score"])
if not preds:
    ui.empty("No predictions in this range.")
    st.stop()


def eta_text(p: dict) -> str:
    return ui.eta_text(p)


# ---------------------------------------------------------------- risk cards per service
best: dict[str, dict] = {}
for p in preds:
    if p["service"] not in best or p["risk_score"] > best[p["service"]]["risk_score"]:
        best[p["service"]] = p
cards = sorted(best.values(), key=lambda p: -p["risk_score"])
cc = st.columns(min(4, len(cards)))
for k, p in enumerate(cards[:8]):
    role = theme.RISK[p["risk"]][0]
    d = p.get("drivers") or {}
    with cc[k % len(cc)], ui.card(f"pc_{k}", height=250 if theme.projector() else 204):
        ui.md(f"<b><span style='color:{data.color_of(p['service'], rid)}'>■</span> {html.escape(p['service'])}</b> "
              f"<span class='lp-muted'>{p['prediction_id']}</span><br>{ui.risk_badge(p['risk'])}"
              f"<div style='display:flex;justify-content:space-between'><span class='lp-muted'>risk score</span>"
              f"<b>{p['risk_score']:.0f} / 100</b></div>{ui.meter(p['risk_score'], role)}"
              f"<div class='lp-muted'>{html.escape(eta_text(p))}<br>as of {html.escape(str(d.get('as_of')))} "
              f"({html.escape(str(d.get('label')))})</div>")
        if st.button("Details", key=f"pc_{p['prediction_id']}", type="tertiary", icon=":material/arrow_downward:"):
            ss["pred_pick"] = p["prediction_id"]

# ---------------------------------------------------------------- one prediction in detail
ids = [p["prediction_id"] for p in preds]
ss.setdefault("pred_pick", ids[0])
if ss["pred_pick"] not in ids:
    ss["pred_pick"] = ids[0]
label = {p["prediction_id"]: f"{p['prediction_id']} · {p['service']} · {theme.RISK[p['risk']][1]} "
                             f"{p['risk_score']:.0f} · {(p.get('drivers') or {}).get('label')}" for p in preds}
pid = st.selectbox("Prediction", ids, format_func=label.get, key="pred_pick")
p = next(x for x in preds if x["prediction_id"] == pid)
d = p.get("drivers") or {}
head = st.columns([5, 1.3], vertical_alignment="center")
pats = " ".join(ui.chip(x) for x in d.get("risk_patterns") or [])
score_badge = ui.risk_badge(p["risk"], " · " + format(p["risk_score"], ".0f"))
head[0].markdown(f"{score_badge} <b>{html.escape(p['service'])}</b> · as of {html.escape(str(d.get('as_of')))} · "
                 f"{html.escape(eta_text(p))} {pats}"
                 + (" " + ui.badge("warning", "needs human review") if p.get("needs_review") else ""),
                 unsafe_allow_html=True)
if head[1].container(horizontal=True, horizontal_alignment="right").button(
        "Evidence", icon=":material/description:", key="pred_ev"):
    ui.open_evidence("prediction", pid)

# ---------------------------------------------------------------- risk breakdown: the 7 parts add up to the score
PARTS = ["recent anomalies", "persistence", "trend", "recurrence", "critical", "blast radius", "precursors"]
facs_by = {f.get("factor"): f for f in d.get("factors") or []}
rcfg = load_settings().get("risk") or {}
wts = {k.replace("_", " "): float(v.get("weight", 0)) for k, v in (rcfg.get("weights") or {}).items()}
bfig = go.Figure()
for k, name in enumerate(PARTS):
    f = facs_by.get(name)
    pts = float(f.get("points") or 0) if f else 0.0
    if pts <= 0:
        continue
    bfig.add_bar(y=["score"], x=[pts], orientation="h", name=f"{name} {pts:.1f}/{wts.get(name, 0):g}",
                 marker=dict(color=t["series"][k], line=dict(color=t["surface"], width=2)),
                 text=f"{name} {pts:.0f}" if pts >= 6 else "", textposition="inside", insidetextanchor="middle",
                 textfont=dict(color="#0b0b0b"), hovertemplate=f"{name}: %{{x:.1f}} of {wts.get(name, 0):g}"
                 + (f"<br>{html.escape(str(f.get('why') or ''))[:90]}" if f else "") + "<extra></extra>")
for cut, lab in ((float(rcfg.get("medium", 40)), "Medium"), (float(rcfg.get("high", 70)), "High")):
    bfig.add_vline(x=cut, line=dict(color=t["ink2"], width=1, dash="dot"), annotation_text=f"{lab} ≥ {cut:g}",
                   annotation_position="top", annotation_font=dict(color=t["ink2"], size=11))
theme.plotly_layout(bfig, height=150, title=f"Risk score {p['risk_score']:.1f} = the sum of its parts", unified=False)
bfig.update_layout(barmode="stack", showlegend=False, margin=dict(t=48, b=8))
bfig.update_xaxes(range=[0, 100], dtick=10)
bfig.update_yaxes(showticklabels=False, showgrid=False)
bcard = ui.card("risk_breakdown")
bcard.plotly_chart(bfig, width="stretch", theme=None, config={"displaylogo": False})
key_html = []
for k, name in enumerate(PARTS):
    f = facs_by.get(name)
    pts = float(f.get("points") or 0) if f else 0.0
    sw = t["series"][k] if pts > 0 else "transparent"
    key_html.append(f"<span class='lp-chip' style='{'' if pts > 0 else 'opacity:0.55'}'>"
                    f"<span style='display:inline-block;width:9px;height:9px;border-radius:2px;background:{sw};"
                    f"border:1px solid {t['axis']};margin-right:5px'></span>{html.escape(name)} "
                    f"<b>{pts:.1f}</b>/{wts.get(name, 0):g}</span>")
bcard.markdown("".join(key_html), unsafe_allow_html=True)
top_f = max(d.get("factors") or [{}], key=lambda f: float(f.get("points") or 0))
missing = [n for n in PARTS if n not in facs_by]
ui.note((f"{top_f.get('factor', 'nothing')} contributes most ({float(top_f.get('points') or 0):.1f} of "
         f"{wts.get(top_f.get('factor'), 0):g} possible). " if top_f.get("factor") else "No part is active. ")
        + (f"Not present: {', '.join(missing)}. " if missing else "")
        + f"Weights add up to 100 and are explained in config/settings.yaml; nothing is clipped.", bcard)

# forecast: actual (solid) + linear forecast (dashed) + widening band (slope ± 1 standard error) + threshold
trends = [x for x in (d.get("trends") or []) if isinstance(x, dict) and x.get("alarm") is not None]
st.subheader("Forecast")
if not trends:
    ui.empty("No rising trend for this service: nothing to extrapolate (the risk comes from the factors below).")
else:
    w = data.windows(rid)
    as_of = pd.Timestamp(d.get("as_of"))
    figs = st.columns(min(2, len(trends)))
    for k, tr in enumerate(trends[:2]):
        m = tr["metric"]
        sw = w[(w["service"] == p["service"]) & (w["window_start"] <= as_of)].sort_values("window_start").tail(36)
        slope, se, cur, alarm = float(tr["slope_per_h"]), float(tr.get("se") or 0), float(tr["current"]), float(tr["alarm"])
        horizon = max(1.0, min(12.0, 1.5 * float(tr.get("eta_high_h") or tr.get("eta_h") or 1.0)))
        hs = [horizon * i / 24 for i in range(25)]
        xs = [as_of + pd.Timedelta(hours=h) for h in hs]
        fig = go.Figure()
        fig.add_scatter(x=xs + xs[::-1], y=[cur + (slope + se) * h for h in hs] + [cur + (slope - se) * h for h in hs[::-1]],
                        fill="toself", fillcolor="rgba(51,140,237,0.14)" if t["mode"] == "dark" else "rgba(37,125,224,0.12)",
                        line=dict(width=0), hoverinfo="skip", name="forecast range (slope ± 1 s.e.)")
        fig.add_scatter(x=sw["window_start"], y=sw[m], mode="lines", name="actual",
                        line=dict(color=data.color_of(p["service"], rid), width=2), hovertemplate="%{y:,.4g}<extra>actual</extra>")
        fig.add_scatter(x=xs, y=[cur + slope * h for h in hs], mode="lines", name="forecast",
                        line=dict(color=data.color_of(p["service"], rid), width=2, dash="dash"),
                        hovertemplate="%{y:,.4g}<extra>forecast</extra>")
        fig.add_hline(y=alarm, line=dict(color=theme.STATUS["critical"][0], width=1.5, dash="dot"),
                      annotation_text="failure threshold", annotation_position="top left",
                      annotation_font=dict(color=t["ink2"], size=11))
        theme.plotly_layout(fig, height=290, title=f"{ui.METRIC_LABEL.get(m, m)} (R² {tr.get('r2')}, "
                                                    f"{tr.get('confidence', 'low')} confidence)")
        with figs[k], ui.card(f"fc_{k}"):
            st.plotly_chart(fig, width="stretch", theme=None, config={"displaylogo": False})

# ---------------------------------------------------------------- why and what next
left, right = st.columns([2, 3], gap="large")
with left:
    st.subheader("Why")
    facs = sorted(d.get("factors") or [], key=lambda f: -float(f.get("points") or 0))
    for f in facs[:3]:
        ui.md(f"<div class='lp-card' style='margin-bottom:8px'><b>+{float(f.get('points') or 0):.1f} points</b>"
              + (f" <span class='lp-muted'>of {float(f['weight']):g}</span>" if f.get("weight") else "") + " · "
              f"{html.escape(str(f.get('factor')))}<div class='lp-muted'>{html.escape(ui.nice_signal(f.get('detail')))}</div></div>")
    if len(facs) > 3:
        st.caption(f"{len(facs) - 3} smaller factor(s) in the evidence drawer.")
    if p.get("explanation"):
        with st.expander("Explanation", expanded=not theme.projector()):
            st.write(p["explanation"])
            ui.md(ui.source_badge(p.get("explanation_source")))
with right:
    st.subheader("What next")
    st.caption("Recommendation, human approval required: Approve only records your decision with a timestamp; "
               "LogPulse never executes anything.")
    decisions = data.approvals(rid)
    for k, a in enumerate(p.get("actions") or []):
        rec = decisions.get((pid, a["action"]))
        with ui.card(f"act_{k}"):
            row = st.columns([4, 1.5, 1.5], vertical_alignment="center")
            row[0].markdown(f"**{a['action']}**  \n<span class='lp-muted'>confidence {a.get('confidence')} · impact: "
                            f"{html.escape(str(a.get('impact')))} · recovery: {html.escape(str(a.get('recovery_time')))}"
                            + (f"<br>why: {html.escape(str(a['basis']))}" if a.get("basis") else "")
                            + (f"<br>risk of acting: {html.escape(str(a['risk_of_action']))}" if a.get("risk_of_action")
                               else "") + "</span>",
                            unsafe_allow_html=True)
            if rec:
                row[1].markdown(ui.badge("good" if rec["decision"] == "approved" else "warning",
                                         rec["decision"]), unsafe_allow_html=True)
                row[2].caption(rec["ts"][11:19])
            else:
                for col, decision, icon in ((row[1], "approved", ":material/check:"), (row[2], "dismissed", ":material/close:")):
                    if col.button(decision[:-1].capitalize() if decision == "approved" else "Dismiss",
                                  key=f"{decision}_{pid}_{k}", icon=icon):
                        path = data.approvals_path()
                        path.parent.mkdir(parents=True, exist_ok=True)
                        with open(path, "a", encoding="utf-8") as fh:
                            fh.write(json.dumps({"ts": datetime.now().isoformat(timespec="seconds"), "run_id": rid,
                                                 "prediction_id": pid, "action": a["action"], "decision": decision,
                                                 "executed": False}) + "\n")
                        st.rerun()
    if not p.get("actions"):
        ui.empty("No playbook action matched: needs human review.")
