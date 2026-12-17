"""LogPulse dashboard: an evidence-first ops console (docs/UI-PROMPT.md). Run: streamlit run app/dashboard.py

Entry point: page config, theme CSS, the top bar (dataset, time range, Run pipeline, LLM status, theme, projector),
the filter row that scopes every page, live pipeline progress, the demo banner and keyboard shortcuts.
Pages live in app/pages/; shared code in app/ui/. Numbers come only from the published tables and artifacts.
"""
from __future__ import annotations

import html
from pathlib import Path

import pandas as pd
import streamlit as st

st.set_page_config(page_title="LogPulse", page_icon=":material/monitoring:", layout="wide")

from logpulse import trace  # noqa: E402
from ui import components as ui  # noqa: E402
from ui import data, runner, theme  # noqa: E402

PAGES = [
    st.Page("pages/overview.py", title="Overview", icon=":material/dashboard:", url_path="overview", default=True),
    st.Page("pages/explore.py", title="Explore", icon=":material/search:", url_path="explore"),
    st.Page("pages/anomalies.py", title="Anomalies", icon=":material/crisis_alert:", url_path="anomalies"),
    st.Page("pages/incidents.py", title="Incidents", icon=":material/account_tree:", url_path="incidents"),
    st.Page("pages/predictions.py", title="Predictions", icon=":material/trending_up:", url_path="predictions"),
    st.Page("pages/ask.py", title="Ask LogPulse", icon=":material/forum:", url_path="ask"),
    st.Page("pages/agents.py", title="Agents", icon=":material/hub:", url_path="agents"),
    st.Page("pages/validation.py", title="Validation", icon=":material/fact_check:", url_path="validation"),
    st.Page("pages/live.py", title="Live stream", icon=":material/sensors:", url_path="live"),
]
DEMO = [("pages/overview.py", "Overview: is anything wrong, where, how bad?"),
        ("pages/anomalies.py", "Anomalies: open the top anomaly's evidence"),
        ("pages/incidents.py", "Incidents: root cause → critical failure → impact"),
        ("pages/predictions.py", "Predictions: why, how soon, what next"),
        ("pages/ask.py", "Ask: \"Why is nova-compute at risk?\"")]

# state that pages request for the next run is applied before any widget exists (Streamlit rule)
ss = st.session_state
for key, val in (("range_preset", "All"), ("svc_filter", []), ("projector", False)):
    ss.setdefault(key, val)
if "pending_svc" in ss:  # a page asked to open another page filtered to these services
    ss["svc_filter"] = ss.pop("pending_svc")
if ss.get("brush_range"):
    ss["custom_range"] = ss.pop("brush_range")
    ss["range_preset"] = "Custom"

pg = st.navigation(PAGES)
st.markdown(theme.css(), unsafe_allow_html=True)
rid = data.run_id()


def llm_pill() -> str:
    run = data.run_row(rid) if rid else {}
    prov = (run.get("llm_provider") or "none").lower()
    calls = [e for e in data.trace_events(rid) if e.get("event") == "llm_call"] if rid else []
    if prov in ("none", ""):
        return ui.chip("Rules fallback · LLM off")
    if any(c.get("ok") for c in calls):
        return ui.badge("good", "LLM online")
    if calls:
        return ui.badge("warning", "LLM offline: rules fallback")
    return ui.chip(f"LLM {prov}: no calls this run")


def control_strip() -> None:
    """Every global control in one bordered strip: a slim status toolbar, then the controls at fixed widths that wrap
    as whole items on narrow windows (nothing is ever squeezed or cut off)."""
    sets = data.datasets()
    labels = [x[0] for x in sets]
    current = (data.run_row(rid).get("input_path") or "") if rid else ""
    idx = next((i for i, (_, p) in enumerate(sets) if Path(p).resolve() == Path(current).resolve()), 0) if current else 0
    with st.container(border=True, key="controls"):
        tools = st.container(horizontal=True, horizontal_alignment="right", vertical_alignment="center", gap="small")
        tools.markdown(llm_pill(), unsafe_allow_html=True, width="content")
        with tools.popover(":material/contrast:", help="Theme: Light or Dark", width="content"):
            st.markdown(f"Now: **{theme.tokens()['mode']}**. Dark is the default for ops rooms and projectors. "
                        "Switch with the **⋮** menu (top right) → **Settings** → **Theme**: Light, Dark or System. "
                        "Charts and badges follow automatically.")
        tools.toggle("Projector", key="projector", width="content",
                     help="Projector mode: 18 px text, taller rows, hides secondary panels")
        row = st.container(horizontal=True, wrap=True, vertical_alignment="bottom", gap="medium")
        pick = row.selectbox("Dataset", labels, index=idx if labels else None, key="dataset", width=330)
        if row.button("Run pipeline", type="primary", icon=":material/play_arrow:", disabled=bool(ss.get("job")),
                      width="content", help="Runs all four agents on the selected dataset"):
            path = dict(sets).get(pick)
            if path:
                ss["job"] = runner.start(path)
                st.rerun()
        row.segmented_control("Time range", data.PRESETS, key="range_preset", width="content")
        if not rid:
            return
        lo, hi = data.time_bounds(rid)
        row2 = st.container(horizontal=True, wrap=True, vertical_alignment="center", gap="medium")
        row2.multiselect("Services", data.services(rid), key="svc_filter", placeholder="All services",
                         label_visibility="collapsed", width=330)
        if ss.get("range_preset") == "Custom" and lo is not None:
            ss.setdefault("custom_range", (lo.to_pydatetime(), hi.to_pydatetime()))
            row2.slider("Custom range", min_value=lo.to_pydatetime(), max_value=hi.to_pydatetime(), key="custom_range",
                        format="MM-DD HH:mm", label_visibility="collapsed", width=420)
        t0, t1 = data.selected_range(rid)
        if t0 is not None:
            scope = (f"Scope: {ui.ts(t0)} → {ui.ts(t1)} ({ui.duration(t0, t1)})"
                     + (f" · {len(ss['svc_filter'])} service(s)" if ss["svc_filter"] else " · all services"))
            row2.markdown(f"<span class='lp-muted'>{html.escape(scope)}</span>", unsafe_allow_html=True, width="content")


