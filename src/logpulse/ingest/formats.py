"""Line formats: known regexes (OpenStack, HDFS, BGL, syslog, JSON lines, CSV) plus a generic fallback.

Every parser takes (line, file_stem) and returns a record dict or None:
  ts (naive UTC datetime or None), level, service, host, component, content (the message part).
The generic fallback never returns None for a non-empty line.
"""
from __future__ import annotations

import csv
import io
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Callable

LEVEL_MAP = {
    "FATAL": "FATAL", "FAILURE": "FATAL", "CRITICAL": "FATAL", "CRIT": "FATAL", "EMERG": "FATAL",
    "EMERGENCY": "FATAL", "ALERT": "FATAL", "PANIC": "FATAL",
    "SEVERE": "ERROR", "ERROR": "ERROR", "ERR": "ERROR",
    "WARNING": "WARN", "WARN": "WARN",
    "NOTICE": "INFO", "INFO": "INFO", "INFORMATION": "INFO", "INFORMATIONAL": "INFO",
    "DEBUG": "DEBUG", "TRACE": "DEBUG", "VERBOSE": "DEBUG", "FINE": "DEBUG", "FINER": "DEBUG", "FINEST": "DEBUG",
}
LEVEL_RANK = {"DEBUG": 0, "INFO": 1, "WARN": 2, "ERROR": 3, "FATAL": 4}
RANK_LEVEL = {v: k for k, v in LEVEL_RANK.items()}

