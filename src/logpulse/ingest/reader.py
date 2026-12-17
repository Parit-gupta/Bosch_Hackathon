"""Streaming ingest: a file or folder -> events, templates and metrics in DuckDB, plus the dataset profile.

Never fails on a bad file: empty, binary, archive and companion files are skipped with a reason; unknown
formats use the generic fallback; lines without a timestamp attach to the previous event (stack traces).
"""
from __future__ import annotations

import gzip
import re
from pathlib import Path

import pandas as pd

from .. import store
from .drain import DrainMiner
from .fields import extract
from .formats import GENERIC, KNOWN, Format, csv_format, generic

SKIP_SUFFIXES = {".zip", ".tar", ".tgz", ".7z", ".rar", ".bz2", ".xz", ".png", ".jpg", ".jpeg", ".gif", ".pdf",
                 ".exe", ".dll", ".so", ".pyc", ".duckdb", ".wal", ".parquet", ".xlsx", ".docx"}
COMPANION_SUFFIXES = ("_structured.csv", "_templates.csv")  # LogHub parser outputs, not logs
LABEL_NAME_RE = re.compile(r"label", re.I)  # evaluation labels: only evaluate.py may read them (CLAUDE.md §8)
CONTINUATION_RE = re.compile(r"^(\s+\S|at\s|Caused by:|\.\.\.\s*\d+\s+more|Traceback \(|\s*File \")")
KEY_EVENT_PATTERNS = {
    "restarts": r"(?i)\b(restart(ed|ing)?|reboot(ed|ing)?|starting up|shutting down|shutdown)\b",
    "timeouts": r"(?i)(timed? ?out|timeout)",
    "conn_refused": r"(?i)(connection refused|connection reset|unreachable|could not connect|cannot connect)",
    "oom": r"(?i)(out of memory|\boom\b|outofmemory|cannot allocate memory)",
    "disk": r"(?i)(no space left|disk full|disk quota|i/o error|read-only file system)",
}


def list_files(path: Path) -> list[Path]:
    if path.is_file():
        return [path]
    return [p for p in sorted(path.rglob("*"))
            if p.is_file() and not any(part.startswith(".") for part in p.relative_to(path).parts)]


def _head_bytes(path: Path, n: int = 8192) -> bytes:
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rb") as f:
        return f.read(n)


def _is_utf16(head: bytes) -> bool:
    return head.startswith((b"\xff\xfe", b"\xfe\xff"))


def _is_binary(path: Path) -> bool:
    head = _head_bytes(path)
    if not head or _is_utf16(head):
        return False
    return b"\x00" in head


def _open_text(path: Path):
    if path.suffix == ".gz":
        return gzip.open(path, "rt", encoding="utf-8", errors="replace", newline="")
    if _is_utf16(_head_bytes(path, 4)):
        return open(path, encoding="utf-16", errors="replace", newline="")
    return open(path, encoding="utf-8", errors="replace", newline="")


def _stem(path: Path) -> str:
    name = path.name[:-3] if path.suffix == ".gz" else path.name
    return name.split(".")[0] or path.stem


def sniff(path: Path, n: int = 200) -> Format:
    """Pick the format that parses most of the first n non-empty lines (>= 50 %), else CSV, else generic."""
    lines: list[str] = []
    with _open_text(path) as f:
        for raw in f:
            s = raw.rstrip("\r\n")
            if s.strip():
                lines.append(s[:20000])
            if len(lines) >= n:
                break
    if not lines:
        return GENERIC
    stem = _stem(path)
    best, best_rate = None, 0.0
    for fmt in KNOWN:
        rate = sum(1 for s in lines if fmt.parse(s, stem) is not None) / len(lines)
        if rate > best_rate:
            best, best_rate = fmt, rate
    if best is not None and best_rate >= 0.5:
        return best
    c = csv_format(lines[0])
    if c is not None:
        rest = lines[1:]
        if not rest or sum(1 for s in rest if c.parse(s, stem) is not None) / len(rest) >= 0.5:
            return c
    return GENERIC


