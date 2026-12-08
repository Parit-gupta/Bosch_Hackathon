"""Tests for LogPulse FastAPI backend (all endpoints, schemas, 404s, /score parity, SSE time-order, advisor fallback)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = PROJECT_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from logpulse.api.main import app

client = TestClient(app)
SAMPLES_DIR = PROJECT_ROOT / "samples"


def test_get_datasets_summary_eval_and_models() -> None:
    r_ds = client.get("/datasets")
    assert r_ds.status_code == 200
    data_ds = r_ds.json()
    assert len(data_ds["datasets"]) == 4
    assert "calibration_note" in data_ds

    r_sum = client.get("/summary")
    assert r_sum.status_code == 200
    assert set(r_sum.json()["datasets"].keys()) == {"hdfs", "openstack", "apache", "linux"}

    for ds in ("hdfs", "openstack", "apache", "linux"):
        r_ev = client.get(f"/evaluation/{ds}")
        assert r_ev.status_code == 200
        assert r_ev.json()["dataset_name"] == ds

        r_mod = client.get(f"/models/{ds}")
        assert r_mod.status_code == 200
        assert r_mod.json()["dataset_name"] == ds
        assert len(r_mod.json()["kept_ml_detectors"]) >= 1

    # Unknown dataset -> 404
    assert client.get("/evaluation/unknown_ds").status_code == 404
    assert client.get("/models/unknown_ds").status_code == 404


def test_anomalies_evidence_rca_risk_recommendations_and_404s() -> None:
    r_list = client.get("/anomalies", params={"dataset": "linux", "risk": "critical", "limit": 5})
    assert r_list.status_code == 200
    items = r_list.json()["items"]
    assert len(items) >= 1
    aid = items[0]["anomaly_id"]

    # Single anomaly & evidence
    assert client.get(f"/anomalies/{aid}").status_code == 200
    r_ev = client.get(f"/evidence/{aid}")
    assert r_ev.status_code == 200 and r_ev.json()["count"] >= 1

    # RCA, Risk, Recommendations
    r_rca = client.get(f"/rca/{aid}")
    assert r_rca.status_code == 200 and r_rca.json()["found"] is True

    r_risk = client.get(f"/risk/{aid}")
    assert r_risk.status_code == 200
    assert r_risk.json()["indicative_forecast"]["label"] == "indicative, not validated"
    assert 0.0 <= r_risk.json()["risk"]["risk_score_0_100"] <= 100.0

    r_rec = client.get(f"/recommendations/{aid}")
    assert r_rec.status_code == 200 and len(r_rec.json()["verified_actions"]) >= 1

    # Unknown anomaly IDs -> 404
    for ep in ("anomalies", "evidence", "rca", "risk", "recommendations"):
        r404 = client.get(f"/{ep}/linux:nonexistent_id_999")
        assert r404.status_code == 404


def test_score_auto_equals_manual_for_text_and_file() -> None:
    text = (SAMPLES_DIR / "hdfs_demo.log").read_text(encoding="utf-8")
    r_auto = client.post("/score", json={"text": text, "dataset": "auto"})
    r_man = client.post("/score", json={"text": text, "dataset": "hdfs"})
    assert r_auto.status_code == 200 and r_man.status_code == 200

    auto_units = r_auto.json()["by_dataset"]["hdfs"]["units"]
    man_units = r_man.json()["by_dataset"]["hdfs"]["units"]
    assert len(auto_units) == len(man_units)
    for au, mu in zip(auto_units, man_units):
        assert au["anomaly_score"] == mu["anomaly_score"]
        assert au["risk_level"] == mu["risk_level"]

    # Multipart file upload auto mode
    r_file = client.post(
        "/score",
        files={"file": ("linux_demo.log", (SAMPLES_DIR / "linux_demo.log").read_bytes(), "text/plain")},
        data={"dataset": "auto"},
    )
    assert r_file.status_code == 200
    assert r_file.json()["datasets_detected"] == ["linux"]


def test_advisor_chat_fallback_without_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("LOGPULSE_LLM_PROVIDER", raising=False)

    r_ok = client.post("/advisor/chat", json={"question": "Investigate top anomaly", "dataset": "linux"})
    assert r_ok.status_code == 200
    d_ok = r_ok.json()
    assert d_ok["mode"] == "deterministic_fallback"
    assert d_ok["refused"] is False
    assert len(d_ok["evidence_ids"]) >= 1

    # Unsupported cross-dataset correlation -> refused cleanly
    r_ref = client.post(
        "/advisor/chat",
        json={"question": "Did Linux cause HDFS failure across datasets?"},
    )
    assert r_ref.status_code == 200
    assert r_ref.json()["refused"] is True


def test_sse_stream_replay_is_time_ordered() -> None:
    with client.stream("GET", "/stream/linux", params={"speed": 0, "start": 0, "limit": 10}) as resp:
        assert resp.status_code == 200
        assert "text/event-stream" in resp.headers["content-type"]
        events = []
        for line in resp.iter_lines():
            if line.startswith("data: "):
                events.append(json.loads(line[6:]))

    assert len(events) == 10
    assert all(ev["mode"] == "live replay of historical logs" for ev in events)
    assert all(ev["split"] == "test" for ev in events)
    timestamps = [ev["timestamp"] for ev in events if ev["timestamp"] is not None]
    assert timestamps == sorted(timestamps), "SSE replay events must be in strict time order"
