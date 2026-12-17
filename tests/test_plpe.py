"""Comprehensive functional, data-integrity, Drain3-consistency, and fault-tolerance tests for PLPE."""
from __future__ import annotations

import os
from pathlib import Path

import pandas as pd
import pytest

from logpulse import store
from logpulse.agents.graph import run_pipeline
from logpulse.context import RunContext
from logpulse.ingest import plpe
from logpulse.ingest.plpe.analyzer import analyze_dataset
from logpulse.ingest.plpe.distributor import distribute_chunks
from logpulse.ingest.plpe.validator import PLPEValidationError, validate_output
from logpulse.ingest.plpe.worker import process_chunk
from logpulse.settings import load_settings
from logpulse.trace import Trace

ROOT = Path(__file__).resolve().parents[1]
OPENSTACK_2K = ROOT / "data" / "sample" / "OpenStack_2k.log"
HDFS_2K = ROOT / "data" / "sample" / "HDFS_2k.log"
BGL_2K = ROOT / "data" / "sample" / "BGL_2k.log"


# ---------------- Top-level Windows spawn-safe fault-injection workers ----------------
def flaky_once_worker(spec_dict: dict) -> dict:
    """Fails chunk 1 on its first attempt via a marker file, then succeeds on retry."""
    out_dir = Path(spec_dict["output_dir"])
    marker = out_dir / f"flaky_fail_{spec_dict['chunk_id']}.flag"
    if spec_dict["chunk_id"] == 1 and not marker.exists():
        marker.write_text("failed-once", encoding="utf-8")
        raise RuntimeError("Simulated transient chunk failure")
    return process_chunk(spec_dict)


def crash_once_worker(spec_dict: dict) -> dict:
    """Violently exits the worker process once on chunk 0 to trigger BrokenProcessPool."""
    out_dir = Path(spec_dict["output_dir"])
    marker = out_dir / "crashed_once.flag"
    if spec_dict["chunk_id"] == 0 and not marker.exists():
        marker.write_text("crashed", encoding="utf-8")
        os._exit(99)
    return process_chunk(spec_dict)


def always_fail_chunk1_worker(spec_dict: dict) -> dict:
    if spec_dict["chunk_id"] == 1:
        raise ValueError("Permanent chunk corruption")
    return process_chunk(spec_dict)


def _run_ingest_only(path: Path, db_path: Path, workers: int | None, chunk_lines: int = 500,
                     max_chunk_bytes: int = 65_536, checkpoint_dir: Path | None = None,
                     worker_fn=process_chunk) -> dict:
    cfg = load_settings()
    cfg["parallel"]["chunk_lines"] = chunk_lines
    cfg["parallel"]["max_chunk_bytes"] = max_chunk_bytes
    trace = Trace(f"test-plpe-{workers}")
    with store.write_session(db_path, fresh=True) as con:
        ctx = RunContext(run_id=trace.run_id, con=con, settings=cfg, trace=trace,
                         input_path=path, workers=workers)
        return plpe.ingest(path, ctx, workers_override=workers,
                           checkpoint_dir=checkpoint_dir, worker_fn=worker_fn)


# ---------------------------------------------------------------- 1. Functional tests
def test_small_dataset_uses_sequential_fast_path(tmp_path):
    plan = analyze_dataset(OPENSTACK_2K, load_settings())
    assert plan.mode == "sequential"
    assert plan.workers == 1
    assert "small dataset" in plan.reason


def test_empty_and_skipped_dataset(tmp_path):
    empty_dir = tmp_path / "empty_logs"
    empty_dir.mkdir()
    (empty_dir / "zero.log").write_text("", encoding="utf-8")
    (empty_dir / "anomaly_labels.txt").write_text("blk_1,Normal\n", encoding="utf-8")
    (empty_dir / "binary.log").write_bytes(b"\x00\x01\x02\x03")

    db = tmp_path / "empty.duckdb"
    prof = _run_ingest_only(empty_dir, db, workers=2)
    assert prof["n_events"] == 0
    assert prof["plpe"]["validation"]["ok"] is True


