"""Validation (docs/UI-PROMPT.md §3.8): accuracy on the known failure, a confusion matrix, S1-S5 and the stress test.
Numbers come from artifacts/eval/<run>.json (python -m logpulse eval) and artifacts/stress/latest.json."""
from __future__ import annotations

import html
import json
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from logpulse.settings import artifacts_dir
from ui import components as ui
from ui import data, theme

ui.page_header("Validation", "How well it works: accuracy on labelled failures, the injected failure scenarios, and "
               "the stress test. Every number comes from a saved run.")
rid = data.run_id()
SCEN = {"S1": "Errors ramp up before a failure", "S2": "RAM climbs before a slowdown",
        "S3": "Errors in several services, root cause in one", "S4": "Latency spike before an outage",
        "S5": "A normal 5× traffic spike must stay silent"}


def tiles(m: dict, fa_per_h, lead, lead_note: str = "") -> None:
    if lead is None:
        lead_tile = ui.stat_tile("Lead time", "–", sub="not computed for this data")
    else:
        txt = f"warned {lead:.1f} min before failure" if lead > 0 else f"detected {abs(lead):.1f} min after it started"
        lead_tile = ui.stat_tile("Lead time", f"{lead:+.1f} min", sub=txt, good=lead > 0, help_text=lead_note)
    ui.md(ui.tile_grid([
        ui.stat_tile("Precision", f"{m.get('precision')}", sub="of the alarms, how many were real"),
        ui.stat_tile("Recall", f"{m.get('recall')}", sub="of the real failures, how many we caught"),
        ui.stat_tile("F1", f"{m.get('f1')}", sub="balance of the two"),
        ui.stat_tile("False alarms / hour", "–" if fa_per_h is None else f"{fa_per_h:.3g}",
                     sub="alarms with no labelled failure"),
        lead_tile]))


def confusion(tp: int, fp: int, fn: int, tn: int | None, unit: str) -> None:
    total = tp + fp + fn + (tn or 0)

    def cell(label: str, n, role: str | None, note: str) -> str:
        pct = f"{100 * n / total:.1f} %" if total and n is not None else ""
        border = f"border-left:4px solid {theme.STATUS[role][0]};" if role else ""
        return (f"<div class='lp-card' style='{border}'><div class='lp-muted'>{label}</div>"
                f"<div style='font-size:1.7em;font-weight:600'>{'–' if n is None else f'{n:,}'}</div>"
                f"<div class='lp-muted'>{pct} · {note}</div></div>")
    ui.md(f"""<div style="display:grid;grid-template-columns:auto 1fr 1fr;gap:8px;align-items:stretch">
<div></div><div class="lp-muted" style="text-align:center">labelled failure</div><div class="lp-muted" style="text-align:center">labelled normal</div>
<div class="lp-muted" style="align-self:center">flagged</div>{cell('true positive', tp, 'good', f'{unit} caught')}{cell('false positive', fp, 'warning', 'false alarms')}
<div class="lp-muted" style="align-self:center">not flagged</div>{cell('false negative', fn, 'critical', 'missed')}{cell('true negative', tn, None, 'correctly quiet')}
</div>""")


def ci_text(ci: dict | None) -> str:
    if not ci:
        return "fewer than 10 labelled failures, so no confidence interval (it would be too wide to mean anything)"
    return ("95% bootstrap interval: " + " · ".join(f"{k} {v[0]:.2f}–{v[1]:.2f}" for k, v in ci.items()))


def benchmark_chart(bench: dict, key: str) -> None:
    """F1, precision and recall of each detector alone vs the fused result (idea from Parit's repo)."""
    t = theme.tokens()
    names = list(bench)
    fig = go.Figure()
    for k, (m, lab) in enumerate((("f1", "F1"), ("precision", "precision"), ("recall", "recall"))):
        fig.add_bar(y=names, x=[bench[n][m] for n in names], orientation="h", name=lab,
                    marker=dict(color=t["series"][k]), hovertemplate="%{y}: " + lab + " %{x:.3f}<extra></extra>")
    theme.plotly_layout(fig, height=110 + 46 * len(names), title="Each detector alone vs the fused result", unified=False)
    fig.update_layout(barmode="group", bargap=0.25, legend=dict(y=-0.12, yanchor="top"))
    fig.update_xaxes(range=[0, 1], dtick=0.2)
    fig.update_yaxes(autorange="reversed", showgrid=False)
    with ui.card(f"bench_{key}"):
        st.plotly_chart(fig, width="stretch", theme=None, config={"displaylogo": False})
        fused = bench.get("fused (LogPulse)") or {}
        alone = {n: v for n, v in bench.items() if n != "fused (LogPulse)"}
        best = max(alone, key=lambda n: alone[n]["f1"]) if alone else None
        same = best and abs(alone[best]["f1"] - fused.get("f1", 0)) < 1e-9
        ui.note((f"{best} alone matches the fused result (F1 {fused.get('f1', 0):.3f}): on this data one detector "
                 "does the work and the others neither add nor remove much. " if same else
                 f"The fused result (F1 {fused.get('f1', 0):.3f}) beats the best single detector, {best} "
                 f"(F1 {alone[best]['f1']:.3f}): requiring agreement removes false alarms. " if best and
                 fused.get("f1", 0) > alone[best]["f1"] else
                 f"{best} alone (F1 {alone[best]['f1']:.3f}) scores above the fused result here; we keep the "
                 "fusion rule because it was fixed before looking at labels. " if best else "")
                + "Detectors that score near 0 here may still catch other failure types (see S1–S5).")


