"""Live stream: logs sent to the HTTP API (python -m logpulse serve) and the analyses they triggered."""
from __future__ import annotations

import html
import json
import os
import urllib.request

import pandas as pd
import streamlit as st

from logpulse.ingest.formats import detect_lines
from ui import components as ui
from ui import data

API_URL = os.environ.get("LOGPULSE_API_URL", "http://127.0.0.1:8000").rstrip("/")
ui.page_header("Live stream", f"Log shippers send lines to {API_URL}/api/logs; all four agents re-run on everything "
               "received every few seconds, and the dashboard follows the newest run.")


def get(path: str):
    try:
        with urllib.request.urlopen(API_URL + path, timeout=1.0) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception:
        return None


def post(path: str, payload: dict):
    headers = {"Content-Type": "application/json"}
    if os.environ.get("LOGPULSE_API_TOKEN"):
        headers["X-API-Key"] = os.environ["LOGPULSE_API_TOKEN"]
    req = urllib.request.Request(API_URL + path, data=json.dumps(payload).encode("utf-8"), headers=headers,
                                 method="POST")
    with urllib.request.urlopen(req, timeout=300) as r:
        return json.loads(r.read().decode("utf-8"))


@st.fragment(run_every=3.0)
def status() -> None:
    s = get("/api/status")
    if not s:
        ui.empty("The live API is not running. Start it with `python -m logpulse serve` (Docker: the api service), then "
                 "stream logs: `python scripts/ship_logs.py data/raw/OpenStack --rate 5000`.")
        return
    run_badge = ui.badge("warning", "analysing") if s.get("analysis_running") else ui.badge("good", "idle")
    ui.md(ui.tile_grid([
        ui.stat_tile("Lines received", f"{s['received_total']:,}"),
        ui.stat_tile("Waiting for analysis", f"{s['pending_lines']:,}"),
        ui.stat_tile("Analysed", f"{s['analyzed_lines']:,}"),
        ui.stat_tile("Analysis", run_badge, sub=f"every {s.get('interval_s')} s · server peak {s.get('peak_memory_mb')} MB",
                     text_value=True)]))
    left, right = st.columns([2, 3])
    with left:
        st.markdown("**Sources**")
        st.dataframe(pd.DataFrame([{"source": k, "lines": v} for k, v in (s.get("sources") or {}).items()]),
                     hide_index=True, width="stretch", row_height=ui.row_height())
    with right:
        st.markdown("**Recent analyses**")
        runs = pd.DataFrame(s.get("recent_runs") or [])
        if runs.empty:
            st.caption("No analysis yet.")
        else:
            st.dataframe(runs[[c for c in ("finished_at", "lines_analyzed", "anomalies", "incidents", "seconds", "status")
                               if c in runs]], hide_index=True, width="stretch", row_height=ui.row_height())
    if s.get("last_error"):
        st.error(f"Last analysis failed: {s['last_error']}")


status()
a, b = st.columns([1, 3])
if a.button("Analyse now", type="primary", icon=":material/play_arrow:"):
    with st.spinner("Running all four agents on everything received…"):
        try:
            res = post("/api/analyze", {})
            st.toast(f"analysed: {(res.get('run') or {}).get('status', 'nothing new')}")
            st.cache_data.clear()
        except Exception as ex:
            st.error(f"API error: {ex}")
# ---------------------------------------------------------------- upload or paste, with a format check first
st.subheader("Upload or paste logs")
up_card = ui.card("upload")
uc = up_card.columns([3, 2], gap="medium")
upl = uc[0].file_uploader("Log file (.log, .txt, .csv, .jsonl)", type=["log", "txt", "csv", "jsonl", "json", "out"],
                          key="live_upload")
text = uc[0].text_area("…or paste log lines, one per line", height=120, key="live_paste")
raw_lines: list[str] = []
default_src = "manual.log"
if upl is not None:
    raw_lines = upl.getvalue().decode("utf-8", errors="replace").splitlines()
    default_src = upl.name
elif text.strip():
    raw_lines = text.splitlines()
src = uc[1].text_input("Source name (file / stream)", default_src, key=f"live_src_{default_src}")
MAX_SEND = 300_000
if raw_lines:
    det = detect_lines(raw_lines)
    with uc[1]:
        ui.md(f"<div class='lp-rca-title'>Format check</div><b>{det['lines']:,}</b> non-empty lines · mostly "
              f"<b>{html.escape(str(det['majority']))}</b>"
              + (" " + ui.badge("warning", "mixed formats") if det["mixed"] else ""))
    up_card.dataframe(pd.DataFrame(det["formats"]), hide_index=True, width="stretch", row_height=ui.row_height(),
                      column_config={"share": st.column_config.ProgressColumn("share", min_value=0, max_value=1,
                                                                              format="percent"),
                                     "mean_confidence": st.column_config.NumberColumn("confidence", format="%.2f"),
                                     "example": st.column_config.TextColumn("example line", width="large")})
    named = next((k for k in ("openstack", "hdfs", "bgl", "syslog", "json") if k in src.lower()), None)
    if named and det["majority"] and not str(det["majority"]).startswith(named[:4]):
        up_card.warning(f"The source name says {named}, but most lines look like {det['majority']}. LogPulse "
                        "parses each file by what its lines look like, not by its name.")
    ui.note((f"{det['unrecognised']} line(s) have no timestamp or known layout; they attach to the line before them "
             "(stack traces) or use line order as time. " if det["unrecognised"] else "Every line has a known layout "
             "or at least a timestamp. ")
            + ("Mixed formats: send each format as its own source so each gets its own parser." if det["mixed"]
               else "One format: it will be parsed with that format's rules."), up_card)
    if det["truncated"]:
        up_card.caption("Format check looked at the first 20,000 lines.")
    send_disabled = get("/api/status") is None
    if up_card.button(f"Send {min(len(raw_lines), MAX_SEND):,} lines to the live API", type="primary",
                      icon=":material/upload:", disabled=send_disabled,
                      help="Start the API first (python -m logpulse serve)" if send_disabled else None):
        sent, bar = 0, up_card.progress(0.0, text="sending…")
        todo = raw_lines[:MAX_SEND]
        try:
            for k in range(0, len(todo), 2000):
                res = post("/api/logs", {"source": src, "lines": todo[k:k + 2000]})
                sent += int(res.get("accepted", 0))
                bar.progress(min(1.0, (k + 2000) / len(todo)), text=f"sent {sent:,} lines")
            up_card.success(f"Accepted {sent:,} lines into {html.escape(src)}. The next analysis picks them up; "
                            "press Analyse now to run it at once.")
        except Exception as ex:
            up_card.error(f"API error after {sent:,} lines: {ex}")
    if len(raw_lines) > MAX_SEND:
        up_card.caption(f"Only the first {MAX_SEND:,} lines are sent from the browser; stream bigger files with "
                        "scripts/ship_logs.py.")