def test_multiline_continuations_preserved_across_chunk_boundaries(tmp_path):
    # Craft a file with stack traces right around small chunk boundaries
    lines = []
    for i in range(120):
        mm, ss = divmod(i, 60)
        lines.append(f"2026-12-08 10:{mm:02d}:{ss:02d} ERROR app-svc Failure #{i} on host-1")
        lines.append("    Traceback (most recent call last):")
        lines.append(f"      File \"worker.py\", line {10 + i}, in run")
        lines.append("    RuntimeError: connection timed out")
    f = tmp_path / "multiline.log"
    f.write_text("\n".join(lines) + "\n", encoding="utf-8")

    db_seq = tmp_path / "seq.duckdb"
    db_par = tmp_path / "par.duckdb"
    p_seq = _run_ingest_only(f, db_seq, workers=1)
    p_par = _run_ingest_only(f, db_par, workers=2, chunk_lines=40, max_chunk_bytes=4096)

    assert p_par["plpe"]["metrics"]["total_chunks"] >= 3
    assert p_seq["n_events"] == 120
    assert p_par["n_events"] == 120
    assert p_seq["n_continuation"] == 360
    assert p_par["n_continuation"] == 360

    ev_seq = store.read_df("SELECT line_no, message, template_id FROM events ORDER BY line_no", path=db_seq)
    ev_par = store.read_df("SELECT line_no, message, template_id FROM events ORDER BY line_no", path=db_par)
    pd.testing.assert_frame_equal(ev_seq, ev_par)


# ---------------------------------------------------------------- 2. Data integrity & Drain3 consistency
def test_sequential_vs_parallel_bit_for_bit_equivalence_multidomain(tmp_path):
    multi = tmp_path / "multi_domain"
    multi.mkdir()
    (multi / "openstack.log").write_text(OPENSTACK_2K.read_text(encoding="utf-8"), encoding="utf-8")
    (multi / "hdfs.log").write_text(HDFS_2K.read_text(encoding="utf-8"), encoding="utf-8")
    (multi / "bgl.log").write_text(BGL_2K.read_text(encoding="utf-8"), encoding="utf-8")

    db_seq = tmp_path / "seq.duckdb"
    db_par = tmp_path / "par.duckdb"

    p_seq = _run_ingest_only(multi, db_seq, workers=1)
    p_par = _run_ingest_only(multi, db_par, workers=4, chunk_lines=800, max_chunk_bytes=120_000)

    assert p_par["plpe"]["metrics"]["mode"] == "parallel"
    assert p_par["plpe"]["metrics"]["total_chunks"] >= 4
    assert p_par["plpe"]["validation"]["ok"] is True

    # Exact event conservation, line_no, template_id, session_id, latency, level
    cols = ("source_file, line_no, ts, service, host, level, template_id, "
            "session_id, request_id, instance_id, latency_ms, status_code, level_inferred")
    ev_seq = store.read_df(f"SELECT {cols} FROM events ORDER BY source_file, line_no", path=db_seq)
    ev_par = store.read_df(f"SELECT {cols} FROM events ORDER BY source_file, line_no", path=db_par)
    pd.testing.assert_frame_equal(ev_seq, ev_par)

    # Exact Drain3 templates, counts, first_ts, last_ts, max_level
    t_seq = store.read_df("SELECT * FROM templates ORDER BY template_id", path=db_seq)
    t_par = store.read_df("SELECT * FROM templates ORDER BY template_id", path=db_par)
    pd.testing.assert_frame_equal(t_seq, t_par)

    # Exact metrics table
    m_seq = store.read_df("SELECT * FROM metrics ORDER BY source_file, line_no, name", path=db_seq)
    m_par = store.read_df("SELECT * FROM metrics ORDER BY source_file, line_no, name", path=db_par)
    pd.testing.assert_frame_equal(m_seq, m_par)