def ingest(path: Path, ctx) -> dict:
    """Parse every log file under `path` into the run's database. Returns the dataset profile."""
    path = Path(path)
    s = ctx.settings
    miner = DrainMiner(s["drain"]["sim_th"], s["drain"]["depth"], s["drain"]["max_children"])
    chunk = int(s["ingest"]["chunk_lines"])
    max_chars = int(s["ingest"]["max_line_chars"])
    root = path if path.is_dir() else path.parent
    files_info: list[dict] = []
    events: list[dict] = []
    metrics: list[dict] = []

    def flush(keep_last: bool = False) -> None:
        nonlocal events, metrics
        rows = events[:-1] if keep_last else events
        if rows:
            store.insert_df(ctx.con, "events", pd.DataFrame(rows))
        events = events[-1:] if keep_last and events else []
        if metrics:
            store.insert_df(ctx.con, "metrics", pd.DataFrame(metrics))
            metrics = []

    if not path.exists():
        ctx.notes.append(f"input not found: {path}")
    for fp in list_files(path) if path.exists() else []:
        rel = fp.name if path.is_file() else fp.relative_to(root).as_posix()
        info = {"file": rel, "format": "skipped", "lines": 0, "events": 0, "continuation": 0,
                "skipped": 0, "blank": 0, "truncated": 0, "ts_found": 0, "note": None}
        files_info.append(info)
        if fp.name.endswith(COMPANION_SUFFIXES) or fp.suffix.lower() in SKIP_SUFFIXES:
            info["note"] = "not a log file"
            continue
        if LABEL_NAME_RE.search(fp.name):
            info["note"] = "label file: evaluation only, never analysed"
            continue
        if fp.stat().st_size == 0:
            info["note"] = "empty file"
            continue
        try:
            if _is_binary(fp):
                info["note"] = "binary file"
                continue
            fmt = sniff(fp, int(s["ingest"]["sniff_lines"]))
        except OSError as e:
            info["note"] = f"unreadable: {e}"
            continue
        info["format"] = fmt.name
        stem = _stem(fp)
        last: dict | None = None
        with _open_text(fp) as f:
            for line_no, raw in enumerate(f, 1):
                line = raw.rstrip("\r\n")
                if not line.strip():
                    info["blank"] += 1
                    continue
                info["lines"] += 1
                if len(line) > max_chars:
                    line = line[:max_chars]
                    info["truncated"] += 1
                if "�" in line and line.count("�") > 0.3 * len(line):
                    info["skipped"] += 1
                    continue
                rec = fmt.parse(line, stem)
                if rec is not None and rec.get("header"):
                    info["skipped"] += 1
                    continue
                if rec is None or (fmt is GENERIC and rec["ts"] is None):
                    g = rec or generic(line, stem)
                    if (g["ts"] is None and last is not None
                            and (fmt is not GENERIC or CONTINUATION_RE.match(line))):
                        if len(last["message"]) < max_chars:
                            last["message"] += "\n" + line
                        info["continuation"] += 1
                        continue
                    rec = g
                fx = extract(line)
                content = (rec["content"] or line)[:2000]
                ev = {
                    "line_no": line_no, "source_file": rel, "ts": rec["ts"], "service": rec["service"] or stem,
                    "host": rec.get("host"), "level": rec["level"], "component": rec.get("component"),
                    "template_id": miner.add(content), "message": line, "session_id": fx["session_id"],
                    "request_id": fx["request_id"], "instance_id": fx["instance_id"],
                    "latency_ms": fx["latency_ms"], "status_code": fx["status_code"],
                    "level_inferred": bool(rec.get("level_inferred", False)),
                }
                if rec["ts"] is not None:
                    info["ts_found"] += 1
                for name, value in fx["metrics"]:
                    metrics.append({"line_no": line_no, "source_file": rel, "ts": rec["ts"], "service": ev["service"],
                                    "host": ev["host"], "name": name, "value": value})
                events.append(ev)
                last = ev
                info["events"] += 1
                if len(events) >= chunk:
                    flush(keep_last=True)
        flush()
    flush()
    _fill_timestamps(ctx)
    _build_templates(ctx.con, miner)
    return _profile(ctx, files_info)


def _fill_timestamps(ctx) -> None:
    con = ctx.con
    for (sf,) in con.execute(
            "SELECT source_file FROM events GROUP BY source_file HAVING count(ts) = 0").fetchall():
        con.execute("UPDATE events SET ts = TIMESTAMP '2000-01-01 00:00:00' + to_seconds(line_no) "
                    "WHERE source_file = ?", [sf])
        ctx.notes.append(f"{sf}: no timestamps found, so line order is used as time")
    con.execute("""
        UPDATE events SET ts = f.filled FROM (
            SELECT source_file, line_no,
                   coalesce(
                     last_value(ts IGNORE NULLS) OVER (PARTITION BY source_file ORDER BY line_no
                         ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW),
                     first_value(ts IGNORE NULLS) OVER (PARTITION BY source_file ORDER BY line_no
                         ROWS BETWEEN CURRENT ROW AND UNBOUNDED FOLLOWING)) AS filled
            FROM events) f
        WHERE events.ts IS NULL AND events.source_file = f.source_file AND events.line_no = f.line_no
    """)
    con.execute("""
        UPDATE metrics SET ts = e.ts FROM events e
        WHERE metrics.ts IS NULL AND metrics.source_file = e.source_file AND metrics.line_no = e.line_no
    """)


