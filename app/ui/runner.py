"""Run pipeline from the UI: `python -m logpulse run` in its own process, progress read live from the run's trace.

A separate process (not a thread) keeps the dashboard responsive: the analysis can't hold the server's CPU or
interpreter lock, so page changes and the live progress keep working while it runs.
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from logpulse.settings import ROOT
from logpulse.trace import new_run_id

_JOBS: dict[str, dict] = {}  # module level: survives Streamlit reruns within the server process


def start(path: str) -> str:
    rid = new_run_id()
    log = Path(tempfile.gettempdir()) / f"logpulse-run-{rid}.log"
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src") + os.pathsep + os.environ.get("PYTHONPATH", "")}
    fh = open(log, "w", encoding="utf-8")
    proc = subprocess.Popen([sys.executable, "-m", "logpulse", "run", path, "--run-id", rid], cwd=str(ROOT),
                            env=env, stdout=fh, stderr=subprocess.STDOUT)
    _JOBS[rid] = {"status": "running", "path": path, "started": time.time(), "error": None, "proc": proc,
                  "log": log, "fh": fh}
    return rid


def job(rid: str | None) -> dict | None:
    j = _JOBS.get(rid) if rid else None
    if j and j["status"] == "running":
        code = j["proc"].poll()
        if code is not None:
            j["fh"].close()
            text = j["log"].read_text(encoding="utf-8", errors="replace") if j["log"].exists() else ""
            j["seconds"] = round(time.time() - j["started"], 1)
            if code == 0:
                j["status"] = "partial" if "status=partial" in text else "done"
            else:
                j["status"] = "failed"
                j["error"] = (text.strip().splitlines() or [f"exit code {code}"])[-1][:300]
    return j
