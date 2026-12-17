"""Milestone 3: Correlation and Prediction agents fill incidents and predictions with explanations."""
import json
from pathlib import Path

from logpulse import recommend, store
from logpulse.agents.advisor_agent import answer
from logpulse.agents.graph import run_pipeline

ROOT = Path(__file__).resolve().parents[1]


def test_playbook_follows_signal_order():
    acts = recommend.actions_for(["max_latency_ms", "ram_pct"])
    assert acts[0]["pattern"] == "latency_increase"


def test_incidents_and_predictions_on_bgl():
    res = run_pipeline(ROOT / "data" / "sample" / "BGL_2k.log")
    assert res["status"] == "ok", res["errors"]
    incs = store.read_df("SELECT * FROM incidents")
    assert len(incs) >= 1
    for r in incs.itertuples():
        assert r.root_cause_candidate in json.loads(r.services)
        assert 0.5 <= r.confidence <= 0.95 and r.narrative
        cx = json.loads(r.context)  # ranked candidates + labelled, weighted evidence graph
        ids = set(json.loads(r.anomaly_ids))
        assert cx["candidates"] and {c["anomaly_id"] for c in cx["candidates"]} <= ids
        assert [c["score"] for c in cx["candidates"]] == sorted((c["score"] for c in cx["candidates"]), reverse=True)
        for e in cx["graph"]["edges"]:
            assert {e["from"], e["to"]} <= ids and 0.5 <= e["weight"] <= 0.95 and e["label"]
    preds = store.read_df("SELECT * FROM predictions")
    services = set(store.read_df("SELECT DISTINCT service FROM windows")["service"])
    assert services <= set(preds["service"])  # every service gets a health rating
    assert set(preds["risk"]) <= {"H", "M", "L"}
    assert all(json.loads(a) for a in preds["actions"])
    for r in preds.itertuples():  # the risk breakdown adds up to the score; weights add up to 100
        facs = json.loads(r.drivers)["factors"]
        assert abs(sum(f["points"] for f in facs) - r.risk_score) < 0.15
        assert all(0 < f["value"] <= 1 and abs(f["points"] - f["weight"] * f["value"]) < 0.06 for f in facs)
    from logpulse.settings import load_settings
    assert sum(v["weight"] for v in load_settings()["risk"]["weights"].values()) == 100
    assert answer("What is the root cause?")["intent"] == "root_cause"
