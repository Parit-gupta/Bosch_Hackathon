"""Explore (docs/UI-PROMPT.md §3.2, Milestone 1): what the logs are, what is in them, which patterns matter."""
from __future__ import annotations

import html
import re

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from ui import components as ui
from ui import data, theme

ss = st.session_state
rid = data.run_id()
ui.page_header("Explore", "What the logs are, what is in them, and which message patterns matter (Milestone 1).")
if not rid:
    ui.empty("No analysed run yet. Pick a dataset in the top bar and press Run pipeline.")
    st.stop()

t = theme.tokens()
run = data.run_row(rid)
f = data.findings(rid)
prof = f.get("profile") or {}
lo, hi = data.time_bounds(rid)

# ---------------------------------------------------------------- dataset profile card
files = [x for x in data.files_profile(rid)]
analysed = [x for x in files if x.get("format") != "skipped"]
skipped = [x for x in files if x.get("format") == "skipped"]
pr = float(run.get("parse_rate") or 0)
hosts = data.hosts(rid)
svcs = data.services(rid)
fmt_rows = "".join(f"<tr><td>{html.escape(x['file'])}</td><td>{html.escape(str(x.get('format')))} · "
                   f"{int(x.get('lines') or 0):,} lines" + (f" · {x['skipped']:,} skipped" if x.get("skipped") else "")
                   + "</td></tr>" for x in analysed[:8])
label_note = ""
if any(x.get("format") == "bgl" for x in analysed):
    label_note = "<tr><td>labels</td><td>first column of each BGL line: <b>evaluation only</b>, never used by detection</td></tr>"
for x in skipped:
    label_note += f"<tr><td>{html.escape(x['file'])}</td><td>{html.escape(str(x.get('note') or 'skipped'))}</td></tr>"
profile_html = f"""<div class="lp-card"><div class="lp-card-title">Dataset profile</div>
<table class="lp-kv" style="margin-top:6px">
<tr><td>files</td><td>{len(analysed)} analysed{f', {len(skipped)} skipped' if skipped else ''}</td></tr>{fmt_rows}
<tr><td>parse rate</td><td>{100 * pr:.1f} % of {int(run.get('n_lines') or 0):,} lines{ui.meter(100 * pr, 'good' if pr >= 0.9 else 'warning')}</td></tr>
<tr><td>malformed / skipped</td><td>{int(run.get('n_skipped') or 0):,} lines</td></tr>
<tr><td>time range</td><td>{ui.ts(lo)} → {ui.ts(hi)} ({ui.duration(lo, hi) if lo is not None else '–'})</td></tr>
<tr><td>services</td><td>{len(svcs)}: {html.escape(', '.join(svcs[:8]))}{' …' if len(svcs) > 8 else ''}</td></tr>
<tr><td>hosts</td><td>{f'{len(hosts)}: ' + html.escape(', '.join(hosts[:5])) if hosts else 'not in these logs'}</td></tr>
<tr><td>message types</td><td>{int(prof.get('n_templates') or len(data.templates(rid))):,} (Drain3 templates)</td></tr>
{label_note}</table></div>"""
lv = prof.get("levels") or {}
tot = max(1, sum(lv.values()))
lv_rows = "".join(f"<tr><td>{html.escape(k)}</td><td style='text-align:right'>{v:,}</td>"
                  f"<td class='lp-muted' style='text-align:right'>{100 * v / tot:.2f} %</td>"
                  f"<td style='width:45%'>{ui.meter(100 * v / tot, 'warning' if k in ('WARN', 'WARNING') else ('critical' if k in ('ERROR', 'FATAL') else 'good'))}</td></tr>"
                  for k, v in sorted(lv.items(), key=lambda kv: -kv[1]))
guessed = int(prof.get("n_levels_guessed") or 0)
levels_html = (f"<div class='lp-card'><div class='lp-card-title'>Levels</div><table class='lp-kv' style='margin-top:6px;"
               f"width:100%'>{lv_rows}</table>"
               + (f"<div class='lp-muted'>{guessed:,} levels guessed from words (no level field); guessed levels never "
                  f"vote</div>" if guessed else "<div class='lp-muted' style='margin-top:6px'>Levels as the programs wrote "
                                              "them; WARN and ERROR drive the error-rate signals.</div>") + "</div>")
ui.md(ui.split(profile_html, levels_html))

# ---------------------------------------------------------------- volume by level
st.subheader("Volume by level")
vol = data.level_volume(rid, float(run.get("window_s") or 600))
t0, t1 = data.selected_range(rid)
if not vol.empty and t0 is not None:
    vol = vol[(vol["t"] >= t0) & (vol["t"] <= t1)]
