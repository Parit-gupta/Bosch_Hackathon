"""Live mode: logs sent over HTTP are analysed by all four agents; results come back over HTTP."""
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from logpulse.api import create_app
from logpulse.live import SourceError, safe_source

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "data" / "sample" / "OpenStack_2k.log"


def _client(**kw) -> TestClient:
    return TestClient(create_app(interval_s=0, **kw))  # interval 0: no background thread, analyse on request


def test_logs_over_http_run_all_agents():
    lines = SAMPLE.read_text(encoding="utf-8").splitlines()
    with _client() as c:
        assert c.get("/api/anomalies").json() == []  # nothing analysed yet
        for i in range(0, len(lines), 500):
            r = c.post("/api/logs", json={"source": "OpenStack_2k.log", "lines": lines[i:i + 500]})
            assert r.status_code == 202, r.text
        st = c.get("/api/status").json()
        assert st["received_total"] == len(lines) and st["pending_lines"] == len(lines)
        res = c.post("/api/analyze").json()
        assert res["analyzed"] and res["run"]["status"] == "ok", res
        assert res["run"]["lines_analyzed"] == len(lines) and res["status"]["pending_lines"] == 0
        assert c.post("/api/analyze").json()["analyzed"] is False  # nothing new
        run = c.get("/api/run").json()
        assert run["n_events"] >= 1900 and run["parse_rate"] > 0.99
        anoms = c.get("/api/anomalies").json()
        if anoms:
            one = c.get(f"/api/anomalies/{anoms[0]['anomaly_id']}").json()
            assert one["evidence"] and one["evidence"][0]["file"] == "OpenStack_2k.log"
        assert isinstance(c.get("/api/incidents").json(), list)
        assert c.get("/api/predictions").json()  # one per service at least
        agents = {t["agent"] for t in c.get("/api/trace").json() if t.get("event") == "end"}
        assert {"log_analysis", "correlation", "prediction", "advisor"} <= agents
        ans = c.post("/api/ask", json={"question": "What should I do?"}).json()
        assert ans["answer"] and ans["intent"] == "what_to_do"
        assert c.get("/api/anomalies/A-9999").status_code == 404


def test_more_logs_trigger_a_new_run_on_everything():
    lines = SAMPLE.read_text(encoding="utf-8").splitlines()
    with _client() as c:
        c.post("/api/logs", json={"source": "nova.log", "lines": lines[:1000]})
        first = c.post("/api/analyze").json()["run"]
        c.post("/api/logs", json={"source": "nova.log", "lines": lines[1000:]})
        second = c.post("/api/analyze").json()["run"]
        assert first["lines_analyzed"] == 1000 and second["lines_analyzed"] == len(lines)
        assert second["run_id"] != first["run_id"]


def test_raw_text_and_json_events():
    with _client() as c:
        r = c.post("/api/logs/app.log", content=b"2026-12-08 10:00:00 ERROR api timeout\n2026-12-08 10:00:01 INFO ok\n")
        assert r.json()["accepted"] == 2
        r = c.post("/api/logs", json={"source": "svc", "events": [
            {"ts": "2026-12-08T10:00:02", "level": "ERROR", "service": "payments", "message": "db down"}]})
        assert r.json()["source"] == "svc.jsonl"
        assert c.post("/api/analyze").json()["run"]["status"] in ("ok", "partial")


def test_bad_sources_and_token(monkeypatch):
    with pytest.raises(SourceError):
        safe_source("anomaly_labels.txt")
    assert safe_source("../../etc/passwd") == "passwd.log"
    with _client() as c:
        assert c.post("/api/logs", json={"source": "labels.log", "lines": ["x"]}).status_code == 400
        assert c.post("/api/logs", json={"source": "a.log"}).status_code == 422
        monkeypatch.setenv("LOGPULSE_API_TOKEN", "t0ken")
        assert c.post("/api/logs", json={"source": "a.log", "lines": ["x"]}).status_code == 401
        ok = c.post("/api/logs", json={"source": "a.log", "lines": ["x"]}, headers={"X-API-Key": "t0ken"})
        assert ok.status_code == 202
        assert c.get("/api/status").status_code == 200  # reads stay open
        assert c.get("/", follow_redirects=False).headers["location"] == "/docs"


def test_detect_lines_routes_each_line_to_a_format():
    from logpulse.ingest.formats import detect_lines
    root = Path(__file__).resolve().parents[1] / "data" / "sample"
    hdfs = (root / "HDFS_2k.log").read_text(encoding="utf-8").splitlines()[:40]
    bgl = (root / "BGL_2k.log").read_text(encoding="utf-8").splitlines()[:20]
    d = detect_lines(hdfs + bgl + ["", "no timestamp here at all"])
    by = {r["format"]: r for r in d["formats"]}
    assert d["lines"] == 61 and d["majority"] == "hdfs" and d["mixed"]
    assert by["hdfs"]["lines"] == 40 and by["bgl"]["lines"] == 20 and by["hdfs"]["mean_confidence"] == 1.0
    assert d["unrecognised"] == 1