def test_full_four_agent_pipeline_equivalence_seq_vs_parallel(tmp_path):
    db_seq = tmp_path / "full_seq.duckdb"
    db_par = tmp_path / "full_par.duckdb"

    r_seq = run_pipeline(OPENSTACK_2K, db=db_seq, workers=1)
    r_par = run_pipeline(OPENSTACK_2K, db=db_par, workers=2)

    assert r_seq["status"] == "ok" and r_par["status"] == "ok"
    assert r_par["profile"]["plpe"]["metrics"]["mode"] == "parallel"
    assert r_par["profile"]["plpe"]["validation"]["ok"] is True

    for table, order in (
        ("templates", "template_id"),
        ("windows", "service, window_start"),
        ("sessions", "session_id"),
        ("anomalies", "anomaly_id"),
        ("incidents", "incident_id"),
        ("predictions", "prediction_id"),
    ):
        a = store.read_df(f"SELECT * FROM {table} ORDER BY {order}", path=db_seq)
        b = store.read_df(f"SELECT * FROM {table} ORDER BY {order}", path=db_par)
        pd.testing.assert_frame_equal(a, b)


def test_validator_catches_dangling_template_and_duplicates(tmp_path):
    db = tmp_path / "bad.duckdb"
    cfg = load_settings()
    plan = analyze_dataset(OPENSTACK_2K, cfg)
    with store.write_session(db, fresh=True) as con:
        ctx = RunContext(run_id="val-test", con=con, settings=cfg, trace=Trace("val-test"), input_path=OPENSTACK_2K)
        plpe.ingest(OPENSTACK_2K, ctx, workers_override=1)
        # Inject a duplicate (source_file, line_no) and dangling template_id
        con.execute("""
            INSERT INTO events SELECT * FROM events LIMIT 1
        """)
        con.execute("UPDATE events SET template_id = 'T999999' WHERE line_no = 1")
        report = validate_output(ctx, plan, raise_on_error=False)
        assert not report.ok
        assert report.checks["no_duplicates"] is False
        assert report.checks["templates_consistent"] is False
        with pytest.raises(PLPEValidationError):
            validate_output(ctx, plan, raise_on_error=True)


# ---------------------------------------------------------------- 3. Fault-tolerance & checkpoint recovery
def test_transient_chunk_failure_recovers_via_retry(tmp_path):
    db = tmp_path / "retry.duckdb"
    ckpt = tmp_path / "ckpt_retry"
    prof = _run_ingest_only(
        OPENSTACK_2K, db, workers=2, chunk_lines=600, max_chunk_bytes=120_000,
        checkpoint_dir=ckpt, worker_fn=flaky_once_worker,
    )
    assert prof["n_events"] == 2000
    assert prof["plpe"]["metrics"]["retried_chunks"] >= 1
    assert prof["plpe"]["validation"]["ok"] is True


def test_worker_crash_rebuilds_pool_and_completes(tmp_path):
    db = tmp_path / "crash.duckdb"
    ckpt = tmp_path / "ckpt_crash"
    prof = _run_ingest_only(
        OPENSTACK_2K, db, workers=2, chunk_lines=600, max_chunk_bytes=120_000,
        checkpoint_dir=ckpt, worker_fn=crash_once_worker,
    )
    assert prof["n_events"] == 2000
    assert prof["plpe"]["metrics"]["retried_chunks"] >= 1
    assert prof["plpe"]["validation"]["ok"] is True


def test_permanent_failure_raises_and_checkpoint_recovery_reuses_completed_chunks(tmp_path):
    db_fail = tmp_path / "fail.duckdb"
    ckpt = tmp_path / "ckpt_resume"

    # Run 1: chunk 1 always fails -> must NOT silently skip; other chunks write checkpoints
    with pytest.raises(RuntimeError, match="Chunk 1"):
        _run_ingest_only(
            OPENSTACK_2K, db_fail, workers=2, chunk_lines=600, max_chunk_bytes=120_000,
            checkpoint_dir=ckpt, worker_fn=always_fail_chunk1_worker,
        )

    # Confirm at least chunk 0 was checkpointed on disk
    done_files = list(ckpt.glob("chunk_*.done.json"))
    assert len(done_files) >= 1

    # Run 2: rerun with healthy worker reusing checkpoint_dir -> skips already-completed chunks
    db_ok = tmp_path / "resumed.duckdb"
    prof = _run_ingest_only(
        OPENSTACK_2K, db_ok, workers=2, chunk_lines=600, max_chunk_bytes=120_000,
        checkpoint_dir=ckpt, worker_fn=process_chunk,
    )
    assert prof["n_events"] == 2000
    assert prof["plpe"]["metrics"]["resumed_chunks"] >= 1
    assert prof["plpe"]["validation"]["ok"] is True