if vol.empty:
    ui.empty("No lines in this range.")
else:
    vol_card = ui.card("volume")
    hide_info = vol_card.toggle("Hide INFO (show warnings and errors at their own scale)", key="hide_info")
    piv = vol.pivot_table(index="t", columns="level", values="n", aggfunc="sum").fillna(0).sort_index()
    levels = [x for x in ("INFO", "WARN", "ERROR", "FATAL") if x in piv.columns and not (hide_info and x == "INFO")]
    other = [x for x in piv.columns if x not in ("INFO", "WARN", "ERROR", "FATAL")]
    fig = go.Figure()
    for k, lvl in enumerate(["INFO", "WARN", "ERROR", "FATAL"]):
        if lvl in levels:
            fig.add_bar(x=piv.index, y=piv[lvl], name=lvl, marker=dict(color=t["series"][k], line=dict(width=0)),
                        hovertemplate="%{y:,} lines<extra>" + lvl + "</extra>")
    if other and not hide_info:
        fig.add_bar(x=piv.index, y=piv[other].sum(axis=1), name="other / no level",
                    marker=dict(color=theme.OTHER, line=dict(width=0)), hovertemplate="%{y:,}<extra>other</extra>")
    theme.plotly_layout(fig, height=260, title=f"Lines per {int(run.get('window_s') or 600)} s window")
    fig.update_layout(barmode="stack", bargap=0.15, legend=dict(traceorder="normal"))
    vol_card.plotly_chart(fig, width="stretch", theme=None, config={"displaylogo": False})
    if not theme.projector():
        with vol_card.expander("Table view"):
            st.dataframe(piv.reset_index(), hide_index=True, width="stretch", row_height=ui.row_height())

# ---------------------------------------------------------------- key events (each filters the patterns)
st.subheader("Key events")
ke = f.get("key_events") or {}
w = data.scoped_windows(rid)
agg = w.groupby("window_start")[["n_error", "n_warn", "kw_restart", "kw_timeout", "kw_conn_refused", "kw_oom",
                                 "kw_disk"]].sum() if not w.empty else pd.DataFrame()
EVENTS = [("Errors", ke.get("errors"), "n_error", "level:ERROR"), ("Warnings", ke.get("warnings"), "n_warn", "level:WARN"),
          ("Restarts", ke.get("restarts"), "kw_restart", "restart|reboot|start"),
          ("Timeouts", ke.get("timeouts"), "kw_timeout", "time.?out|timed out"),
          ("Slow requests", ke.get("slow_requests"), None, "time: "),
          ("Resource", (ke.get("oom") or 0) + (ke.get("disk") or 0), ("kw_oom", "kw_disk"), "memory|disk|ram"),
          ("Connection", ke.get("conn_refused"), "kw_conn_refused", "connection|refused|unreachable")]
tiles = []
for label, n, col, pat in EVENTS:
    series = []
    if not agg.empty and col is not None:
        series = (agg[list(col)].sum(axis=1) if isinstance(col, tuple) else agg[col]).tolist()
    tiles.append(ui.stat_tile(label, f"{int(n or 0):,}", spark=ui.sparkline(series, t["ink2"], w=120, h=24)))
ui.md(ui.tile_grid(tiles))
PATTERN_OF = {label: pat for label, n, col, pat in EVENTS if n}


def _show_patterns() -> None:
    pick = ss.get("ke_pick")
    if pick:
        ss["pattern_query"] = PATTERN_OF[pick]
    ss["ke_pick"] = None  # allowed in the widget's own callback: the chip can be picked again


st.pills("Show the patterns behind", list(PATTERN_OF), selection_mode="single", key="ke_pick", on_change=_show_patterns)
if ke.get("errors_from_words"):
    st.caption(f"{ke['errors_from_words']:,} more lines look like errors from their words only (no level field); "
               "they are shown but never vote.")

# ---------------------------------------------------------------- how the message mix changes (idea from Parit's repo)
st.subheader("How the message mix changes")
d_starts, d_series = data.template_series(rid)
d_keep = [i for i, s0 in enumerate(d_starts) if t0 is None or t0 <= pd.Timestamp(s0) <= t1]
d_keep = [i for i in d_keep if sum(v[i] for v in d_series.values()) > 0]  # windows with logs only
if len(d_keep) < 3:
    ui.empty("Too few windows with logs in this range to show how the message mix changes.")
