"""Robustness checks (ARCHITECTURE.md §9): `python -m logpulse check [--quick]`.

unseen     run unchanged on every log in data/unseen/ (never tuned on): no crash, parse rate >= 90 %
chaos      a folder of broken input (empty, binary, JSON lines, stack traces, no / shuffled timestamps, CRLF,
           non-UTF-8, a 10 MB line, mixed formats): the run finishes and skips what it can't read, with reasons
grounding  a run with the fake LLM injecting made-up numbers: 100 % rejected by the Verifier; every anomaly has
           >= 3 evidence lines or says "needs human review"
Each run uses its own temp database and artifacts folder, so the demo database is never touched.
"""
from __future__ import annotations

import json
import os
import tempfile
import time
from pathlib import Path
from typing import Callable

from .settings import ROOT, load_settings


def _run_isolated(path: Path, env: dict | None = None, inspect: Callable[[Path], dict] | None = None) -> dict:
    from .agents.graph import run_pipeline

    with tempfile.TemporaryDirectory(prefix="logpulse-check-") as tmp:
        db = Path(tmp) / "check.duckdb"
        overrides = {"LOGPULSE_DB": str(db), "LOGPULSE_ARTIFACTS": str(Path(tmp) / "artifacts"), **(env or {})}
        old = {k: os.environ.get(k) for k in overrides}
        os.environ.update(overrides)
        t0 = time.perf_counter()
        try:
            res = run_pipeline(path)
            prof = res.get("profile") or {}
            out = {"input": path.name, "ok": res["status"] == "ok", "crash": False, "status": res["status"],
                   "parse_rate": prof.get("parse_rate", 0.0), "ts_rate": prof.get("ts_rate", 0.0),
                   "events": prof.get("n_events", 0), "formats": prof.get("formats", {}),
                   "skipped": [f"{f['file']}: {f['note']}" for f in prof.get("files", []) if f.get("note")],
                   "anomalies": (res["summaries"].get("log_analysis") or {}).get("n_anomalies"),
                   "errors": res["errors"], "seconds": round(time.perf_counter() - t0, 2)}
            if inspect:
                out.update(inspect(db))
            return out
        except Exception as e:
            return {"input": path.name, "ok": False, "crash": True, "status": "crash", "parse_rate": 0.0,
                    "errors": [f"{type(e).__name__}: {e}"], "seconds": round(time.perf_counter() - t0, 2)}
        finally:
            for k, v in old.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v


def unseen(limit: int | None = None) -> list[dict]:
    files = sorted((ROOT / "data" / "unseen").glob("*.log"))
    return [_run_isolated(f) for f in (files[:limit] if limit else files)]


def make_chaos(base: Path) -> Path:
    """Write the broken-input folder used by the chaos check; returns its path."""
    d = Path(base) / "chaos"
    (d / "mixed").mkdir(parents=True, exist_ok=True)
    (d / "empty.log").write_bytes(b"")
    (d / "garbage.bin").write_bytes(bytes(range(256)) * 32)
    (d / "events.jsonl").write_text("\n".join(json.dumps(
        {"timestamp": f"2024-01-01T00:{m:02d}:00+05:30", "level": "ERROR" if m % 9 == 0 else "INFO", "service": "api",
         "message": f"request {m} took {m * 3} ms"}) for m in range(60)) + "\n", encoding="utf-8")
    trace: list[str] = []
    for i in range(30):
        trace += [f"2024-01-01 01:{i:02d}:00,000 ERROR [main] com.example.App: request failed",
                  "java.lang.IllegalStateException: bad state", "\tat com.example.App.run(App.java:10)",
                  "\tat com.example.App.main(App.java:5)", "Caused by: java.io.IOException: disk full", "\t... 2 more"]
    (d / "stacktrace.log").write_text("\n".join(trace) + "\n", encoding="utf-8")
    (d / "no_timestamps.log").write_text("\n".join(f"worker {i % 4} finished job {i}" for i in range(200)) + "\n")
    (d / "out_of_order.log").write_text("\n".join(
        f"2024-01-01 02:{(i * 37) % 60:02d}:{i % 60:02d} INFO shuffled line {i}" for i in range(120)) + "\n")
    (d / "crlf.log").write_bytes("\r\n".join(f"Jan  1 03:{i % 60:02d}:00 host app[{i}]: ok {i}"
                                             for i in range(100)).encode() + b"\r\n")
    (d / "latin1.log").write_bytes("\n".join(f"2024-01-01 04:00:{i % 60:02d} WARN café crème {i}"
                                             for i in range(80)).encode("latin-1") + b"\n")
    (d / "long_line.log").write_text("2024-01-01 05:00:00 INFO " + "x" * 10_000_000
                                     + "\n2024-01-01 05:00:01 INFO short line\n", encoding="utf-8")
    for name in ("OpenStack_2k.log", "HDFS_2k.log"):
        src = ROOT / "data" / "sample" / name
        if src.exists():
            lines = src.read_text(encoding="utf-8", errors="replace").splitlines()[:300]
            (d / "mixed" / name).write_text("\n".join(lines) + "\n", encoding="utf-8")
    return d


