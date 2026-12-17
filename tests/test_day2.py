"""Day 2: zoom handoff, incident context and timeline, risk patterns, Advisor metric questions."""
import json
from pathlib import Path

from logpulse import store, trace
from logpulse.agents.advisor_agent import answer
from logpulse.agents.graph import run_pipeline

ROOT = Path(__file__).resolve().parents[1]


def test_zoom_handoff_and_enrichment_on_bgl():
    res = run_pipeline(ROOT / "data" / "sample" / "BGL_2k.log")
    assert res["status"] == "ok", res["errors"]
    steps = [t["agent"] for t in trace.read_trace(res["run_id"]) if t.get("event") == "end"]
    assert "zoom" in steps and steps.count("correlation") == 2  # correlation -> zoom -> correlation
    zoom = next(t for t in trace.read_trace(res["run_id"]) if t.get("agent") == "zoom" and t.get("event") == "end")
    assert 1 <= zoom["outputs"]["zoomed"] <= 3
    incs = store.read_df("SELECT * FROM incidents")
    narratives = " ".join(incs["narrative"])
    assert "Zoom (" in narratives
    cx = json.loads(incs.iloc[0]["context"])
    assert {"components", "versions", "environment", "dependencies"} <= set(cx)
    tl = json.loads(incs.iloc[0]["timeline"])
    assert tl[0]["first_line"]["file"] == "BGL_2k.log"
    preds = store.read_df("SELECT drivers FROM predictions")
    assert all("risk_patterns" in json.loads(d) for d in preds["drivers"])


def test_metric_question_on_openstack_sample():
    run_pipeline(ROOT / "data" / "sample" / "OpenStack_2k.log")
    r = answer("Why is CPU high?")
    assert r["intent"] == "metric" and "CPU" in r["answer"]
    assert answer("Why is the disk full?")["intent"] == "metric"