else:
    d_tpl = data.templates(rid)
    d_text = dict(zip(d_tpl["template_id"], d_tpl["template"])) if not d_tpl.empty else {}
    xs = [pd.Timestamp(d_starts[i]).strftime("%m-%d %H:%M") for i in d_keep]
    if len(set(xs)) < len(xs):
        xs = [pd.Timestamp(d_starts[i]).strftime("%m-%d %H:%M:%S") for i in d_keep]
    tot = [sum(v[i] for v in d_series.values()) for i in d_keep]
    top5 = sorted(d_series, key=lambda k: -sum(d_series[k][i] for i in d_keep))[:5]
    mix_cols = st.columns([3, 2], gap="medium")
    with mix_cols[0], ui.card("drift"):
        fig = go.Figure()
        for k, tid in enumerate(top5):
            share = [100.0 * d_series[tid][i] / n if n else None for i, n in zip(d_keep, tot)]
            fig.add_scatter(x=xs, y=share, mode="lines", name=f"{tid} {(d_text.get(tid) or '')[:28]}",
                            line=dict(color=t["series"][k], width=1.8),
                            hovertemplate="%{y:.1f}% of lines<extra>" + tid + "</extra>")
        theme.plotly_layout(fig, height=330, title="Template drift: top 5 message types, % of lines",
                            unified=False)
        step = max(1, len(xs) // 4)
        fig.update_xaxes(type="category", tickmode="array", tickvals=xs[::step], tickangle=0)
        fig.update_yaxes(ticksuffix="%", rangemode="tozero")
        fig.update_layout(legend=dict(y=-0.18, yanchor="top"))
        st.plotly_chart(fig, width="stretch", theme=None, config={"displaylogo": False})
        sh = {tid: [100.0 * d_series[tid][i] / n for i, n in zip(d_keep, tot) if n] for tid in top5}
        moved = max(top5, key=lambda tid: (max(sh[tid]) - min(sh[tid])) if sh[tid] else 0)
        ui.note(f"{moved}'s share swings most, from {min(sh[moved]):.0f}% to {max(sh[moved]):.0f}% of a window's "
                "lines. A stable mix means routine work; a sudden swing means the system started doing something "
                "different, which is what D3 and D4 look for.")
    with mix_cols[1], ui.card("unique"):
        uniq = [sum(1 for v in d_series.values() if v[i] > 0) for i in d_keep]
        fig = go.Figure(go.Scatter(x=xs, y=uniq, mode="lines", line=dict(color=t["series"][6], width=1.8),
                                   fill="tozeroy", fillcolor=t["wash"], hovertemplate="%{y} message types<extra></extra>"))
        theme.plotly_layout(fig, height=330, title="Unique message types per window", unified=False)
        fig.update_xaxes(type="category", tickmode="array", tickvals=xs[::max(1, len(xs) // 4)], tickangle=0)
        fig.update_yaxes(rangemode="tozero")
        st.plotly_chart(fig, width="stretch", theme=None, config={"displaylogo": False})
        med_u = float(pd.Series(uniq).median())
        ui.note(f"Usually {med_u:.0f} different message types per window, at most {max(uniq)}. A window with many "
                "more types than usual often means a new code path (errors, retries, a restart).")
    # bursts: windows with at least 3x the service's median volume
    bw = data.scoped_windows(rid)
    bw = bw[bw["n_logs"] > 0] if not bw.empty else bw
    if not bw.empty:
        med = bw.groupby("service")["n_logs"].transform("median").clip(lower=1)
        bw = bw.assign(x_median=bw["n_logs"] / med)
        bursts = bw[bw["x_median"] >= 3].sort_values("x_median", ascending=False).head(10)
        anoms_b = [a for a in data.anomalies(rid) if not a.get("is_normal_spike")]
        spikes_b = [a for a in data.anomalies(rid) if a.get("is_normal_spike")]

        def _verdict(r) -> str:
            hit = lambda lst: any(a["service"] == r.service and pd.Timestamp(a["window_start"]) < r.window_end
                                  and pd.Timestamp(a["window_end"]) > r.window_start for a in lst)
            return "anomaly" if hit(anoms_b) else ("normal spike (S5)" if hit(spikes_b) else "not flagged")
        with ui.card("bursts"):
            ui.md("<div class='lp-rca-title'>Bursts: windows with 3× or more of the service's usual volume</div>")
            if bursts.empty:
                st.caption("No window reached 3× its service's median volume in this range.")
            else:
                st.dataframe(pd.DataFrame({
                    "service": bursts["service"], "window": [ui.ts(x) for x in bursts["window_start"]],
                    "lines": bursts["n_logs"].astype(int), "× median": bursts["x_median"].round(1),
                    "error rate": bursts["error_rate"], "verdict": [_verdict(r) for r in bursts.itertuples()]}),
                    hide_index=True, width="stretch", row_height=ui.row_height(),
                    column_config={"error rate": st.column_config.NumberColumn(format="percent"),
                                   "× median": st.column_config.NumberColumn(format="%.1f×")})
                nf = sum(_verdict(r) == "not flagged" for r in bursts.itertuples())
                ui.note(f"{len(bursts)} burst window(s); {nf} were not flagged because volume alone never makes an "
                        "anomaly here: the error rate, message types or latency must move too (S5 spike check).")

# ---------------------------------------------------------------- patterns (Grafana-style)
st.subheader("Patterns")
tpl = data.templates(rid)
if tpl.empty:
    ui.empty("No message types in this run.")
    st.stop()
starts, series = data.template_series(rid)
if t0 is not None and starts:
    keep = [i for i, s in enumerate(starts) if t0 <= pd.Timestamp(s) <= t1]
else:
    keep = list(range(len(starts)))
total = float(tpl["n"].sum())
span = (hi - lo) if lo is not None else None
pat_card = ui.card("patterns")
fc = pat_card.columns([4, 3, 2], vertical_alignment="bottom")
query = fc[0].text_input("Search patterns", key="pattern_query", placeholder="text or regex, e.g. timed out; level:ERROR")
order_by = fc[1].segmented_control("Sort", ["Most lines", "Newest", "Errors first"], default="Most lines",
                                   key="pattern_sort")
exclude = fc[2].toggle("Exclude matches", key="pattern_exclude")
df = pd.DataFrame({
    "id": tpl["template_id"], "pattern": tpl["template"], "level": tpl["max_level"].fillna("–"), "lines": tpl["n"],
    "share": 100 * tpl["n"] / max(1.0, total),
    "volume": [[series.get(tid, [0] * len(starts))[i] for i in keep][-120:] for tid in tpl["template_id"]],
    "first seen": tpl["first_ts"], "last seen": tpl["last_ts"]})
df["new"] = [bool(span is not None and pd.notna(x) and pd.Timestamp(x) >= lo + 0.6 * span) for x in tpl["first_ts"]]
if query:
    if query.startswith("level:"):
        m = df["level"].str.upper().str.startswith(query.split(":", 1)[1].strip().upper()[:4])
    else:
        try:
            m = df["pattern"].str.contains(query, case=False, regex=True)
        except re.error:
            m = df["pattern"].str.contains(query, case=False, regex=False)
    df = df[~m] if exclude else df[m]
rank = {"FATAL": 0, "ERROR": 1, "WARN": 2}
if order_by == "Newest":
    df = df.sort_values("first seen", ascending=False)
elif order_by == "Errors first":
    df = df.assign(_r=df["level"].map(lambda x: rank.get(str(x).upper(), 9))).sort_values(["_r", "lines"],
                                                                                         ascending=[True, False])
pat_card.caption(f"{len(df)} of {len(tpl)} patterns · NEW = first seen in the last 40 % of the timeline · placeholders "
                 "like <*> and <NUM> stand for the values that vary")
ev = pat_card.dataframe(df[["id", "pattern", "level", "lines", "share", "volume", "first seen", "last seen", "new"]],
                  hide_index=True, width="stretch", on_select="rerun", selection_mode="single-row", key="patterns",
                  row_height=ui.row_height(), height=min(520, 40 + ui.row_height() * len(df)),
                  column_config={
                      "pattern": st.column_config.TextColumn("pattern", width="large"),
                      "share": st.column_config.ProgressColumn("% of lines", format="%.2f %%", min_value=0, max_value=100),
                      "volume": st.column_config.LineChartColumn("volume over time"),
                      "lines": st.column_config.NumberColumn("lines", format="%d"),
                      "new": st.column_config.CheckboxColumn("NEW")})
sel = ev.selection.rows if ev and getattr(ev, "selection", None) else []
if sel:
    r = df.iloc[sel[0]]
    with st.container(border=True):
        ui.md(f"<b>{html.escape(r['id'])}</b> · {html.escape(str(r['level']))} · {int(r['lines']):,} lines · first "
              f"{ui.ts(r['first seen'])} · last {ui.ts(r['last seen'])}" + (" " + ui.chip("NEW", new=True) if r["new"] else "")
              + f"<div style='margin:6px 0'>{ui.template_html(r['pattern'])}</div>")
        ui.log_viewer(data.template_lines(r["id"], 5))
else:
    st.caption("Click a pattern to see 5 matching raw lines with their line numbers.")