def chaos() -> dict:
    with tempfile.TemporaryDirectory(prefix="logpulse-chaos-") as tmp:
        d = make_chaos(Path(tmp))
        res = _run_isolated(d)
    res["input"] = "chaos folder (11 files)"
    res["ok"] = not res["crash"] and res["status"] == "ok" and res.get("events", 0) > 0
    return res


def _grounding_inspect(db: Path) -> dict:
    from . import store

    cfg = load_settings()
    v = store.read_df("SELECT verdict, count(*) AS n FROM verifier_log GROUP BY 1", path=db)
    verdicts = dict(zip(v["verdict"], v["n"].astype(int)))
    attempted = sum(n for k, n in verdicts.items() if k != "rules")
    rejected = verdicts.get("fallback", 0)
    a = store.read_df("SELECT evidence_line_nos, needs_review FROM anomalies WHERE NOT coalesce(is_normal_spike, false)",
                      path=db)
    short = [r for r in a.itertuples() if len(json.loads(r.evidence_line_nos)) < int(cfg["evidence"]["min_lines"])]
    texts = " ".join(store.read_df("SELECT narrative AS t FROM incidents", path=db)["t"].tolist()
                     + store.read_df("SELECT explanation AS t FROM predictions", path=db)["t"].tolist())
    return {"llm_attempts": attempted, "fake_rejected": rejected,
            "fake_rejected_rate": round(rejected / attempted, 3) if attempted else None,
            "anomalies_checked": len(a), "short_evidence_without_review": sum(1 for r in short if not r.needs_review),
            "fake_number_in_output": "97.3" in texts}


def grounding() -> dict:
    sample = ROOT / "data" / "sample" / "OpenStack_2k.log"
    res = _run_isolated(sample, env={"LLM_PROVIDER": "fake", "LOGPULSE_LLM_FAULT": "fake_numbers"},
                        inspect=_grounding_inspect)
    res["input"] = f"{sample.name} with the fake LLM inventing numbers"
    res["ok"] = (not res["crash"] and res.get("llm_attempts", 0) > 0 and res.get("fake_rejected_rate") == 1.0
                 and res.get("short_evidence_without_review") == 0 and not res.get("fake_number_in_output"))
    return res


def run(quick: bool = False) -> dict:
    rows = unseen(limit=4 if quick else None)
    ch, gr = chaos(), grounding()
    passed = [r for r in rows if r["status"] == "ok" and r["parse_rate"] >= 0.9]  # a partial run is a failure
    return {"unseen": rows, "chaos": ch, "grounding": gr,
            "summary": {"unseen_total": len(rows), "unseen_passed": len(passed),
                        "crashes": sum(1 for r in rows if r["crash"]) + int(ch["crash"]),
                        "partial_runs": sum(1 for r in rows if r["status"] == "partial"),
                        "chaos_ok": ch["ok"], "grounding_ok": gr["ok"]}}
