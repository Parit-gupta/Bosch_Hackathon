"""Data contracts: the DuckDB tables shared by the pipeline, the dashboard (lane 2) and the Advisor.

Change only on Madhav's PC and tell Kiyo (CLAUDE.md §5, §8 rule 9).
JSON columns are VARCHAR holding json.dumps(...) text; read them with json.loads.
"""
from __future__ import annotations

TABLES: dict[str, list[tuple[str, str]]] = {
    "runs": [
        ("run_id", "VARCHAR"), ("input_path", "VARCHAR"), ("formats", "VARCHAR"),
        ("parse_rate", "DOUBLE"), ("n_lines", "BIGINT"), ("n_events", "BIGINT"), ("n_skipped", "BIGINT"),
        ("window_s", "DOUBLE"), ("baseline_start", "TIMESTAMP"), ("baseline_end", "TIMESTAMP"),
        ("started_at", "TIMESTAMP"), ("finished_at", "TIMESTAMP"), ("llm_provider", "VARCHAR"),
        ("llm_calls", "INTEGER"), ("status", "VARCHAR"), ("notes", "VARCHAR"),
    ],
    "events": [
        ("line_no", "BIGINT"), ("source_file", "VARCHAR"), ("ts", "TIMESTAMP"), ("service", "VARCHAR"),
        ("host", "VARCHAR"), ("level", "VARCHAR"), ("component", "VARCHAR"), ("template_id", "VARCHAR"),
        ("message", "VARCHAR"), ("session_id", "VARCHAR"), ("request_id", "VARCHAR"),
        ("instance_id", "VARCHAR"), ("latency_ms", "DOUBLE"), ("status_code", "INTEGER"),
        ("level_inferred", "BOOLEAN"),  # True = the line had no level field; level guessed from words
    ],
    "templates": [
        ("template_id", "VARCHAR"), ("template", "VARCHAR"), ("n", "BIGINT"),
        ("first_ts", "TIMESTAMP"), ("last_ts", "TIMESTAMP"), ("max_level", "VARCHAR"),
    ],
    "metrics": [
        ("line_no", "BIGINT"), ("source_file", "VARCHAR"), ("ts", "TIMESTAMP"), ("service", "VARCHAR"),
        ("host", "VARCHAR"), ("name", "VARCHAR"), ("value", "DOUBLE"),
    ],
    "windows": [
        ("service", "VARCHAR"), ("window_start", "TIMESTAMP"), ("window_end", "TIMESTAMP"),
        ("n_logs", "BIGINT"), ("n_error", "BIGINT"), ("n_warn", "BIGINT"),
        ("error_rate", "DOUBLE"), ("warn_rate", "DOUBLE"),
        ("n_new_templates", "INTEGER"), ("n_rare_templates", "INTEGER"),
        ("p50_latency_ms", "DOUBLE"), ("p95_latency_ms", "DOUBLE"), ("rate_5xx", "DOUBLE"),
        ("ram_pct", "DOUBLE"), ("disk_pct", "DOUBLE"), ("vcpu_pct", "DOUBLE"),
        ("kw_restart", "INTEGER"), ("kw_timeout", "INTEGER"), ("kw_conn_refused", "INTEGER"),
        ("kw_oom", "INTEGER"), ("kw_disk", "INTEGER"),
        ("template_counts", "VARCHAR"), ("in_baseline", "BOOLEAN"),
    ],
    "sessions": [
        ("session_id", "VARCHAR"), ("service", "VARCHAR"), ("start_ts", "TIMESTAMP"), ("end_ts", "TIMESTAMP"),
        ("n_events", "BIGINT"), ("n_error", "BIGINT"), ("event_seq", "VARCHAR"), ("in_baseline", "BOOLEAN"),
    ],
    "anomalies": [
        ("anomaly_id", "VARCHAR"), ("service", "VARCHAR"), ("window_start", "TIMESTAMP"),
        ("window_end", "TIMESTAMP"), ("scope", "VARCHAR"), ("session_id", "VARCHAR"),
        ("detectors", "VARCHAR"), ("votes", "VARCHAR"), ("score", "DOUBLE"), ("severity", "VARCHAR"),
        ("signals", "VARCHAR"), ("is_normal_spike", "BOOLEAN"), ("reason", "VARCHAR"),
        ("needs_review", "BOOLEAN"), ("evidence_line_nos", "VARCHAR"), ("top_templates", "VARCHAR"),
    ],
    "window_scores": [  # every detector's score per service x window (charts: detector scores over time)
        ("service", "VARCHAR"), ("window_start", "TIMESTAMP"), ("window_end", "TIMESTAMP"),
        ("d1_score", "DOUBLE"), ("d1_fired", "BOOLEAN"), ("d2_score", "DOUBLE"), ("d2_fired", "BOOLEAN"),
        ("d3_score", "DOUBLE"), ("d3_fired", "BOOLEAN"), ("d4_score", "DOUBLE"), ("d4_fired", "BOOLEAN"),
        ("n_votes", "INTEGER"), ("is_anomaly", "BOOLEAN"),
    ],
    "incidents": [
        ("incident_id", "VARCHAR"), ("start_ts", "TIMESTAMP"), ("end_ts", "TIMESTAMP"), ("services", "VARCHAR"),
        ("anomaly_ids", "VARCHAR"), ("root_cause_candidate", "VARCHAR"), ("confidence", "DOUBLE"),
        ("timeline", "VARCHAR"), ("title", "VARCHAR"), ("narrative", "VARCHAR"),
        ("narrative_source", "VARCHAR"), ("needs_review", "BOOLEAN"),
        ("context", "VARCHAR"),  # JSON: components, hosts, instances, versions, environment, dependencies
    ],
    "predictions": [
        ("prediction_id", "VARCHAR"), ("service", "VARCHAR"), ("risk", "VARCHAR"), ("risk_score", "DOUBLE"),
        ("eta_minutes_low", "DOUBLE"), ("eta_minutes_high", "DOUBLE"), ("eta_confidence", "VARCHAR"),
        ("drivers", "VARCHAR"), ("actions", "VARCHAR"), ("evidence_ids", "VARCHAR"),
        ("explanation", "VARCHAR"), ("explanation_source", "VARCHAR"), ("needs_review", "BOOLEAN"),
    ],
    "verifier_log": [
        ("run_id", "VARCHAR"), ("ts", "TIMESTAMP"), ("agent", "VARCHAR"), ("kind", "VARCHAR"),
        ("verdict", "VARCHAR"), ("rejected_tokens", "VARCHAR"), ("text_source", "VARCHAR"),
    ],
}

# Columns that hold JSON text.
JSON_COLUMNS: dict[str, set[str]] = {
    "windows": {"template_counts"},
    "sessions": {"event_seq"},
    "anomalies": {"detectors", "votes", "signals", "evidence_line_nos", "top_templates"},
    "incidents": {"services", "anomaly_ids", "timeline", "context"},
    "predictions": {"drivers", "actions", "evidence_ids"},
    "verifier_log": {"rejected_tokens"},
}


def columns(table: str) -> list[str]:
    return [name for name, _ in TABLES[table]]


def ddl(table: str) -> str:
    cols = ", ".join(f"{name} {typ}" for name, typ in TABLES[table])
    return f"CREATE TABLE IF NOT EXISTS {table} ({cols})"


def init_schema(con) -> None:
    for table in TABLES:
        con.execute(ddl(table))
