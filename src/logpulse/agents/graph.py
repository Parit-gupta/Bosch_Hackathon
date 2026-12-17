"""Orchestrator (ARCHITECTURE.md §7): LangGraph StateGraph with a plain sequential fallback.

log_analysis -> correlation -> (zoom -> correlation)* -> prediction -> advisor -> end
State holds ids and counters only; data lives in DuckDB. Every node writes start/end lines to the trace.
A node that fails is logged and the run continues (status "partial"), so a run always finishes.
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Callable, TypedDict

import pandas as pd

from .. import llm, store
from ..context import RunContext
from ..settings import load_settings
from ..trace import Trace, new_run_id, utcnow
from . import advisor_agent, analysis_agent, correlation_agent, prediction_agent


class PipelineState(TypedDict, total=False):
    run_id: str
    input_path: str
    zoom_requests: list
    zooms_done: int
    errors: list
    summaries: dict


NODES: list[tuple[str, Callable]] = [
    ("log_analysis", analysis_agent.run),
    ("correlation", correlation_agent.run),
    ("zoom", analysis_agent.zoom),
    ("prediction", prediction_agent.run),
    ("advisor", advisor_agent.briefing),
]


def _jsonable(x: Any) -> Any:
    return json.loads(json.dumps(x, default=str))


def _wrap(name: str, fn: Callable, ctx: RunContext) -> Callable[[dict], dict]:
    def node(state: dict) -> dict:
        t0 = time.perf_counter()
        calls0 = ctx.llm_calls
        ctx.trace.event(agent=name, event="start",
                        inputs={"zoom_requests": state.get("zoom_requests"), "zooms_done": state.get("zooms_done")})
        errors = list(state.get("errors") or [])
        try:
            out = fn(state, ctx) or {}
        except Exception as e:  # keep the run alive; the trace and status record it
            out = {"error": f"{type(e).__name__}: {e}"}
            errors.append(f"{name}: {type(e).__name__}: {e}")
        ctx.trace.event(agent=name, event="end", outputs=_jsonable(out),
                        duration_ms=round(1000 * (time.perf_counter() - t0), 1),
                        llm_calls=ctx.llm_calls - calls0)
        summaries = dict(state.get("summaries") or {})
        summaries[name] = out
        update: dict = {"summaries": summaries, "errors": errors}
        if name == "log_analysis":
            _update_run_row(ctx)
        if name == "correlation":
            update["zoom_requests"] = list(out.get("zoom_requests") or [])
        if name == "zoom":
            update["zooms_done"] = int(state.get("zooms_done") or 0) + len(state.get("zoom_requests") or [])
            update["zoom_requests"] = []
        return update
    return node


def _route_after_correlation(state: dict, ctx: RunContext) -> str:
    pending = state.get("zoom_requests") or []
    done = int(state.get("zooms_done") or 0)
    return "zoom" if pending and done < int(ctx.settings["correlation"]["max_zooms"]) else "prediction"


def _build_langgraph(ctx: RunContext):
    from langgraph.graph import END, START, StateGraph

    g = StateGraph(PipelineState)
    for name, fn in NODES:
        g.add_node(name, _wrap(name, fn, ctx))
    g.add_edge(START, "log_analysis")
    g.add_edge("log_analysis", "correlation")
    g.add_conditional_edges("correlation", lambda s: _route_after_correlation(s, ctx),
                            {"zoom": "zoom", "prediction": "prediction"})
    g.add_edge("zoom", "correlation")
    g.add_edge("prediction", "advisor")
    g.add_edge("advisor", END)
    return g.compile()


def _run_sequential(state: dict, ctx: RunContext) -> dict:
    nodes = {name: _wrap(name, fn, ctx) for name, fn in NODES}

    def step(name: str) -> None:
        state.update(nodes[name](state))

    step("log_analysis")
    step("correlation")
    while _route_after_correlation(state, ctx) == "zoom":
        step("zoom")
        step("correlation")
    step("prediction")
    step("advisor")
    return state


def _update_run_row(ctx: RunContext, **extra: Any) -> None:
    p = ctx.profile or {}
    w = ctx.window_info or {}
    fields = {
        "formats": json.dumps(p.get("formats", {})), "parse_rate": p.get("parse_rate"),
        "n_lines": p.get("n_lines"), "n_events": p.get("n_events"), "n_skipped": p.get("n_skipped"),
        "window_s": w.get("window_s"), "baseline_start": w.get("baseline_start"),
        "baseline_end": w.get("baseline_end"), "notes": json.dumps(ctx.notes), **extra,
    }
    sets = ", ".join(f"{k} = ?" for k in fields)
    ctx.con.execute(f"UPDATE runs SET {sets} WHERE run_id = ?", [*fields.values(), ctx.run_id])


def run_pipeline(input_path: str | Path, db: str | Path | None = None, window_s: float | None = None,
                 run_id: str | None = None, export: str | None = None, workers: int | None = None) -> dict:
    """Run all four agents on a file or folder and publish the database. Returns a run summary."""
    settings = load_settings()
    run_id = run_id or new_run_id()
    trace = Trace(run_id)
    input_path = Path(input_path)
    started = utcnow()
    with store.write_session(db, fresh=True) as con:
        ctx = RunContext(run_id=run_id, con=con, settings=settings, trace=trace, input_path=input_path,
                         window_s=window_s, workers=workers)
        store.insert_df(con, "runs", pd.DataFrame([{
            "run_id": run_id, "input_path": str(input_path), "started_at": started,
            "llm_provider": llm.provider(), "llm_calls": 0, "status": "running"}]))
        state: dict = {"run_id": run_id, "input_path": str(input_path), "zoom_requests": [], "zooms_done": 0,
                       "errors": [], "summaries": {}}
        trace.event(agent="orchestrator", event="start", input=str(input_path), llm_provider=llm.provider())
        try:
            app = _build_langgraph(ctx)
            engine = "langgraph"
        except Exception as e:  # e.g. a blocked native wheel; same nodes, same order
            app, engine = None, "sequential"
            ctx.notes.append(f"LangGraph unavailable ({type(e).__name__}); sequential runner used")
        final = app.invoke(state) if app is not None else _run_sequential(state, ctx)
        errors = final.get("errors") or []
        status = "ok" if not errors else "partial"
        ctx.flush_verifier_log()
        if export:
            _export(con, export, trace.dir)
        _update_run_row(ctx, finished_at=utcnow(), llm_calls=ctx.llm_calls, status=status)
        trace.event(agent="orchestrator", event="end", engine=engine, status=status, errors=errors,
                    llm_calls=ctx.llm_calls)
    trace.mark_latest()
    return {"run_id": run_id, "engine": engine, "status": status, "errors": errors,
            "summaries": _jsonable(final.get("summaries") or {}), "trace": str(trace.path),
            "profile": ctx.profile, "llm_calls": ctx.llm_calls}


def _export(con, fmt: str, out_dir: Path) -> None:
    """Write the structured events to Parquet or CSV via DuckDB (no pyarrow needed)."""
    path = out_dir / f"events.{fmt}"
    opts = "(FORMAT PARQUET)" if fmt == "parquet" else "(HEADER, DELIMITER ',')"
    con.execute(f"COPY (SELECT * FROM events ORDER BY source_file, line_no) TO '{path.as_posix()}' {opts}")
