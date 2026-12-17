"""Component F: Validation and Consistency Layer.

Verifies record conservation, duplicate freedom, schema compatibility, timestamp integrity,
Drain3 template referential integrity, and source/domain isolation before handing off to
downstream detection and correlation.
"""
from __future__ import annotations

import time

from ... import schema
from .models import ChunkResult, ChunkSpec, DatasetPlan, ValidationReport


class PLPEValidationError(RuntimeError):
    """Raised when aggregated PLPE outputs violate data integrity or schema contracts."""


def validate_output(
    ctx,
    plan: DatasetPlan,
    expected_chunks: list[ChunkSpec] | None = None,
    results: list[ChunkResult] | None = None,
    raise_on_error: bool = True,
) -> ValidationReport:
    t0 = time.perf_counter()
    con = ctx.con
    checks: dict[str, bool] = {}
    errors: list[str] = []
    warnings: list[str] = []

    # 1. Chunk completeness (parallel mode)
    if expected_chunks is not None and results is not None:
        exp_ids = {c.chunk_id for c in expected_chunks}
        got_ids = {r.chunk_id for r in results}
        ok_chunks = exp_ids == got_ids and len(results) == len(expected_chunks)
        checks["chunks_complete"] = ok_chunks
        if not ok_chunks:
            errors.append(f"Chunk mismatch: expected {len(exp_ids)}, got {len(got_ids)}")

    # 2. Schema compatibility across events, metrics, templates
    schema_ok = True
    for table_name in ("events", "metrics", "templates"):
        expected_cols = set(schema.columns(table_name))
        actual_cols = {row[0] for row in con.execute(f"DESCRIBE {table_name}").fetchall()}
        missing = expected_cols - actual_cols
        if missing:
            schema_ok = False
            errors.append(f"Table '{table_name}' missing contract columns: {sorted(missing)}")
    checks["schema_compatible"] = schema_ok

    # 3. Record count conservation
    db_events = int(con.execute("SELECT count(*) FROM events").fetchone()[0])
    if results is not None:
        expected_events = sum(r.events for r in results)
        count_ok = db_events == expected_events
        checks["record_count_preserved"] = count_ok
        if not count_ok:
            errors.append(f"Record loss/gain: chunks emitted {expected_events} events, DuckDB has {db_events}")
    else:
        checks["record_count_preserved"] = True

    # 4. Zero duplicate (source_file, line_no) identifiers
    dup_count = int(con.execute("""
        SELECT count(*) FROM (
            SELECT source_file, line_no FROM events GROUP BY 1, 2 HAVING count(*) > 1
        )
    """).fetchone()[0])
    checks["no_duplicates"] = dup_count == 0
    if dup_count > 0:
        errors.append(f"Found {dup_count} duplicate (source_file, line_no) record key(s) in events")

    # 5. Timestamp integrity (no NULL timestamps after backfill)
    null_ts = int(con.execute("SELECT count(*) FROM events WHERE ts IS NULL").fetchone()[0])
    null_met_ts = int(con.execute("SELECT count(*) FROM metrics WHERE ts IS NULL").fetchone()[0])
    ts_ok = (null_ts == 0) and (null_met_ts == 0)
    checks["timestamps_valid"] = ts_ok
    if null_ts > 0:
        errors.append(f"Found {null_ts} event(s) with NULL timestamps after backfill")
    if null_met_ts > 0:
        warnings.append(f"Found {null_met_ts} metric(s) with NULL timestamps")

    # 6. Drain3 template referential integrity & frequency conservation
    null_tpl = int(con.execute("SELECT count(*) FROM events WHERE template_id IS NULL").fetchone()[0])
    dangling_tpl = int(con.execute("""
        SELECT count(*) FROM events e
        LEFT JOIN templates t ON e.template_id = t.template_id
        WHERE t.template_id IS NULL
    """).fetchone()[0])
    sum_tpl_n = int(con.execute("SELECT coalesce(sum(n), 0) FROM templates").fetchone()[0])
    tpl_ok = (null_tpl == 0) and (dangling_tpl == 0) and (sum_tpl_n == db_events)
    checks["templates_consistent"] = tpl_ok
    if null_tpl > 0:
        errors.append(f"Found {null_tpl} event(s) with NULL template_id")
    if dangling_tpl > 0:
        errors.append(f"Found {dangling_tpl} event(s) referencing missing template_id")
    if sum_tpl_n != db_events:
        errors.append(f"Template frequency sum ({sum_tpl_n}) != event count ({db_events})")

    # 7. Source & domain isolation (every stored source_file belongs to active plan files)
    allowed_sources = {f.rel_path for f in plan.files if not f.skipped}
    found_sources = {r[0] for r in con.execute("SELECT DISTINCT source_file FROM events").fetchall()}
    stray = found_sources - allowed_sources
    checks["source_isolation"] = len(stray) == 0
    if stray:
        errors.append(f"Unexpected source_file(s) outside input dataset: {sorted(stray)}")

    # 8. Per-file line ordering sanity (line_no strictly positive)
    bad_lines = int(con.execute("SELECT count(*) FROM events WHERE line_no <= 0").fetchone()[0])
    checks["line_numbers_valid"] = bad_lines == 0
    if bad_lines > 0:
        errors.append(f"Found {bad_lines} event(s) with non-positive line_no")

    report = ValidationReport(
        ok=len(errors) == 0,
        checks=checks,
        errors=errors,
        warnings=warnings,
        validation_seconds=round(time.perf_counter() - t0, 4),
    )
    if raise_on_error and not report.ok:
        raise PLPEValidationError("PLPE validation failed: " + "; ".join(errors))
    return report
