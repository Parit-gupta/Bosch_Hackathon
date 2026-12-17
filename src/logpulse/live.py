"""Live mode: logs arrive over HTTP (api.py) instead of as a file path, and all four agents re-run on them.

How it works (micro-batch, so every number still comes from the same tested pipeline):
1. POST /api/logs appends the lines to a spool file per source under data/live/spool/ (one write per batch,
   under a lock, so a file never holds half a batch).
2. Every `live.interval_s` seconds, if new lines arrived, the spool is copied to data/live/snapshot/ and
   run_pipeline() analyses the snapshot: Log Analysis -> Correlation -> (zoom) -> Prediction -> Advisor.
3. The database is published atomically, so the API and the dashboard keep reading the previous run meanwhile.
"""
from __future__ import annotations

import json
import re
import shutil
import threading
import time
from pathlib import Path
from typing import Any

from .settings import live_dir, load_settings
from .sysinfo import peak_mb
from .trace import utcnow

SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")
ALLOWED_EXT = (".log", ".txt", ".jsonl", ".csv", ".out")


class SourceError(ValueError):
    """A source name the spool can't accept."""


def safe_source(name: str, default_ext: str = ".log") -> str:
    """Client-chosen source name -> a safe spool file name (no paths, no label files)."""
    base = SAFE_NAME_RE.sub("_", Path(str(name or "").replace("\\", "/")).name).lstrip("._")[:80]
    if not base:
        raise SourceError("source must be a name like 'nova-api.log'")
    if "label" in base.lower():
        raise SourceError("source names containing 'label' are reserved for evaluation labels and are never analysed")
    if not base.lower().endswith(ALLOWED_EXT):
        base += default_ext
    return base


class LiveSpool:
    def __init__(self, root: Path | None = None, db: str | Path | None = None, interval_s: float | None = None):
        cfg = load_settings()["live"]
        self.root = Path(root) if root else live_dir()
        self.spool = self.root / "spool"
        self.snapshot = self.root / "snapshot"
        self.spool.mkdir(parents=True, exist_ok=True)
        self.db = db
        self.interval_s = float(cfg["interval_s"] if interval_s is None else interval_s)
        self.max_lines = int(cfg["max_lines_per_request"])
        self._lock = threading.Lock()  # spool files + counters
        self._run_lock = threading.Lock()  # one analysis at a time
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.counts: dict[str, int] = {p.name: _count_lines(p) for p in sorted(self.spool.iterdir()) if p.is_file()}
        self.received_total = sum(self.counts.values())
        self.analyzed_total = 0
        self.last_received_at: str | None = None
        self.running = False
        self.runs: list[dict] = []  # recent analysis summaries, newest last
        self.last_error: str | None = None

    # ------------------------------------------------------------------ ingest
    def append(self, source: str, lines: list[str]) -> dict:
        name = safe_source(source)
        clean: list[str] = []
        for item in lines:
            clean += str(item).replace("\r\n", "\n").replace("\r", "\n").split("\n")
        while clean and clean[-1] == "":
            clean.pop()
        if len(clean) > self.max_lines:
            raise SourceError(f"at most {self.max_lines} lines per request (got {len(clean)}); send smaller batches")
        if not clean:
            return {"source": name, "accepted": 0, **self._counters()}
        with self._lock:
            with open(self.spool / name, "a", encoding="utf-8", newline="\n") as f:
                f.write("\n".join(clean) + "\n")
            self.counts[name] = self.counts.get(name, 0) + len(clean)
            self.received_total += len(clean)
            self.last_received_at = utcnow().isoformat(timespec="seconds")
        return {"source": name, "accepted": len(clean), **self._counters()}

    def append_events(self, source: str, events: list[dict]) -> dict:
        """Structured events (JSON objects) become JSON lines; the jsonl parser reads ts/level/service/message."""
        name = safe_source(source, default_ext=".jsonl")
        if not name.endswith(".jsonl"):
            name = Path(name).stem + ".jsonl"
        return self.append(name, [json.dumps(e, default=str) for e in events])

    def _counters(self) -> dict:
        return {"received_total": self.received_total, "pending_lines": self.received_total - self.analyzed_total}

    # ------------------------------------------------------------------ analysis
    def pending(self) -> int:
        return self.received_total - self.analyzed_total

    def analyze(self, force: bool = False) -> dict | None:
        """Snapshot the spool and run all agents on it. Returns the run summary, or None if nothing new."""
        from .agents.graph import run_pipeline

        with self._run_lock:
            if not force and self.pending() <= 0:
                return None
            with self._lock:
                if not self.counts:
                    return None
                if self.snapshot.exists():
                    shutil.rmtree(self.snapshot)
                self.snapshot.mkdir(parents=True)
                for name in self.counts:
                    shutil.copyfile(self.spool / name, self.snapshot / name)
                upto = self.received_total
            self.running = True
            t0 = time.perf_counter()
            try:
                res = run_pipeline(self.snapshot, db=self.db)
                self.last_error = None
            except Exception as e:  # keep the server alive; /api/status shows it
                self.last_error = f"{type(e).__name__}: {e}"
                self.running = False
                return {"status": "failed", "error": self.last_error}
            self.running = False
            self.analyzed_total = upto
            s = res.get("summaries") or {}
            summary = {
                "run_id": res["run_id"], "status": res["status"], "errors": res["errors"],
                "finished_at": utcnow().isoformat(timespec="seconds"), "seconds": round(time.perf_counter() - t0, 1),
                "lines_analyzed": upto, "events": (res.get("profile") or {}).get("n_events"),
                "anomalies": (s.get("log_analysis") or {}).get("n_anomalies"),
                "incidents": (s.get("correlation") or {}).get("n_incidents"),
                "predictions": (s.get("prediction") or {}).get("predictions", [])[:3],
                "whats_wrong": (s.get("advisor") or {}).get("whats_wrong"),
            }
            self.runs = (self.runs + [summary])[-20:]
            return summary

    def status(self) -> dict:
        with self._lock:
            sources = dict(self.counts)
        return {"sources": sources, **self._counters(), "analyzed_lines": self.analyzed_total,
                "last_received_at": self.last_received_at, "analysis_running": self.running,
                "interval_s": self.interval_s, "last_run": self.runs[-1] if self.runs else None,
                "recent_runs": self.runs[-5:], "last_error": self.last_error, "peak_memory_mb": peak_mb()}

    # ------------------------------------------------------------------ background loop
    def start(self) -> None:
        if self.interval_s <= 0 or self._thread is not None:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="logpulse-live", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=self.interval_s + 60)
            self._thread = None

    def _loop(self) -> None:
        while not self._stop.wait(self.interval_s):
            if self.pending() > 0:
                self.analyze()

    def reset(self) -> None:
        """Start a fresh stream (serve --fresh): remove spooled lines; the published database is left alone."""
        with self._run_lock, self._lock:
            for p in (self.spool, self.snapshot):
                if p.exists():
                    shutil.rmtree(p)
            self.spool.mkdir(parents=True, exist_ok=True)
            self.counts, self.received_total, self.analyzed_total, self.runs = {}, 0, 0, []


def _count_lines(path: Path) -> int:
    with open(path, "rb") as f:
        return sum(chunk.count(b"\n") for chunk in iter(lambda: f.read(1 << 20), b""))


def jsonable(x: Any) -> Any:
    return json.loads(json.dumps(x, default=str))
