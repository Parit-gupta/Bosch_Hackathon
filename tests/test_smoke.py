"""Smoke tests: the demo commands keep working on every sample (CLAUDE.md §6)."""
import json
from pathlib import Path

import pytest

from logpulse import schema, store
from logpulse.agents.advisor_agent import answer
from logpulse.agents.graph import run_pipeline

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = sorted((ROOT / "data" / "sample").glob("*_2k.log"))


@pytest.mark.parametrize("sample", SAMPLES, ids=lambda p: p.stem)
def test_run_sample(sample, isolated_paths):
    res = run_pipeline(sample)
    assert res["status"] == "ok", res["errors"]

    run = store.read_df("SELECT * FROM runs").iloc[0]
    assert run["status"] == "ok"
    assert run["parse_rate"] >= 0.99
    assert store.read_df("SELECT count(*) AS n FROM events").iloc[0]["n"] >= 1900

    tables = set(store.read_df("SELECT table_name FROM information_schema.tables")["table_name"])
    assert set(schema.TABLES) <= tables

    trace = [json.loads(line) for line in Path(res["trace"]).read_text(encoding="utf-8").splitlines()]
    ended = {t["agent"] for t in trace if t.get("event") == "end"}
    assert {"log_analysis", "correlation", "prediction", "advisor"} <= ended

    findings = json.loads((isolated_paths / "artifacts" / "findings.json").read_text(encoding="utf-8"))
    assert findings["events"] >= 1900 and findings["summary"]


def test_ask_after_run():
    run_pipeline(ROOT / "data" / "sample" / "OpenStack_2k.log")
    r = answer("What should I do?")
    assert r["answer"]
    assert answer("delete the logs")["intent"] == "refused_action"
    assert answer("Why is payment-gateway at risk?")["intent"] == "unknown_service"
    assert answer("What happened on 2030-01-01?")["intent"] == "out_of_range"


def test_ask_without_run():
    assert answer("What's wrong?")["intent"] == "no_data"