@st.fragment(run_every=1.0)
def job_progress() -> None:
    jid = ss.get("job")
    j = runner.job(jid)
    if not j:
        return
    stages = ui.pipeline_state(trace.read_trace(jid))
    state = {"running": "running", "done": "complete", "partial": "error", "failed": "error"}[j["status"]]
    # not a `with` block: st.status marks itself complete when a with-block ends, even mid-run
    box = st.status(f"Run pipeline: {Path(j['path']).name} · {j['status']}", state=state, expanded=True)
    box.markdown(ui.pipeline_html(stages, zoomed=any(x.get("passes", 1) > 1 for x in stages)), unsafe_allow_html=True)
    if j.get("error"):
        box.error(j["error"])
    if j["status"] != "running":
        ss["job"] = None
        st.cache_data.clear()
        st.rerun(scope="app")


def demo_banner() -> None:
    step = ss.get("demo_step")
    if step is None:
        return
    with st.container(border=True):
        cols = st.columns([6, 2, 1], vertical_alignment="center")
        cols[0].markdown("**Demo path** · " + " → ".join(
            f"**{i + 1}. {label}**" if i == step else f"{i + 1}. {label.split(':')[0]}" for i, (_, label) in enumerate(DEMO)))
        if step + 1 < len(DEMO):
            if cols[1].button(f"Next: {DEMO[step + 1][1].split(':')[0]}", type="primary", icon=":material/arrow_forward:"):
                ss["demo_step"] = step + 1
                st.switch_page(DEMO[step + 1][0])
        if cols[2].button("End", key="demo_end"):
            ss["demo_step"] = None
            st.rerun()


def shortcuts() -> None:
    """g o / g e / g a / g i / g p / g q / g g / g v / g l jump between pages (ignored while typing)."""
    # static, trusted script (no user input): st.html runs it in the page itself
    st.html("""<script>
const doc = document;
if (!doc.__lpKeys) { doc.__lpKeys = true; let armed = false, timer = null;
  const map = {o:"overview", e:"explore", a:"anomalies", i:"incidents", p:"predictions", q:"ask", g:"agents",
               v:"validation", l:"live"};
  doc.addEventListener("keydown", (ev) => {
    const tag = (ev.target.tagName || "").toLowerCase();
    if (tag === "input" || tag === "textarea" || ev.target.isContentEditable || ev.ctrlKey || ev.metaKey || ev.altKey) return;
    if (armed && map[ev.key]) { armed = false;
      const a = map[ev.key] === "overview" ? doc.querySelector('[data-testid="stSidebarNav"] a')
                                           : doc.querySelector('a[href$="/' + map[ev.key] + '"]');
      if (a) { a.click(); ev.preventDefault(); } return; }
    if (ev.key === "g") { armed = true; clearTimeout(timer); timer = setTimeout(() => { armed = false; }, 1200); }
  });
}
</script>""", unsafe_allow_javascript=True)


control_strip()
job_progress()
demo_banner()
try:
    pg.run()
except Exception as exc:  # Streamlit's stop / rerun / page switch are BaseException and pass straight through
    ui.md(f"<div class='lp-card' style='border-left:4px solid {theme.STATUS['critical'][0]}'><b>This page hit an "
          f"error</b><div class='lp-muted'>{html.escape(type(exc).__name__)}: {html.escape(str(exc))[:300]}</div>"
          "<div class='lp-muted'>The other pages still work. The details below help the team fix it.</div></div>")
    with st.expander("Error details"):
        st.exception(exc)
shortcuts()