def slices_chart(sl: list[dict], unit: str, key: str) -> None:
    if not sl:
        return
    t = theme.tokens()
    xs = [f"{x['slice']}" for x in sl]
    fig = go.Figure()
    fig.add_bar(x=xs, y=[x["labelled"] for x in sl], name=f"labelled failing {unit}",
                marker=dict(color=t["axis"]), hovertemplate="slice %{x}: %{y} labelled<extra></extra>")
    fig.add_bar(x=xs, y=[x["flagged"] for x in sl], name=f"flagged by LogPulse",
                marker=dict(color=t["series"][0]), hovertemplate="slice %{x}: %{y} flagged<extra></extra>")
    theme.plotly_layout(fig, height=300, title=f"Flagged vs labelled {unit} in 8 time slices", unified=False)
    fig.update_layout(barmode="group", legend=dict(y=-0.32, yanchor="top"))
    fig.update_xaxes(title_text="time slice (1 = start of the logs)", type="category")
    with ui.card(f"slices_{key}"):
        st.plotly_chart(fig, width="stretch", theme=None, config={"displaylogo": False})
        quiet = [x["slice"] for x in sl if x["labelled"] and not x["flagged"]]
        noisy = [x["slice"] for x in sl if x["flagged"] and not x["labelled"]]
        ui.note(("Flags follow the labels in every slice that has failures. " if not quiet else
                 f"Slices {', '.join(map(str, quiet))} have labelled failures but no flags (missed there). ")
                + (f"Slices {', '.join(map(str, noisy))} have flags with no labelled failure (false alarms)." if noisy
                   else "No slice has flags without labelled failures."))


evals = data.latest_json(artifacts_dir() / "eval")
st.subheader("Accuracy on labelled data")
if rid and rid not in [p.stem for p in evals]:
    if st.button("Evaluate this run now", icon=":material/fact_check:",
                 help="Scores the current run against labels next to its input (python -m logpulse eval)"):
        from logpulse import evaluate

        with st.spinner("Scoring against the labels…"):
            res = evaluate.run()
        st.toast(f"evaluation: {res.get('status')}")
        st.rerun()
if not evals:
    ui.empty("Not computed yet: run the pipeline on a labelled dataset (e.g. OpenStack full), then "
             "`python -m logpulse eval`.")