def _build_templates(con, miner: DrainMiner) -> None:
    tpl = miner.templates()
    if not tpl:
        return
    con.register("_lp_tpl", pd.DataFrame({"template_id": list(tpl), "template": list(tpl.values())}))
    try:
        con.execute("""
            INSERT INTO templates
            SELECT e.template_id, any_value(t.template), count(*), min(e.ts), max(e.ts),
                   CASE max(CASE e.level WHEN 'FATAL' THEN 4 WHEN 'ERROR' THEN 3 WHEN 'WARN' THEN 2
                                         WHEN 'DEBUG' THEN 0 ELSE 1 END)
                        WHEN 4 THEN 'FATAL' WHEN 3 THEN 'ERROR' WHEN 2 THEN 'WARN' WHEN 0 THEN 'DEBUG'
                        ELSE 'INFO' END
            FROM events e LEFT JOIN _lp_tpl t ON e.template_id = t.template_id
            GROUP BY e.template_id
        """)
    finally:
        con.unregister("_lp_tpl")


def _iso(v) -> str | None:
    return v.isoformat(sep=" ") if v is not None and hasattr(v, "isoformat") else (str(v) if v is not None else None)


def _profile(ctx, files_info: list[dict]) -> dict:
    con = ctx.con
    one = lambda sql, p=None: con.execute(sql, p or []).fetchone()[0]  # noqa: E731
    n_events = int(one("SELECT count(*) FROM events"))
    n_lines = sum(i["lines"] for i in files_info)
    n_cont = sum(i["continuation"] for i in files_info)
    n_skipped_lines = sum(i["skipped"] for i in files_info)
    ts_found = sum(i["ts_found"] for i in files_info)
    t0, t1 = con.execute("SELECT min(ts), max(ts) FROM events").fetchone()
    services = {k: int(v) for k, v in con.execute(
        "SELECT service, count(*) FROM events GROUP BY 1 ORDER BY 2 DESC").fetchall()}
    levels = {k: int(v) for k, v in con.execute(
        "SELECT level, count(*) FROM events GROUP BY 1 ORDER BY 2 DESC").fetchall()}
    top = [{"template_id": a, "template": b, "n": int(c), "max_level": d} for a, b, c, d in con.execute(
        "SELECT template_id, template, n, max_level FROM templates ORDER BY n DESC LIMIT 10").fetchall()]
    key = {"errors": int(one("SELECT count(*) FROM events WHERE level IN ('ERROR','FATAL')")),
           "errors_from_words": int(one("SELECT count(*) FROM events WHERE level IN ('ERROR','FATAL') "
                                        "AND level_inferred")),
           "warnings": int(one("SELECT count(*) FROM events WHERE level = 'WARN'"))}
    for name, pattern in KEY_EVENT_PATTERNS.items():
        key[name] = int(one("SELECT count(*) FROM events WHERE regexp_matches(message, ?)", [pattern]))
    n_lat, med_lat = con.execute("SELECT count(latency_ms), median(latency_ms) FROM events").fetchone()
    key["slow_requests"] = int(one("SELECT count(*) FROM events WHERE latency_ms >= 3 * ?", [med_lat])) \
        if n_lat else 0
    n_sess = int(one("SELECT count(DISTINCT session_id) FROM events"))
    sess_key = None
    if n_sess:
        sample = one("SELECT any_value(session_id) FROM events WHERE session_id IS NOT NULL")
        sess_key = "block" if str(sample).startswith("blk_") else "instance"
    formats: dict[str, int] = {}
    for i in files_info:
        formats[i["format"]] = formats.get(i["format"], 0) + 1
    return {
        "input": str(ctx.input_path) if ctx.input_path else None,
        "files": files_info,
        "formats": formats,
        "n_files": len(files_info),
        "n_lines": n_lines,
        "n_events": n_events,
        "n_continuation": n_cont,
        "n_skipped": n_skipped_lines + sum(1 for i in files_info if i["format"] == "skipped"),
        "parse_rate": round((n_events + n_cont) / n_lines, 4) if n_lines else 0.0,
        "ts_rate": round(ts_found / n_events, 4) if n_events else 0.0,
        "time_start": _iso(t0),
        "time_end": _iso(t1),
        "span_seconds": (t1 - t0).total_seconds() if t0 is not None and t1 is not None else 0.0,
        "services": services,
        "levels": levels,
        "n_templates": int(one("SELECT count(*) FROM templates")),
        "n_levels_guessed": int(one("SELECT count(*) FROM events WHERE level_inferred")),
        "top_templates": top,
        "key_events": key,
        "has_latency": bool(n_lat),
        "has_resources": bool(one("SELECT count(*) FROM metrics")),
        "n_sessions": n_sess,
        "session_key": sess_key,
        "notes": list(ctx.notes),
    }