LEVEL_TOKEN_RE = re.compile(
    r"(?<![\w-])(FATAL|Fatal|CRITICAL|Critical|SEVERE|Severe|ERROR|Error|ERR|WARNING|Warning|WARN|Warn|"
    r"NOTICE|Notice|INFO|Info|DEBUG|Debug|TRACE|Trace)(?![\w-])"
)
KEYWORD_LEVELS = [
    (re.compile(r"\b(fatal|panic|crash(ed|es)?)\b", re.I), "FATAL"),
    (re.compile(r"\b(error|errors|exception|fail(ed|s|ure)?|denied|refused|unable|cannot|invalid|"
                r"timed out|timeout|unreachable|abort(ed)?)\b", re.I), "ERROR"),
    (re.compile(r"\b(warn(ing)?|deprecated|retry(ing)?|slow)\b", re.I), "WARN"),
]
MONTHS = {m: i for i, m in enumerate(
    ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"], start=1)}
MON = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)"
NO_YEAR = 2000  # formats without a year (syslog, time-only) get a fixed one; order is what matters


def norm_level(raw: str | None) -> str | None:
    return LEVEL_MAP.get(raw.strip().upper()) if raw else None


def infer_level(text: str) -> str:
    for regex, level in KEYWORD_LEVELS:
        if regex.search(text):
            return level
    return "INFO"


def level_of(raw, text: str) -> tuple[str, bool]:
    """(level, guessed). The program's own level when it wrote one we recognise; otherwise a guess from words.
    Guessed levels are kept for display but never vote in detection (DECISIONS.md)."""
    lv = norm_level(str(raw)) if raw is not None else None
    return (lv, False) if lv else (infer_level(text), True)


# Apache / nginx error-log style: "[error]", "[notice]" (a standard format, so these are real levels)
BRACKET_LEVEL_RE = re.compile(r"\[(emerg|alert|crit|critical|error|warn|warning|notice|info|debug)\]", re.I)


def _frac(f: str | None) -> int:
    return int((f or "0")[:6].ljust(6, "0"))


def _to_utc(dt: datetime, tz: str | None) -> datetime:
    if not tz:
        return dt
    if tz == "Z":
        return dt
    sign = 1 if tz[0] == "+" else -1
    digits = tz[1:].replace(":", "")
    offset = timedelta(hours=int(digits[:2]), minutes=int(digits[2:4] or 0))
    return dt - sign * offset


# ---------------------------------------------------------------- generic timestamps
def _ts_iso(m):
    d = m.groupdict()
    dt = datetime(int(d["y"]), int(d["mo"]), int(d["d"]), int(d["h"]), int(d["mi"]), int(d["s"]), _frac(d.get("f")))
    return _to_utc(dt, d.get("tz"))


def _ts_ctime(m):
    d = m.groupdict()
    return datetime(int(d["y"]), MONTHS[d["mon"]], int(d["d"]), int(d["h"]), int(d["mi"]), int(d["s"]))


def _ts_clf(m):
    d = m.groupdict()
    dt = datetime(int(d["y"]), MONTHS[d["mon"]], int(d["d"]), int(d["h"]), int(d["mi"]), int(d["s"]))
    return _to_utc(dt, d.get("tz"))


def _ts_yy(m):
    d = m.groupdict()
    return datetime(2000 + int(d["y"]), int(d["mo"]), int(d["d"]), int(d["h"]), int(d["mi"]), int(d["s"]))


def _ts_us(m):
    d = m.groupdict()
    return datetime(int(d["y"]), int(d["mo"]), int(d["d"]), int(d["h"]), int(d["mi"]), int(d["s"]))


def _ts_compact(m):
    d = m.groupdict()
    return datetime(int(d["y"]), int(d["mo"]), int(d["d"]), int(d["h"]), int(d["mi"]), int(d["s"]), _frac(d.get("f")))


def _ts_syslog(m):
    d = m.groupdict()
    return datetime(NO_YEAR, MONTHS[d["mon"]], int(d["d"]), int(d["h"]), int(d["mi"]), int(d["s"]))


def _ts_mmdd(m):
    d = m.groupdict()
    return datetime(NO_YEAR, int(d["mo"]), int(d["d"]), int(d["h"]), int(d["mi"]), int(d["s"]), _frac(d.get("f")))


def _ts_epoch(m):
    d = m.groupdict()
    if d.get("ms"):
        return datetime.fromtimestamp(int(d["ms"]) / 1000, tz=timezone.utc).replace(tzinfo=None)
    return datetime.fromtimestamp(int(d["sec"]), tz=timezone.utc).replace(tzinfo=None)


def _ts_time(m):
    d = m.groupdict()
    return datetime(NO_YEAR, 1, 1, int(d["h"]), int(d["mi"]), int(d["s"]), _frac(d.get("f")))


TS_PATTERNS: list[tuple[re.Pattern, Callable]] = [
    (re.compile(r"(?<!\d)(?P<y>\d{4})[-/.](?P<mo>\d{2})[-/.](?P<d>\d{2})[ T](?P<h>\d{2}):(?P<mi>\d{2}):(?P<s>\d{2})"
                r"(?:[.,](?P<f>\d{1,9}))?\s?(?P<tz>Z|[+-]\d{2}:?\d{2})?"), _ts_iso),
    (re.compile(rf"(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun) (?P<mon>{MON}) +(?P<d>\d{{1,2}}) (?P<h>\d{{2}}):(?P<mi>\d{{2}}):(?P<s>\d{{2}})"
                r"(?:\.\d+)? (?P<y>\d{4})"), _ts_ctime),
    (re.compile(rf"(?P<d>\d{{2}})/(?P<mon>{MON})/(?P<y>\d{{4}}):(?P<h>\d{{2}}):(?P<mi>\d{{2}}):(?P<s>\d{{2}})"
                r"(?: (?P<tz>[+-]\d{4}))?"), _ts_clf),
    (re.compile(r"(?<![\d/])(?P<y>\d{2})/(?P<mo>\d{2})/(?P<d>\d{2}) (?P<h>\d{2}):(?P<mi>\d{2}):(?P<s>\d{2})"), _ts_yy),
    (re.compile(r"(?<![\d/])(?P<mo>\d{1,2})/(?P<d>\d{1,2})/(?P<y>\d{4})[ ,T]+(?P<h>\d{1,2}):(?P<mi>\d{2}):(?P<s>\d{2})"), _ts_us),
    (re.compile(r"(?<!\d)(?P<y>(?:19|20)\d{2})(?P<mo>\d{2})(?P<d>\d{2})[-T ]?(?P<h>\d{1,2}):(?P<mi>\d{1,2}):(?P<s>\d{1,2})"
                r"(?:[:.,](?P<f>\d{1,6}))?"), _ts_compact),
    (re.compile(rf"(?P<mon>{MON})\s+(?P<d>\d{{1,2}})\s+(?P<h>\d{{2}}):(?P<mi>\d{{2}}):(?P<s>\d{{2}})"), _ts_syslog),
    (re.compile(r"(?<![\d-])(?P<mo>\d{2})-(?P<d>\d{2})\s+(?P<h>\d{2}):(?P<mi>\d{2}):(?P<s>\d{2})(?:\.(?P<f>\d{1,6}))?"), _ts_mmdd),
    (re.compile(r"(?<![\d.])(?:(?P<ms>1\d{12})|(?P<sec>1\d{9}))(?![\d])"), _ts_epoch),
    (re.compile(r"(?<![\d:])(?P<h>[01]\d|2[0-3]):(?P<mi>[0-5]\d):(?P<s>[0-5]\d)(?:[.,](?P<f>\d{1,6}))?(?![\d:])"), _ts_time),
]
TS_SEARCH_CHARS = 120


FULL_DATE_RE = re.compile(r"(?<!\d)(?P<y>(?:19|20)\d{2})[.\-/](?P<mo>\d{2})[.\-/](?P<d>\d{2})(?!\d)")
NO_YEAR_CONVS = {_ts_syslog, _ts_mmdd, _ts_time}


def find_timestamp(line: str) -> tuple[datetime | None, int]:
    """Return (timestamp, end position) for the first recognisable timestamp near the start of the line.

    A match without a year (syslog "Nov 9 12:01:01", time-only) borrows the date from a full date elsewhere in the
    head of the line (e.g. Thunderbird's "2005.11.09"), so dates stay real when the line carries one.
    """
    head = line[:TS_SEARCH_CHARS]
    for regex, conv in TS_PATTERNS:
        m = regex.search(head)
        if m:
            try:
                ts = conv(m)
            except (ValueError, OverflowError, OSError, KeyError):
                continue
            if conv in NO_YEAR_CONVS:
                d = FULL_DATE_RE.search(head)
                if d:
                    try:
                        ts = ts.replace(year=int(d["y"]), month=int(d["mo"]), day=int(d["d"]))
                    except ValueError:
                        pass
            return ts, m.end()
    return None, 0


# ---------------------------------------------------------------- known formats
OPENSTACK_RE = re.compile(
    r"^(?P<logrecord>\S+\.log\S*)\s+(?P<date>\d{4}-\d{2}-\d{2})\s+(?P<time>\d{2}:\d{2}:\d{2}(?:\.\d+)?)\s+"
    r"(?P<pid>\d+)\s+(?P<level>[A-Z]+)\s+(?P<component>\S+)(?:\s+(?:\[(?P<addr>[^\]]*)\]\s*)?(?P<content>.*))?$"
)
HDFS_RE = re.compile(
    r"^(?P<date>\d{6})\s+(?P<time>\d{6})\s+(?P<pid>\d+)\s+(?P<level>[A-Z]+)\s+(?P<component>[^\s:]+):\s+(?P<content>.*)$"
)
BGL_RE = re.compile(
    r"^(?P<label>\S+)\s+(?P<epoch>\d{9,11})\s+(?P<date>\d{4}\.\d{2}\.\d{2})\s+(?P<node>\S+)\s+"
    r"(?P<time>\d{4}-\d{2}-\d{2}-\d{2}\.\d{2}\.\d{2}\.\d+)\s+(?P<noderepeat>\S+)\s+(?P<type>\S+)\s+"
    r"(?P<component>\S+)\s+(?P<level>[A-Z]+)\s+(?P<content>.*)$"
)
SYSLOG_RE = re.compile(
    rf"^(?P<mon>{MON})\s+(?P<d>\d{{1,2}})\s+(?P<time>\d{{2}}:\d{{2}}:\d{{2}})\s+(?P<host>\S+)\s+"
    r"(?P<component>[^\s:\[]+(?:\([^)]*\))?)(?:\[(?P<pid>\d+)\])?:\s?(?P<content>.*)$"
)


def _openstack(line: str, stem: str) -> dict | None:
    m = OPENSTACK_RE.match(line)
    if not m:
        return None
    d = m.groupdict()
    try:
        ts = datetime.fromisoformat(f"{d['date']} {d['time']}")
    except ValueError:
        return None
    content = d["content"] or ""
    level, guessed = level_of(d["level"], content)
    return {"ts": ts, "level": level, "level_inferred": guessed,
            "service": d["logrecord"].split(".log")[0], "host": None, "component": d["component"],
            "content": content or d["component"]}


def _hdfs(line: str, stem: str) -> dict | None:
    m = HDFS_RE.match(line)
    if not m:
        return None
    d = m.groupdict()
    try:
        ts = datetime.strptime(d["date"] + d["time"], "%y%m%d%H%M%S")
    except ValueError:
        return None
    level, guessed = level_of(d["level"], d["content"])
    return {"ts": ts, "level": level, "level_inferred": guessed,
            "service": d["component"].split("$")[0], "host": None, "component": d["component"],
            "content": d["content"]}


def _bgl(line: str, stem: str) -> dict | None:
    m = BGL_RE.match(line)
    if not m:
        return None
    d = m.groupdict()  # the label column is dropped on purpose: labels are for evaluate.py only
    try:
        ts = datetime.strptime(d["time"], "%Y-%m-%d-%H.%M.%S.%f")
    except ValueError:
        return None
    level, guessed = level_of(d["level"], d["content"])
    return {"ts": ts, "level": level, "level_inferred": guessed,
            "service": d["component"], "host": d["node"], "component": f"{d['type']} {d['component']}",
            "content": d["content"]}


def _syslog(line: str, stem: str) -> dict | None:
    m = SYSLOG_RE.match(line)
    if not m:
        return None
    d = m.groupdict()
    try:
        ts = datetime(NO_YEAR, MONTHS[d["mon"]], int(d["d"]), *map(int, d["time"].split(":")))
    except ValueError:
        return None
    # syslog lines carry no level: it is always a guess from words
    return {"ts": ts, "level": infer_level(d["content"]), "level_inferred": True,
            "service": d["component"].split("(")[0], "host": d["host"], "component": d["component"],
            "content": d["content"]}


JSON_KEYS = {
    "ts": ["timestamp", "@timestamp", "ts", "time", "datetime", "date", "asctime", "eventTime"],
    "level": ["level", "severity", "lvl", "loglevel", "log_level", "levelname"],
    "content": ["message", "msg", "log", "text", "event", "body"],
    "service": ["service", "service_name", "app", "application", "logger", "component", "source", "name"],
    "host": ["host", "hostname", "node", "instance"],
}


def _pick(obj: dict, keys: list[str]):
    for k in keys:
        if k in obj and obj[k] not in (None, ""):
            return obj[k]
    return None


def parse_any_ts(value) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        v = float(value)
        if v > 1e12:
            v /= 1000.0
        try:
            return datetime.fromtimestamp(v, tz=timezone.utc).replace(tzinfo=None)
        except (OverflowError, OSError, ValueError):
            return None
    ts, _ = find_timestamp(str(value))
    return ts


def _jsonl(line: str, stem: str) -> dict | None:
    s = line.strip()
    if not s.startswith("{"):
        return None
    try:
        obj = json.loads(s)
    except ValueError:
        return None
    if not isinstance(obj, dict):
        return None
    content = _pick(obj, JSON_KEYS["content"])
    raw_level = _pick(obj, JSON_KEYS["level"])
    content = str(content) if content is not None else s
    level, guessed = level_of(raw_level, content)
    return {"ts": parse_any_ts(_pick(obj, JSON_KEYS["ts"])), "level": level, "level_inferred": guessed,
            "service": str(_pick(obj, JSON_KEYS["service"]) or stem), "host": _pick(obj, JSON_KEYS["host"]),
            "component": None, "content": content}


def generic(line: str, stem: str) -> dict:
    """Fallback that never fails: timestamp regex set + level regex + the rest as the message."""
    ts, end = find_timestamp(line)
    rest = line[end:] if end else line
    m = BRACKET_LEVEL_RE.search(rest[:150]) or LEVEL_TOKEN_RE.search(rest[:150])
    level, guessed = level_of(m.group(1) if m else None, line)
    content = rest[m.end():] if m else rest
    content = content.lstrip(" :-]|\t") or line
    return {"ts": ts, "level": level, "level_inferred": guessed, "service": stem, "host": None,
            "component": None, "content": content}


@dataclass
class Format:
    name: str
    parse: Callable[[str, str], dict | None]
    meta: dict = field(default_factory=dict)


KNOWN = [Format("openstack", _openstack), Format("hdfs", _hdfs), Format("bgl", _bgl),
         Format("syslog", _syslog), Format("jsonl", _jsonl)]
GENERIC = Format("generic", lambda line, stem: generic(line, stem))


# ---------------------------------------------------------------- CSV
CSV_TS = {"timestamp", "time", "ts", "datetime", "date", "@timestamp"}
CSV_MSG = {"message", "msg", "content", "log", "text", "event"}
CSV_LEVEL = {"level", "severity", "loglevel", "log_level", "levelname"}
CSV_SERVICE = {"service", "component", "app", "application", "source", "logger"}


def csv_format(header_line: str) -> Format | None:
    try:
        dialect = csv.Sniffer().sniff(header_line, delimiters=",;\t|")
    except csv.Error:
        return None
    cols = [c.strip().lower() for c in next(csv.reader([header_line], dialect))]
    idx = {name: i for i, name in enumerate(cols)}
    ts_col = next((idx[c] for c in cols if c in CSV_TS), None)
    msg_col = next((idx[c] for c in cols if c in CSV_MSG), None)
    if ts_col is None or msg_col is None:
        return None
    lvl_col = next((idx[c] for c in cols if c in CSV_LEVEL), None)
    svc_col = next((idx[c] for c in cols if c in CSV_SERVICE), None)
    date_col = idx.get("date") if cols[ts_col] == "time" and "date" in idx else None

    def parse(line: str, stem: str) -> dict | None:
        if line.strip() == header_line.strip():
            return {"header": True}
        try:
            row = next(csv.reader(io.StringIO(line), dialect))
        except (csv.Error, StopIteration):
            return None
        if len(row) <= max(ts_col, msg_col):
            return None
        ts_text = row[ts_col] if date_col is None else f"{row[date_col]} {row[ts_col]}"
        content = row[msg_col]
        raw_level = row[lvl_col] if lvl_col is not None and lvl_col < len(row) else None
        level, guessed = level_of(raw_level, content)
        return {"ts": parse_any_ts(ts_text), "level": level, "level_inferred": guessed,
                "service": (row[svc_col] if svc_col is not None and svc_col < len(row) and row[svc_col] else stem),
                "host": None, "component": None, "content": content}

    return Format("csv", parse, {"columns": cols})


# ---------------------------------------------------------------- per-line detection (Live page upload preview)
def detect_lines(lines: list[str], max_lines: int = 20000) -> dict:
    """Guess each line's format with the same parsers the pipeline uses, so a pasted or uploaded log can be checked
    before it is sent (idea from Parit's repo). Confidence per line: 1.0 a known format parsed it with a timestamp,
    0.7 a known format without a timestamp, 0.5 only a timestamp was found (generic fallback), 0 nothing usable.
    Returns per-format counts and mean confidence, the majority format and whether the input looks mixed."""
    rows: dict[str, dict] = {}
    n = 0
    for raw in lines[:max_lines]:
        s = raw.rstrip("\r\n")
        if not s.strip():
            continue
        n += 1
        name, conf = "unrecognised", 0.0
        for fmt in KNOWN:
            rec = fmt.parse(s, "upload")
            if rec is not None:
                name, conf = fmt.name, (1.0 if rec.get("ts") else 0.7)
                break
        else:
            if find_timestamp(s)[0] is not None:
                name, conf = "generic (timestamp + text)", 0.5
        r = rows.setdefault(name, {"format": name, "lines": 0, "conf_sum": 0.0, "example": s[:160]})
        r["lines"] += 1
        r["conf_sum"] += conf
    table = sorted(({"format": r["format"], "lines": r["lines"], "share": round(r["lines"] / n, 3) if n else 0.0,
                     "mean_confidence": round(r["conf_sum"] / r["lines"], 2), "example": r["example"]}
                    for r in rows.values()), key=lambda r: -r["lines"])
    major = table[0]["format"] if table else None
    return {"lines": n, "formats": table, "majority": major,
            "mixed": len([r for r in table if r["share"] >= 0.1]) > 1,
            "unrecognised": next((r["lines"] for r in table if r["format"] == "unrecognised"), 0),
            "truncated": len(lines) > max_lines}
