"""Read-only tools for the Advisor (and the dashboard). Every tool takes q(sql, params) -> DataFrame.

Inside a run q runs on the run's connection; afterwards it is store.read_df on the published database.
Tools never raise on missing tables: they return empty results.
"""
from __future__ import annotations

import json
import re
from typing import Callable

import pandas as pd

from .. import recommend, schema

Query = Callable[..., pd.DataFrame]
READONLY_FORBIDDEN = re.compile(
    r"\b(insert|update|delete|drop|alter|create|attach|detach|copy|pragma|install|load|export|import|call|set|"
    r"vacuum|checkpoint|replace|truncate|grant|revoke)\b", re.I)
# DuckDB can read files and settings from inside a SELECT; LLM-written SQL must never reach them
# (store.read_df also opens the database with external access disabled)
FILE_ACCESS = re.compile(
    r"\b(read_\w+|\w+_scan|glob|getenv|getvariable|current_setting|query|query_table|parquet_\w+|sniff_csv|"
    r"json_execute_serialized_sql|duckdb_\w+|pragma_\w+|which_secret|load_extension)\s*\(|"
    r"\b(from|join)\s+['\"]", re.I)


def _safe(q: Query, sql: str, params: list | None = None) -> pd.DataFrame:
    try:
        return q(sql, params or [])
    except Exception:
        return pd.DataFrame()


def _row(table: str, row: pd.Series) -> dict:
    out = {}
    for k, v in row.items():
        if k in schema.JSON_COLUMNS.get(table, set()) and isinstance(v, str):
            try:
                v = json.loads(v)
            except ValueError:
                pass
        elif isinstance(v, pd.Timestamp):
            v = str(v)
        elif hasattr(v, "item"):
            v = v.item()
        if isinstance(v, float) and v != v:  # NaN -> None
            v = None
        out[k] = v
    return out


def _rows(table: str, df: pd.DataFrame) -> list[dict]:
    return [_row(table, r) for _, r in df.iterrows()]


def services(q: Query) -> list[str]:
    df = _safe(q, "SELECT DISTINCT service FROM events WHERE service IS NOT NULL ORDER BY 1")
    return df["service"].tolist() if not df.empty else []


def latest_run(q: Query) -> dict | None:
    df = _safe(q, "SELECT * FROM runs ORDER BY started_at DESC LIMIT 1")
    return _row("runs", df.iloc[0]) if not df.empty else None


def time_range(q: Query) -> tuple[str | None, str | None]:
    df = _safe(q, "SELECT min(ts) AS t0, max(ts) AS t1 FROM events")
    if df.empty or pd.isna(df.iloc[0]["t0"]):
        return None, None
    return str(df.iloc[0]["t0"]), str(df.iloc[0]["t1"])


def top_anomalies(q: Query, service: str | None = None, limit: int = 5, include_normal: bool = False) -> list[dict]:
    where, params = [], []
    if service:
        where.append("service = ?")
        params.append(service)
    if not include_normal:
        where.append("NOT coalesce(is_normal_spike, false)")
    sql = "SELECT * FROM anomalies" + (" WHERE " + " AND ".join(where) if where else "")
    sql += f" ORDER BY score DESC LIMIT {int(limit)}"
    return _rows("anomalies", _safe(q, sql, params))


def earliest_anomalies(q: Query, service: str | None = None, limit: int = 3) -> list[dict]:
    sql = "SELECT * FROM anomalies WHERE NOT coalesce(is_normal_spike, false)"
    params = []
    if service:
        sql += " AND service = ?"
        params.append(service)
    sql += f" ORDER BY window_start LIMIT {int(limit)}"
    return _rows("anomalies", _safe(q, sql, params))


def get_anomaly(q: Query, anomaly_id: str) -> dict | None:
    df = _safe(q, "SELECT * FROM anomalies WHERE anomaly_id = ?", [anomaly_id])
    return _row("anomalies", df.iloc[0]) if not df.empty else None


