"""RunContext: what every agent node receives besides the LangGraph state (connection, settings, trace, budget)."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pandas as pd

from .trace import Trace, utcnow


@dataclass
class RunContext:
    run_id: str
    con: Any  # duckdb connection on the temp database
    settings: dict
    trace: Trace
    input_path: Path | None = None
    window_s: float | None = None  # --window override
    workers: int | None = None  # --workers override for PLPE (None = adaptive)
    llm_calls: int = 0
    verifier_rows: list[dict] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    profile: dict = field(default_factory=dict)  # dataset profile from ingest
    window_info: dict = field(default_factory=dict)  # window size + baseline chosen by features.build
    zoom_results: dict = field(default_factory=dict)  # incident key -> refined onsets (Log Analysis zoom step)

    def q(self, sql: str, params: list | None = None) -> pd.DataFrame:
        return self.con.execute(sql, params or []).df()

    def log_verdict(self, agent: str, kind: str, verdict: str, rejected: list[str], source: str) -> None:
        row = {
            "run_id": self.run_id, "ts": utcnow(), "agent": agent, "kind": kind, "verdict": verdict,
            "rejected_tokens": json.dumps(rejected), "text_source": source,
        }
        self.verifier_rows.append(row)
        self.trace.event(agent="verifier", event="verdict", checked_for=agent, kind=kind,
                         verdict=verdict, rejected=rejected, source=source)

    def flush_verifier_log(self) -> None:
        from .store import insert_df

        if self.verifier_rows:
            insert_df(self.con, "verifier_log", pd.DataFrame(self.verifier_rows))
            self.verifier_rows.clear()
