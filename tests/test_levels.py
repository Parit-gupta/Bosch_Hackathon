"""Improvement 1 (a never-seen FATAL message type is strong evidence) and 2 (guessed levels never vote)."""
import json
from datetime import datetime, timedelta

from logpulse import store
from logpulse.agents.graph import run_pipeline
from logpulse.ingest.formats import generic, _openstack, _syslog


def test_level_source_is_recorded():
    os_line = ("nova-api.log.1.2017-05-16_13:53:08 2017-05-16 00:00:00.008 25746 INFO nova.osapi_compute.wsgi.server "
               "[req-x] ok")
    assert _openstack(os_line, "x")["level_inferred"] is False
    assert _syslog("Jan  1 00:00:00 host sshd[1]: Failed password for root", "x")["level_inferred"] is True
    apache = generic("[Sun Dec 04 04:47:44 2005] [error] mod_jk child workerEnv in error state 6", "Apache")
    assert (apache["level"], apache["level_inferred"]) == ("ERROR", False)  # a real level, Apache style
    guessed = generic("2024-01-01 00:00:00 sendmail: unable to qualify my own domain name", "x")
    assert (guessed["level"], guessed["level_inferred"]) == ("ERROR", True)


def _write(path, lines):
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def test_never_seen_fatal_type_is_an_anomaly_alone(isolated_paths):
    t0 = datetime(2024, 1, 1)
    lines = [f"{t0 + timedelta(seconds=30 * i):%Y-%m-%d %H:%M:%S} INFO app: heartbeat ok {i}" for i in range(360)]
    lines.insert(300, f"{t0 + timedelta(seconds=30 * 300):%Y-%m-%d %H:%M:%S} FATAL app: kernel panic: page table corrupt")
    run_pipeline(_write(isolated_paths / "app.log", lines))
    a = store.read_df("SELECT detectors, votes, severity FROM anomalies WHERE NOT is_normal_spike")
    strong = [json.loads(v)["D2"]["reason"] for v in a["votes"] if "FATAL message type" in json.loads(v)["D2"]["reason"]]
    assert strong, a.to_dict("records")
    assert set(a["severity"]) <= {"medium", "high"}


def test_guessed_errors_never_vote(isolated_paths):
    t0 = datetime(2024, 1, 1)
    lines = [f"{t0 + timedelta(seconds=30 * i):%b %d %H:%M:%S} host app[1]: heartbeat ok {i}" for i in range(360)]
    for k in range(40):  # a burst of lines that only *look* like errors (no level field)
        lines.append(f"{t0 + timedelta(hours=2, seconds=10 * k):%b %d %H:%M:%S} host app[1]: unable to reach peer {k}")
    run_pipeline(_write(isolated_paths / "sys.log", lines))
    sigs = [s["metric"] for v in store.read_df("SELECT signals FROM anomalies")["signals"] for s in json.loads(v)]
    assert "error_rate" not in sigs