def get_incident(q: Query, incident_id: str) -> dict | None:
    df = _safe(q, "SELECT * FROM incidents WHERE incident_id = ?", [incident_id])
    return _row("incidents", df.iloc[0]) if not df.empty else None


def incidents(q: Query, limit: int = 5) -> list[dict]:
    return _rows("incidents", _safe(q, f"SELECT * FROM incidents ORDER BY confidence DESC LIMIT {int(limit)}"))


def get_prediction(q: Query, service: str | None = None, prediction_id: str | None = None) -> dict | None:
    if prediction_id:
        df = _safe(q, "SELECT * FROM predictions WHERE prediction_id = ?", [prediction_id])
    else:
        df = _safe(q, "SELECT * FROM predictions WHERE service = ? ORDER BY risk_score DESC LIMIT 1", [service])
    return _row("predictions", df.iloc[0]) if not df.empty else None


def predictions(q: Query, limit: int = 5) -> list[dict]:
    return _rows("predictions", _safe(q, f"SELECT * FROM predictions ORDER BY risk_score DESC LIMIT {int(limit)}"))


def get_log_lines(q: Query, refs: list[dict], limit: int = 10) -> list[dict]:
    """refs: [{"file": source_file, "line": line_no}, ...] -> [{"file", "line", "text"}]."""
    refs = [r for r in refs if r.get("file") is not None and r.get("line") is not None][:limit]
    if not refs:
        return []
    cond = " OR ".join("(source_file = ? AND line_no = ?)" for _ in refs)
    params: list = []
    for r in refs:
        params += [r["file"], int(r["line"])]
    df = _safe(q, f"SELECT source_file, line_no, message FROM events WHERE {cond} ORDER BY source_file, line_no",
               params)
    return [{"file": r.source_file, "line": int(r.line_no), "text": r.message} for r in df.itertuples()]


def playbook_actions(signals: list[str], text: str = "") -> list[dict]:
    return recommend.actions_for(signals, text)


def sql_readonly(q: Query, sql: str, limit: int = 200) -> list[dict]:
    """SELECT/WITH queries only, one statement, with a row limit."""
    s = sql.strip().rstrip(";")
    if ";" in s or not re.match(r"(?is)^\s*(select|with)\b", s) or READONLY_FORBIDDEN.search(s):
        raise ValueError("only a single read-only SELECT query is allowed")
    if FILE_ACCESS.search(s):
        raise ValueError("only the LogPulse tables can be queried (no file, setting or environment access)")
    df = q(f"SELECT * FROM ({s}) AS sub LIMIT {int(limit)}", [])
    return _rows("", df)


# ---------------------------------------------------------------- tools the Advisor's LLM may call (all read-only)
TABLE_GUIDE = (
    "Tables (DuckDB SQL): events(line_no, source_file, ts, service, host, level, component, template_id, message, "
    "session_id, request_id, instance_id, latency_ms, status_code, level_inferred); templates(template_id, template, "
    "n, first_ts, last_ts, max_level); windows(service, window_start, window_end, n_logs, n_error, n_warn, error_rate, "
    "warn_rate, n_new_templates, n_rare_templates, p50_latency_ms, p95_latency_ms, rate_5xx, ram_pct, disk_pct, "
    "vcpu_pct, in_baseline); sessions(session_id, service, start_ts, end_ts, n_events, n_error, in_baseline); "
    "anomalies(anomaly_id, service, window_start, window_end, scope, session_id, detectors, votes, score, severity, "
    "signals, is_normal_spike, reason, needs_review, evidence_line_nos); incidents(incident_id, start_ts, end_ts, "
    "services, anomaly_ids, root_cause_candidate, confidence, title, narrative, needs_review); predictions("
    "prediction_id, service, risk, risk_score, eta_minutes_low, eta_minutes_high, eta_confidence, actions, "
    "explanation, needs_review). JSON columns are text."
)


def _obj(props: dict, required: list[str] | None = None) -> dict:
    return {"type": "object", "properties": props, "required": required if required is not None else list(props),
            "additionalProperties": False}