else:
    stems = [p.stem for p in evals]
    cur_input = str((data.run_row(rid) if rid else {}).get("input_path") or "")

    def _input(stem: str) -> str:
        try:
            return str(json.loads((artifacts_dir() / "eval" / f"{stem}.json").read_text(encoding="utf-8")).get("input"))
        except Exception:
            return ""
    same = [x for x in stems if cur_input and _input(x) == cur_input]  # newest evaluation of the same input
    default = stems.index(rid) if rid in stems else (stems.index(same[0]) if same else 0)

    def label(stem: str) -> str:
        try:
            e = json.loads((artifacts_dir() / "eval" / f"{stem}.json").read_text(encoding="utf-8"))
            return f"{stem} · {Path(str(e.get('input'))).name}" + (" (current run)" if stem == rid else "")
        except Exception:
            return stem
    pick = st.selectbox("Evaluation", stems, index=default, format_func=label)
    e = json.loads((artifacts_dir() / "eval" / f"{pick}.json").read_text(encoding="utf-8"))
    if pick != rid:
        st.caption("This evaluation belongs to an earlier run" + (" of the same input" if _input(pick) == cur_input else "")
                   + ". Press \"Evaluate this run now\" to score the current run.")
    for s in e.get("session_labels") or []:
        m = s.get("session_level") or {}
        tn = (s.get("sessions") or 0) - (s.get("labelled_in_data") or 0) - (m.get("fp") or 0)
        lo, hi = data.time_bounds(rid) if (rid and pick == rid) else (None, None)
        hours = (hi - lo).total_seconds() / 3600 if lo is not None else None
        tiles(m, (m.get("fp") or 0) / hours if hours else None, s.get("lead_time_minutes"), s.get("lead_time_note", ""))
        st.markdown(f"**Per session** ({html.escape(Path(str(s.get('label_file'))).name)}): "
                    f"{s.get('labelled_in_data')} labelled failures among {s.get('sessions'):,} sessions")
        confusion(m.get("tp", 0), m.get("fp", 0), m.get("fn", 0), tn, "sessions")
        st.caption(ci_text(s.get("ci95")) + ". " + (s.get("detector_benchmark_note") or "").capitalize() + ".")
        slices_chart(s.get("time_slices") or [], "sessions", f"s{pick}")
    for ln in e.get("line_labels") or []:
        wl = ln.get("window_level") or {}
        tn = (ln.get("windows_with_lines") or 0) - (ln.get("alert_windows") or 0) - (wl.get("fp") or 0)
        tiles(wl, ln.get("false_alarms_per_hour"), None)
        st.markdown(f"**Per window** ({html.escape(str(ln.get('file')))}): {ln.get('alert_windows')} windows with "
                    f"alert lines among {ln.get('windows_with_lines'):,}; alert-line recall {ln.get('alert_line_recall')}")
        confusion(wl.get("tp", 0), wl.get("fp", 0), wl.get("fn", 0), tn, "windows")
        st.caption(ci_text(ln.get("ci95")) + ".")
        bcols = st.columns(2, gap="medium")
        if ln.get("detector_benchmark"):
            with bcols[0]:
                benchmark_chart(ln["detector_benchmark"], f"l{pick}")
        with bcols[1]:
            slices_chart(ln.get("time_slices") or [], "windows", f"l{pick}")
        if ln.get("time_split") and not theme.projector():
            st.dataframe(pd.DataFrame(ln["time_split"]).T, width="stretch", row_height=ui.row_height())
    if not e.get("session_labels") and not e.get("line_labels"):
        ui.empty(e.get("note") or "No labels for this run.")

stress = data.stress_results()
st.subheader("Failure scenarios S1–S5")
t3 = next((x for x in stress.get("tests") or [] if x.get("test") == "T3"), None)
if not t3:
    ui.empty("Not computed yet: `python -m logpulse scenarios` or `python -m logpulse stress`.")
else:
    rows = []
    for k, desc in SCEN.items():
        r = (t3.get("details") or {}).get(k) or {}
        ok = bool(r.get("passed"))
        lead = r.get("lead_minutes")
        what = ("silent: no alert" if k == "S5" and ok else
                f"root cause {r.get('root_cause')}" if k == "S3" else
                (f"found {lead} min before the failure" if lead is not None and lead > 0 else
                 f"found {abs(lead)} min after onset" if lead is not None else "not found"))
        rows.append(f"<div class='lp-card' style='display:flex;gap:12px;align-items:center;margin-bottom:6px'>"
                    f"{ui.badge('good' if ok else 'critical', 'pass' if ok else 'fail')}<b>{k}</b> {html.escape(desc)}"
                    f"<span class='lp-muted' style='margin-left:auto'>{html.escape(what)}</span></div>")
    ui.md("".join(rows))
    st.caption(f"From the stress run of {stress.get('started_at')} · synthetic: the OpenStack 2k sample repeated into "
               "6 h with failures injected (`python -m logpulse scenarios` reruns them).")

st.subheader("Stress test T1–T12")
if not stress:
    ui.empty("Not computed yet: `python -m logpulse stress`.")
else:
    tests = pd.DataFrame(stress.get("tests") or [])
    sym = {"PASS": "✓ pass", "FAIL": "⬣ fail", "PARTIAL": "▲ partial", "INFO": "· info", "N/A": "· n/a",
           "NOT RUN": "· not run"}
    counts = []
    for lab, st_ in (("Pass", "PASS"), ("Partial", "PARTIAL"), ("Fail", "FAIL"), ("Info / n/a", None)):
        n = int((tests["status"] == st_).sum()) if st_ else int((~tests["status"].isin(["PASS", "PARTIAL", "FAIL"])).sum())
        counts.append(ui.stat_tile(lab, f"{n}", sub=f"of {len(tests)} checks"))
    ui.md(ui.tile_grid(counts))
    view = tests.assign(status=tests["status"].map(lambda x: sym.get(x, x)))[["test", "name", "target", "result", "status"]]
    st.dataframe(view, hide_index=True, width="stretch", row_height=ui.row_height(),
                 column_config={"result": st.column_config.TextColumn("result", width="large")})
    st.caption(f"`python -m logpulse stress` · {stress.get('started_at')} · {stress.get('seconds')} s · full report "
               "in out/STRESS.md")
