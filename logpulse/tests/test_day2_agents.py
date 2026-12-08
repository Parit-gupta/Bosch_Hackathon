"""Part 6 & Gate tests for Day 2 agents (RCA, Risk, Recommendations, Incident Advisor)."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pyarrow.parquet as pq
import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = PROJECT_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from logpulse.agents import (
    IncidentAdvisorAgent,
    compute_entity_risk_scores,
    evaluate_hdfs_risk_and_earliness,
    forecast_metric_threshold,
    investigate_anomaly,
    recommend_actions,
)
from logpulse.common.io import PROCESSED_DIR


def _sample_anomaly_id(ds: str, prefer_entity: bool = False) -> str:
    df = pq.read_table(PROCESSED_DIR / ds / "anomaly_results.parquet").to_pandas()
    if prefer_entity:
        sub = df[df["entity_id"].notna()]
        if not sub.empty:
            df = sub
    row = df.sort_values(["anomaly_score", "rule_override"], ascending=[False, False]).iloc[0]
    return str(row["anomaly_id"])


def test_day2_gate_hdfs_openstack_linux_end_to_end() -> None:
    targets = {
        "hdfs": _sample_anomaly_id("hdfs", prefer_entity=True),
        "openstack": _sample_anomaly_id("openstack", prefer_entity=True),
        "linux": _sample_anomaly_id("linux", prefer_entity=False),
    }

    adv = IncidentAdvisorAgent()
    for ds, aid in targets.items():
        ev_df = pq.read_table(PROCESSED_DIR / ds / "evidence_records.parquet", columns=["evidence_id"]).to_pandas()
        valid_ev_ids = set(ev_df["evidence_id"].astype(str).tolist())

        # 1. RCA: single-dataset graph & valid evidence_ids
        rca = investigate_anomaly(aid, dataset_name=ds, save_output=True)
        assert rca["found"] is True
        assert rca["dataset_name"] == ds
        assert len(rca["ranked_contributing_events"]) >= 1
        assert len(rca["what_we_cannot_conclude"]) >= 1
        for node in rca["evidence_graph"]["nodes"]:
            assert node["dataset_name"] == ds
        for c in rca["ranked_contributing_events"]:
            assert len(c["evidence_ids"]) >= 1
            assert set(c["evidence_ids"]).issubset(valid_ev_ids)

        # 2. Risk: additive 0-100 breakdown + valid evidence_ids + indicative forecast
        risk = compute_entity_risk_scores(ds, unit_id=rca["target_anomaly"]["unit_id"])
        assert len(risk["items"]) >= 1
        item = risk["items"][0]
        bd = item["breakdown"]
        assert round(sum(bd.values()), 2) == pytest.approx(item["risk_score_0_100"], abs=0.05)
        assert 0.0 <= item["risk_score_0_100"] <= 100.0
        assert set(item["evidence_ids"]).issubset(valid_ev_ids)

        fc = forecast_metric_threshold(ds, metric="n_logs")
        assert fc["label"] == "indicative, not validated"
        assert len(fc["horizon_forecast"]) >= 1

        # 3. Recommendations: verified vs general separated + valid evidence_ids
        rec = recommend_actions(aid, dataset_name=ds, save_output=True)
        assert rec["found"] is True
        assert set(rec["evidence_ids"]).issubset(valid_ev_ids)
        assert all(a["verified"] is True for a in rec["verified_actions"])
        assert all(g["verified"] is False for g in rec["general_suggestions"])
        assert len(rec["verified_actions"]) >= 1

        # 4. Advisor: offline fallback works & cites valid evidence_ids
        ans = adv.answer_question(f"Investigate {aid} and recommend actions", dataset=ds, anomaly_id=aid)
        assert ans["refused"] is False
        assert ans["mode"] == "deterministic_fallback"
        assert len(ans["tool_calls"]) >= 4
        assert set(ans["evidence_ids"]).issubset(valid_ev_ids)

    # Confirm Day 2 outputs were written strictly to data/processed/day2/
    day2_dir = PROCESSED_DIR / "day2"
    assert day2_dir.exists() and len(list(day2_dir.glob("*.json"))) >= 6


def test_advisor_refuses_unsupported_and_missing_questions() -> None:
    adv = IncidentAdvisorAgent(provider="none")

    # Cross-dataset correlation must be refused
    r1 = adv.answer_question("Did the Linux exploit cause the HDFS block anomaly across datasets?")
    assert r1["refused"] is True
    assert "no supporting evidence found" in r1["answer"].lower()

    # Missing CPU telemetry / exact crash prediction must be refused
    r2 = adv.answer_question("What was the CPU usage and exact minute it will crash on HDFS?")
    assert r2["refused"] is True
    assert "no supporting evidence found" in r2["answer"].lower()

    # Non-existent anomaly_id must be refused
    r3 = adv.answer_question("Investigate hdfs:entity:blk_DOES_NOT_EXIST_999", dataset="hdfs", anomaly_id="hdfs:entity:blk_DOES_NOT_EXIST_999")
    assert r3["refused"] is True
    assert "no supporting evidence found" in r3["answer"].lower()


def test_advisor_fallback_works_without_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("LOGPULSE_LLM_PROVIDER", raising=False)
    adv = IncidentAdvisorAgent()
    aid = _sample_anomaly_id("linux")
    res = adv.answer_question(f"Explain {aid}", dataset="linux", anomaly_id=aid)
    assert res["mode"] == "deterministic_fallback"
    assert res["refused"] is False
    assert len(res["evidence_ids"]) >= 1


def test_hdfs_risk_precision_at_k_and_earliness() -> None:
    ev = evaluate_hdfs_risk_and_earliness()
    assert ev["dataset_name"] == "hdfs"
    assert "val" in ev["precision_at_k"] and "test" in ev["precision_at_k"]
    assert ev["precision_at_k"]["test"]["P@50"] >= 0.80
