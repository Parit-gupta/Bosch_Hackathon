"""Anomalies (docs/UI-PROMPT.md §3.3, Milestone 2): swim lanes, metric with its normal band, the anomaly table.
Every row opens the Evidence drawer with the real log lines."""
from __future__ import annotations

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import streamlit as st

from logpulse.analysis.detectors import D1_METRICS, MAD_K
from logpulse.settings import load_settings
from ui import components as ui
from ui import data, theme

ss = st.session_state
rid = data.run_id()
ui.page_header("Anomalies", "What looked abnormal, where and when, which detectors agreed, and the log lines that "
               "prove it (Milestone 2). Click a lane or a row for the evidence.")
if not rid:
    ui.empty("No analysed run yet. Pick a dataset in the top bar and press Run pipeline.")
    st.stop()

t = theme.tokens()
run = data.run_row(rid)
allr = [a for a in data.anomalies(rid) if data.keep_anomaly(a, rid)]
real = [a for a in allr if not a.get("is_normal_spike")]
w = data.scoped_windows(rid)
order = [s for s in data.services(rid) if not data.svc_filter() or s in data.svc_filter()]

if not real:
    ui.empty("No anomalies in this range. The baseline looks normal.")

# ---------------------------------------------------------------- swim lanes
if real and not w.empty:
    # columns = windows that have logs (collection gaps dropped), merged into at most ~100 readable columns
    starts = sorted(pd.Timestamp(s) for s in w.loc[w["n_logs"] > 0, "window_start"].unique())
    size = max(1, -(-len(starts) // 100))
    cols_t = starts[::size]
    col_of = {s: i // size for i, s in enumerate(starts)}
    labels = [s.strftime("%m-%d %H:%M") for s in cols_t]
    z = np.full((len(order), len(cols_t)), np.nan)
    info = [[None] * len(cols_t) for _ in order]
    for a in real:
        if a["service"] not in order:
            continue
        r = order.index(a["service"])
        sw = w[(w["service"] == a["service"]) & (w["window_end"] > pd.Timestamp(a["window_start"]))
               & (w["window_start"] < pd.Timestamp(a["window_end"]))]
        for s0 in (sw["window_start"] if not sw.empty else []):
            c = col_of.get(pd.Timestamp(s0))
            if c is None:
                continue
            if np.isnan(z[r, c]) or a["score"] > z[r, c]:
                z[r, c] = a["score"]
                info[r][c] = [a["anomaly_id"], theme.SEVERITY[a.get("severity") or "low"][1],
                              ", ".join(theme.DETECTORS.get(d, d) for d in (a.get("detectors") or []))]
    ramp = t["ramp"]
    scale = [[i / (len(ramp) - 1), c] for i, c in enumerate(ramp)]
    fig = go.Figure(go.Heatmap(
        z=z, x=labels, y=order, colorscale=scale, zmin=0, zmax=max(7.0, float(np.nanmax(z)) if np.isfinite(np.nanmax(z)) else 7.0),
        customdata=np.array([[c if c else ["", "", ""] for c in row] for row in info], dtype=object),
        hovertemplate="%{y} · %{x}<br>score %{z:.2f} · %{customdata[1]}<br>%{customdata[0]} · %{customdata[2]}<extra></extra>",
        xgap=1, ygap=2, colorbar=dict(title=dict(text="anomaly score", font=dict(color=t["ink2"])),
                                      tickfont=dict(color=t["ink2"]), thickness=10, outlinewidth=0)))
    theme.plotly_layout(fig, height=120 + 40 * len(order), title="Swim lanes: services × time (windows with logs only"
                        + (f", {size} windows per column)" if size > 1 else ")"), unified=False)
    fig.update_yaxes(showgrid=False, autorange="reversed", type="category")
    step = max(1, len(labels) // 9)
    fig.update_xaxes(type="category", tickmode="array", tickvals=labels[::step], ticktext=labels[::step], tickangle=0)
    swim_card = ui.card("swim")
    ev = swim_card.plotly_chart(fig, width="stretch", theme=None, on_select="rerun", selection_mode="points",
                                key="swim", config={"displaylogo": False})
    swim_card.caption("Score = detectors that agree + strength of the strongest signal. An anomaly needs two or more "
                      "detectors (or one very strong signal).")
    pts = (ev.selection.get("points") if ev and getattr(ev, "selection", None) else None) or []
    if pts:
        cd = pts[0].get("customdata")
        aid = cd[0] if isinstance(cd, (list, tuple)) and cd and cd[0] else None
        if aid and ss.get("swim_opened") != aid:
            ss["swim_opened"] = aid
            ui.open_evidence("anomaly", aid)

# ---------------------------------------------------------------- metric with the normal band
st.subheader("Metric with its normal band")
METRICS = {"error_rate": "Error rate", "n_logs": "Log volume", "p95_latency_ms": "Latency p95", "ram_pct": "RAM %"}
have = [m for m in METRICS if not w.empty and w[m].notna().any() and (w[m].fillna(0) != 0).any()]
counts = pd.Series([a["service"] for a in real]).value_counts() if real else pd.Series(dtype=int)
default_svc = counts.index[0] if len(counts) else (order[0] if order else None)
band_card = ui.card("band")
c = band_card.columns([2, 3], vertical_alignment="bottom")
svc = c[0].selectbox("Service", order, index=order.index(default_svc) if default_svc in order else 0, key="band_svc")
met = c[1].segmented_control("Metric", have, format_func=lambda m: METRICS[m], default=have[0] if have else None,
                             key="band_metric")
cfg = load_settings()
if svc and met and not w.empty:
    allw = data.windows(rid)
    base = allw[(allw["service"] == svc) & allw["in_baseline"]][met].dropna()
    sw = w[w["service"] == svc].sort_values("window_start")
    fig = go.Figure()
    k = float(cfg["detectors"]["z_threshold"])
    if len(base) >= 3:
        key = "log_volume" if met == "n_logs" else met
        floor = D1_METRICS.get(key, (None, None, None))[1]
        vals = np.log1p(base) if met == "n_logs" else base
        med = float(vals.median())
        sc = max(MAD_K * float((vals - med).abs().median()), floor if floor is not None else max(1.0, 0.05 * abs(med)))
        lo, hi = med - k * sc, med + k * sc
        if met == "n_logs":
            lo, hi, med = max(0.0, float(np.expm1(lo))), float(np.expm1(hi)), float(np.expm1(med))
        lo = max(lo, 0.0)
        x = [sw["window_start"].min(), sw["window_end"].max()]
        fig.add_scatter(x=x + x[::-1], y=[hi, hi, lo, lo], fill="toself", fillcolor=t["wash"].replace("0.04", "0.10")
                        if t["mode"] == "dark" else "rgba(11,11,11,0.07)", line=dict(width=0), hoverinfo="skip",
                        name=f"normal band (median ± {k:g}·MAD)")
        fig.add_scatter(x=x, y=[med, med], mode="lines", line=dict(color=t["axis"], width=1, dash="dot"),
                        name="baseline median", hoverinfo="skip")
    gaps = sw[["window_start", met]].copy()
    fig.add_scatter(x=gaps["window_start"], y=gaps[met], mode="lines", name=METRICS[met],
                    line=dict(color=data.color_of(svc, rid), width=2), connectgaps=False,
                    hovertemplate="%{y:,.4g}<extra>" + METRICS[met] + "</extra>")
    sym = {"critical": "octagon", "serious": "triangle-up", "warning": "diamond"}
    for sev in ("high", "medium", "low"):
        role, label = theme.SEVERITY[sev]
        mine = []
        for a in real:
            if a["service"] != svc or a.get("severity") != sev:
                continue
            sig = {s.get("metric") for s in (a.get("signals") or []) if isinstance(s, dict)}
            if not (met in sig or (met == "p95_latency_ms" and "max_latency_ms" in sig) or (met == "n_logs" and not sig)
                    or (met == "error_rate" and "n_error" in sig)):
                continue
            m = sw[sw["window_start"] <= pd.Timestamp(a["window_start"])].tail(1)
            if not m.empty and pd.notna(m[met].iloc[0]):
                mine.append((m["window_start"].iloc[0], float(m[met].iloc[0]), a["anomaly_id"]))
        if mine:
            fig.add_scatter(x=[p[0] for p in mine], y=[p[1] for p in mine], mode="markers", name=f"{label} anomaly",
                            marker=dict(symbol=sym[role], size=12, color=theme.STATUS[role][0],
                                        line=dict(color=t["surface"], width=2)),
                            customdata=[p[2] for p in mine], hovertemplate="%{customdata}<extra>" + label + "</extra>")
    theme.plotly_layout(fig, height=300, title=f"{svc}: {METRICS[met]}")
    if met == "error_rate":
        fig.update_yaxes(tickformat=".1%")
    band_card.plotly_chart(fig, width="stretch", theme=None, config={"displaylogo": False})
    if not theme.projector():
        with band_card.expander("Table view"):
            st.dataframe(sw[["window_start", "window_end", met, "in_baseline"]], hide_index=True, width="stretch",
                         row_height=ui.row_height())

# ---------------------------------------------------------------- detector scores over time
ws = data.window_scores(rid)
if svc and not ws.empty:
    st.subheader("Detector scores over time")
    det_card = ui.card("detectors")
    t0r, t1r = data.selected_range(rid)
    sws = ws[ws["service"] == svc]
    if t0r is not None:
        sws = sws[(sws["window_end"] >= t0r) & (sws["window_start"] <= t1r)]
    if sws.empty:
        ui.empty(f"No windows for {svc} in this range.")
    else:
        sws = sws.sort_values("window_start").copy()
        fmt = "%m-%d %H:%M"
        sws["x"] = sws["window_start"].dt.strftime(fmt)
        if sws["x"].duplicated().any():
            sws["x"] = sws["window_start"].dt.strftime(fmt + ":%S")
        names = [("d1", "D1 z-score (|z|)"), ("d2", "D2 new / rare messages"), ("d3", "D3 PCA error"),
                 ("d4", "D4 IsolationForest")]
        fig = make_subplots(rows=5, cols=1, shared_xaxes=True, vertical_spacing=0.035,
                            subplot_titles=[n for _, n in names] + ["detectors voting"])
        for k, (col, name) in enumerate(names, start=1):
            fig.add_scatter(x=sws["x"], y=sws[f"{col}_score"], mode="lines", row=k, col=1,
                            line=dict(color=t["series"][0], width=1.5), name=name, showlegend=False,
                            hovertemplate="%{y:.3g}<extra>" + name + "</extra>")
            fired = sws[sws[f"{col}_fired"].fillna(False).astype(bool)]
            if not fired.empty:
                fig.add_scatter(x=fired["x"], y=fired[f"{col}_score"], mode="markers", row=k, col=1,
                                marker=dict(color=theme.STATUS["serious"][0], size=7, symbol="triangle-up",
                                            line=dict(color=t["surface"], width=1)),
                                name="voted", showlegend=(k == 1), legendgroup="voted",
                                hovertemplate="voted · %{y:.3g}<extra>" + name + "</extra>")
        an = sws[sws["is_anomaly"].fillna(False).astype(bool)]
        fig.add_bar(x=sws["x"], y=sws["n_votes"], row=5, col=1, marker_color=t["axis"], showlegend=False,
                    hovertemplate="%{y} voting<extra></extra>")
        if not an.empty:
            fig.add_bar(x=an["x"], y=an["n_votes"], row=5, col=1, name="anomaly window",
                        marker_color=theme.STATUS["critical"][0], hovertemplate="anomaly · %{y} voting<extra></extra>")
        theme.plotly_layout(fig, height=560, title=f"{svc}: every detector's score per window (windows with logs only)",
                            unified=False)
        fig.update_layout(barmode="overlay", bargap=0.1, margin=dict(t=70),
                          legend=dict(x=1, xanchor="right", y=1.06, yanchor="bottom"))
        step = max(1, len(sws) // 8)
        fig.update_xaxes(type="category", tickmode="array", tickvals=list(sws["x"].iloc[::step]), tickangle=0)
        fig.update_yaxes(dtick=1, rangemode="tozero", row=5, col=1)
        for ann in fig.layout.annotations:
            ann.update(font=dict(size=12, color=t["ink2"]), x=0, xanchor="left")
        det_card.plotly_chart(fig, width="stretch", theme=None, config={"displaylogo": False})
        votes_by = {n.split()[0]: int(sws[f"{c}_fired"].fillna(False).astype(bool).sum()) for c, n in names}
        busiest = max(votes_by, key=votes_by.get)
        ui.note(f"Across {len(sws)} windows of {svc}, {busiest} voted most often ({votes_by[busiest]} times; "
                + ", ".join(f"{k} {v}" for k, v in votes_by.items() if k != busiest)
                + f"). {len(an)} window(s) were flagged (red), because at least two detectors agreed or one signal was "
                  "very strong; one detector spiking alone is not enough. Per-VM or per-block anomalies are scored "
                  "separately and are not in this chart.", det_card)

# ---------------------------------------------------------------- the anomaly table
st.subheader("Anomalies")
table_card = ui.card("anom_table")
show = table_card.segmented_control("Show", ["Real anomalies", "Normal spikes", "All"], default="Real anomalies",
                                    key="anom_show")
rows = [a for a in allr if show == "All" or (show == "Normal spikes") == bool(a.get("is_normal_spike"))]
if not rows:
    ui.empty("No anomalies in this range. The baseline looks normal." if show != "Normal spikes"
             else "No volume spikes were judged normal in this range.")
    st.stop()


def typical_actual(a: dict) -> str:
    sig = [s for s in (a.get("signals") or []) if isinstance(s, dict) and s.get("metric")]
    if not sig:
        return "message mix differs (see detector votes)"
    s = max(sig, key=lambda s: abs(s.get("z") or 0))
    return (f"{ui.METRIC_LABEL.get(s['metric'], s['metric'])}: {ui.fmt_metric(s['metric'], s.get('baseline'))} → "
            f"{ui.fmt_metric(s['metric'], s.get('observed'))}")


table = pd.DataFrame([{
    "ID": a["anomaly_id"], "window": f"{ui.ts(a['window_start'])} → {pd.Timestamp(a['window_end']).strftime('%H:%M:%S')}",
    "service": a["service"], "severity": ui.sev_text(a.get("severity")), "score": a.get("score"),
    "detectors": [theme.DETECTORS.get(d, d) for d in (a.get("detectors") or [])],
    "typical → actual": typical_actual(a),
    "verdict": "normal spike" if a.get("is_normal_spike") else "real anomaly",
    "review": "needs human review" if a.get("needs_review") else "",
    "evidence": len(a.get("evidence_line_nos") or [])} for a in rows])
ev = table_card.dataframe(table, hide_index=True, width="stretch", on_select="rerun", selection_mode="single-row",
                          key="anom_table", row_height=ui.row_height(), height=min(560, 40 + ui.row_height() * len(table)),
                  column_config={"detectors": st.column_config.ListColumn("detectors"),
                                 "score": st.column_config.NumberColumn("score", format="%.2f"),
                                 "evidence": st.column_config.NumberColumn("evidence lines")})
sel = ev.selection.rows if ev and getattr(ev, "selection", None) else []
if sel:
    aid = table.iloc[sel[0]]["ID"]
    if ss.get("anom_opened") != aid:
        ss["anom_opened"] = aid
        ui.open_evidence("anomaly", aid)
    elif table_card.button(f"Open evidence for {aid}", icon=":material/description:"):
        ui.open_evidence("anomaly", aid)
else:
    ss["anom_opened"] = None
    table_card.caption("Click a row to open its evidence: signals, every detector vote, the real log lines, and "
                       "what's different from the normal period.")