LLM_TOOLS: list[dict] = [
    {"name": "overview", "strict": True, "input_schema": _obj({}),
     "description": "The latest run at a glance: lines, parse rate, services, time range, top anomalies, incidents "
                    "and predictions. Call this first when you don't know where to look."},
    {"name": "get_anomaly", "strict": True, "input_schema": _obj({"anomaly_id": {"type": "string"}}),
     "description": "One anomaly by id (e.g. A-0001): detector votes, signals vs baseline, and its evidence log lines."},
    {"name": "get_incident", "strict": True, "input_schema": _obj({"incident_id": {"type": "string"}}),
     "description": "One incident by id (e.g. I-001): services, timeline with first log lines, root-cause candidate, "
                    "confidence, context."},
    {"name": "get_prediction", "strict": True, "input_schema": _obj({"id_or_service": {"type": "string"}}),
     "description": "A prediction by id (e.g. P-001) or the highest-risk prediction for a service name: risk, "
                    "drivers, ETA range, recommended actions."},
    {"name": "get_log_lines", "strict": True,
     "input_schema": _obj({"refs": {"type": "array", "items": _obj({"file": {"type": "string"},
                                                                    "line": {"type": "integer"}})}}),
     "description": "Raw log lines by file and line number (at most 10), e.g. from an anomaly's evidence_line_nos."},
    {"name": "sql_readonly", "strict": True, "input_schema": _obj({"sql": {"type": "string"}}),
     "description": "One read-only SELECT on the LogPulse tables; at most 50 rows come back. " + TABLE_GUIDE},
]


def _brief(a: dict) -> dict:
    return {k: a.get(k) for k in ("anomaly_id", "service", "window_start", "scope", "severity", "detectors", "signals",
                                  "needs_review", "evidence_line_nos")}


def run_llm_tool(q: Query, name: str, args: dict):
    """Run one Advisor tool. Raises ValueError for bad input (the model sees the message and can retry)."""
    if name == "overview":
        run = latest_run(q) or {}
        t0, t1 = time_range(q)
        return {"run": {k: run.get(k) for k in ("n_lines", "n_events", "parse_rate", "formats", "window_s")},
                "services": services(q), "time_range": [t0, t1],
                "top_anomalies": [_brief(a) for a in top_anomalies(q, None, 5)],
                "incidents": [{k: i.get(k) for k in ("incident_id", "title", "services", "root_cause_candidate",
                                                     "confidence", "start_ts", "end_ts", "needs_review")}
                              for i in incidents(q, 3)],
                "predictions": [{k: p.get(k) for k in ("prediction_id", "service", "risk", "risk_score",
                                                       "eta_minutes_low", "eta_minutes_high", "needs_review")}
                                for p in predictions(q, 5)]}
    if name == "get_anomaly":
        a = get_anomaly(q, str(args.get("anomaly_id", "")).strip())
        if not a:
            raise ValueError(f"no anomaly {args.get('anomaly_id')!r} in this run")
        return {**a, "evidence": get_log_lines(q, a.get("evidence_line_nos") or [], limit=5)}
    if name == "get_incident":
        i = get_incident(q, str(args.get("incident_id", "")).strip())
        if not i:
            raise ValueError(f"no incident {args.get('incident_id')!r} in this run")
        return i
    if name == "get_prediction":
        key = str(args.get("id_or_service", "")).strip()
        p = get_prediction(q, prediction_id=key) if re.fullmatch(r"P-\d{3}", key) else get_prediction(q, key)
        if not p:
            raise ValueError(f"no prediction for {key!r}; services: {', '.join(services(q)[:10])}")
        return p
    if name == "get_log_lines":
        return get_log_lines(q, list(args.get("refs") or [])[:10], limit=10)
    if name == "sql_readonly":
        return sql_readonly(q, str(args.get("sql", "")), limit=50)
    raise ValueError(f"unknown tool {name!r}")
