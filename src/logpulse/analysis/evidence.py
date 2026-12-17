"""Evidence lines for an anomaly: 3-10 raw lines that show the signal that fired (CLAUDE.md §4).

Order follows the signal: for a latency anomaly the requests slower than the baseline come first; then
ERROR/FATAL lines, new/unusual templates, resource lines (if a resource moved), WARN lines, the rest.
"""
from __future__ import annotations

from datetime import timedelta


def collect(con, service: str, t0, t1, focus_templates: list[str], signals: list[dict], window_s: float,
            k_min: int = 3, k_max: int = 10) -> list[dict]:
    metrics = {s["metric"] for s in signals}
    lat = next((s for s in signals if s["metric"] == "p95_latency_ms"), None)
    lat_floor = float(lat["baseline"]) if lat else None
    resource = bool(metrics & {"ram_pct", "disk_pct", "vcpu_pct"})
    errors_first = "error_rate" in metrics or "rate_5xx" in metrics

    def query(a, b):
        return con.execute("""
            SELECT e.source_file, e.line_no FROM events e
            LEFT JOIN (SELECT DISTINCT source_file, line_no FROM metrics) m
                   ON m.source_file = e.source_file AND m.line_no = e.line_no
            WHERE e.service = ? AND e.ts >= ? AND e.ts < ?
            ORDER BY CASE WHEN ? IS NOT NULL AND e.latency_ms > ? THEN 0
                          WHEN e.level IN ('FATAL', 'ERROR') OR (? AND e.status_code >= 500) THEN 1
                          WHEN list_contains(?::VARCHAR[], e.template_id) THEN 2
                          WHEN ? AND m.line_no IS NOT NULL THEN 3
                          WHEN e.level = 'WARN' THEN 4
                          ELSE 5 END,
                     e.latency_ms DESC NULLS LAST, e.source_file, e.line_no
            LIMIT ?
        """, [service, a, b, lat_floor, lat_floor, errors_first, list(focus_templates), resource,
              int(k_max)]).fetchall()

    rows = query(t0, t1)
    if len(rows) < k_min:  # widen by one window on each side
        pad = timedelta(seconds=float(window_s or 0))
        rows = query(t0 - pad, t1 + pad)
    return [{"file": f, "line": int(n)} for f, n in rows]
