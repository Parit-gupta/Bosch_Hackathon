"""Run trace: one JSON line per agent step in artifacts/runs/<run_id>/trace.jsonl (read by the Agents page)."""
from __future__ import annotations

import json
import secrets
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .settings import artifacts_dir


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def new_run_id() -> str:
    return utcnow().strftime("%Y%m%dT%H%M%SZ") + "-" + secrets.token_hex(2)


def runs_dir() -> Path:
    return artifacts_dir() / "runs"


class Trace:
    def __init__(self, run_id: str):
        self.run_id = run_id
        self.dir = runs_dir() / run_id
        self.dir.mkdir(parents=True, exist_ok=True)
        self.path = self.dir / "trace.jsonl"

    def event(self, **fields: Any) -> None:
        record = {"ts": utcnow().isoformat(timespec="milliseconds"), "run_id": self.run_id, **fields}
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, default=str) + "\n")

    def mark_latest(self) -> None:
        (runs_dir() / "latest.txt").write_text(self.run_id, encoding="utf-8")


def latest_run_id() -> str | None:
    p = runs_dir() / "latest.txt"
    return p.read_text(encoding="utf-8").strip() if p.exists() else None


def read_trace(run_id: str | None = None) -> list[dict]:
    rid = run_id or latest_run_id()
    if not rid:
        return []
    p = runs_dir() / rid / "trace.jsonl"
    if not p.exists():
        return []
    return [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]
