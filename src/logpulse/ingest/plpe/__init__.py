"""Parallel Log Processing Engine (PLPE) integrated into LogPulse's Log Analysis Agent.

Flow:
  Raw Dataset -> Dataset Analyzer -> Chunk Distributor -> Parallel Worker Pool (Parquet + Checkpoints)
              -> Result Aggregator (Centralized Drain3 + Single-Writer DuckDB)
              -> Validation & Consistency Layer -> Unified DuckDB Tables (events, metrics, templates)

Small datasets automatically stay on the sequential reader path without process-spawn overhead.
"""
from __future__ import annotations

import os
import shutil
import tempfile
import time
from pathlib import Path
from typing import Any

from ... import sysinfo
from .. import reader
from .aggregator import aggregate_chunks
from .analyzer import analyze_dataset
from .distributor import distribute_chunks
from .models import PLPEMetrics
from .validator import PLPEValidationError, validate_output
from .worker import execute_pool, process_chunk


def ingest(
    path: Path,
    ctx,
    workers_override: int | None = None,
    checkpoint_dir: Path | str | None = None,
    worker_fn=process_chunk,
) -> dict[str, Any]:
    """Ingest raw logs using PLPE (adaptive sequential or parallel) and return the dataset profile."""
    path = Path(path)
    t_total0 = time.perf_counter()
    cpu_t0 = time.process_time()

    settings = ctx.settings
    pcfg = settings.get("parallel") or {}
    icfg = settings.get("ingest") or {}
    max_chars = int(icfg.get("max_line_chars", 20_000))

    effective_workers = workers_override if workers_override is not None else getattr(ctx, "workers", None)

    t_an0 = time.perf_counter()
    plan = analyze_dataset(path, settings, workers_override=effective_workers)
    analyze_s = round(time.perf_counter() - t_an0, 4)

    # Sequential fast path (small datasets, disabled parallel, or explicit workers=1)
    if plan.mode == "sequential":
        t_seq0 = time.perf_counter()
        profile = reader.ingest(path, ctx)
        seq_s = round(time.perf_counter() - t_seq0, 4)

        val_report = validate_output(ctx, plan, raise_on_error=True)
        total_s = round(time.perf_counter() - t_total0, 4)
        cpu_dt = max(0.0, time.process_time() - cpu_t0)
        cpu_pct = round(min(100.0 * sysinfo.cpu_count(), 100.0 * cpu_dt / max(total_s, 1e-6)), 1)
        n_lines = int(profile.get("n_lines") or 0)
        n_events = int(profile.get("n_events") or 0)

        metrics = PLPEMetrics(
            mode="sequential",
            workers=1,
            total_records=n_lines,
            total_events=n_events,
            total_chunks=1 if n_events else 0,
            completed_chunks=1 if n_events else 0,
            failed_chunks=0,
            retried_chunks=0,
            resumed_chunks=0,
            analyze_seconds=analyze_s,
            distribute_seconds=0.0,
            parse_seconds=seq_s,
            avg_chunk_parse_seconds=seq_s,
            drain_seconds=0.0,
            aggregation_seconds=0.0,
            validation_seconds=val_report.validation_seconds,
            total_seconds=total_s,
            records_per_second=round(n_lines / max(total_s, 1e-6), 1),
            peak_memory_mb=sysinfo.peak_mb(),
            cpu_utilization_pct=cpu_pct,
        )
        seq_pid = os.getpid()
        seq_workers_detail = [
            {
                "worker_id": "Worker 1",
                "pid": seq_pid,
                "chunks": 1 if n_events else 0,
                "chunk_ids": [0] if n_events else [],
                "lines": n_lines,
                "events": n_events,
                "parse_seconds": seq_s,
                "records_per_second": round(n_lines / max(seq_s, 1e-6), 1) if n_lines else 0.0,
                "retries": 0,
                "resumed": 0,
                "mode": "sequential",
            }
        ]
        profile["plpe"] = {
            "plan": plan.to_dict(),
            "metrics": metrics.to_dict(),
            "validation": val_report.to_dict(),
            "workers_detail": seq_workers_detail,
            "chunks_detail": [],
        }
        return profile

    # Parallel path
    cfg_ckpt = checkpoint_dir or pcfg.get("checkpoint_dir")
    owns_workdir = cfg_ckpt is None
    work_dir = Path(cfg_ckpt) if cfg_ckpt else Path(tempfile.mkdtemp(prefix=f"logpulse-plpe-{ctx.run_id}-"))
    work_dir.mkdir(parents=True, exist_ok=True)
    keep_on_fail = bool(pcfg.get("keep_checkpoints_on_fail", True))

    succeeded = False
    try:
        t_dist0 = time.perf_counter()
        chunks = distribute_chunks(plan, work_dir, max_line_chars=max_chars)
        dist_s = round(time.perf_counter() - t_dist0, 4)

        # If splitting produced only 1 chunk, run it directly in-process to avoid pool overhead
        t_parse0 = time.perf_counter()
        if len(chunks) <= 1 and workers_override is None:
            results = []
            pool_stats = {"completed": 0, "failed": 0, "retried": 0, "resumed": 0}
            if chunks:
                r = worker_fn(chunks[0].to_dict())
                from .models import ChunkResult
                results = [ChunkResult(**r)]
                pool_stats["completed"] = 1
                pool_stats["resumed"] = 1 if results[0].from_checkpoint else 0
            actual_workers = 1
        else:
            actual_workers = min(plan.workers, max(1, len(chunks)))
            results, pool_stats = execute_pool(chunks, actual_workers, pcfg, worker_fn=worker_fn)
        parse_wall_s = round(time.perf_counter() - t_parse0, 4)

        profile, drain_s, agg_s = aggregate_chunks(plan, chunks, results, ctx)
        val_report = validate_output(ctx, plan, expected_chunks=chunks, results=results, raise_on_error=True)

        total_s = round(time.perf_counter() - t_total0, 4)
        avg_chunk_s = round(sum(r.parse_seconds for r in results) / max(1, len(results)), 4)
        # Estimate aggregate CPU utilization: parent CPU + sum of worker parse times / wall time
        worker_cpu_s = sum(r.parse_seconds for r in results if not r.from_checkpoint)
        parent_cpu_s = max(0.0, time.process_time() - cpu_t0)
        cpu_pct = round(min(100.0 * sysinfo.cpu_count(), 100.0 * (parent_cpu_s + worker_cpu_s) / max(total_s, 1e-6)), 1)

        n_lines = int(profile.get("n_lines") or 0)
        n_events = int(profile.get("n_events") or 0)

        metrics = PLPEMetrics(
            mode="parallel",
            workers=actual_workers,
            total_records=n_lines,
            total_events=n_events,
            total_chunks=len(chunks),
            completed_chunks=pool_stats["completed"],
            failed_chunks=pool_stats["failed"],
            retried_chunks=pool_stats["retried"],
            resumed_chunks=pool_stats["resumed"],
            analyze_seconds=analyze_s,
            distribute_seconds=dist_s,
            parse_seconds=parse_wall_s,
            avg_chunk_parse_seconds=avg_chunk_s,
            drain_seconds=drain_s,
            aggregation_seconds=agg_s,
            validation_seconds=val_report.validation_seconds,
            total_seconds=total_s,
            records_per_second=round(n_lines / max(total_s, 1e-6), 1),
            peak_memory_mb=sysinfo.peak_mb(),
            cpu_utilization_pct=cpu_pct,
        )
        # Build per-worker and per-chunk breakdown for observability / UI
        pid_to_label: dict[int, str] = {}
        worker_acc: dict[str, dict[str, Any]] = {}
        chunks_detail: list[dict[str, Any]] = []
        for r in sorted(results, key=lambda x: (x.file_index, x.chunk_id)):
            pid = int(r.worker_pid) if r.worker_pid is not None else os.getpid()
            if pid not in pid_to_label:
                pid_to_label[pid] = f"Worker {len(pid_to_label) + 1}"
            wlabel = pid_to_label[pid]
            acc = worker_acc.setdefault(
                wlabel,
                {
                    "worker_id": wlabel,
                    "pid": pid,
                    "chunks": 0,
                    "chunk_ids": [],
                    "lines": 0,
                    "events": 0,
                    "parse_seconds": 0.0,
                    "retries": 0,
                    "resumed": 0,
                    "mode": "parallel",
                },
            )
            acc["chunks"] += 1
            acc["chunk_ids"].append(r.chunk_id)
            acc["lines"] += r.lines
            acc["events"] += r.events
            acc["parse_seconds"] = round(acc["parse_seconds"] + r.parse_seconds, 4)
            acc["retries"] += r.retries
            acc["resumed"] += 1 if r.from_checkpoint else 0
            chunks_detail.append({
                "chunk_id": r.chunk_id,
                "worker_id": wlabel,
                "pid": pid,
                "source_file": r.rel_path,
                "format": r.format_name,
                "lines": r.lines,
                "events": r.events,
                "parse_seconds": round(r.parse_seconds, 4),
                "from_checkpoint": r.from_checkpoint,
                "retries": r.retries,
            })

        workers_detail = []
        for w in worker_acc.values():
            w["records_per_second"] = round(w["lines"] / max(w["parse_seconds"], 1e-6), 1) if w["lines"] else 0.0
            workers_detail.append(w)

        profile["plpe"] = {
            "plan": plan.to_dict(),
            "metrics": metrics.to_dict(),
            "validation": val_report.to_dict(),
            "workers_detail": workers_detail,
            "chunks_detail": chunks_detail[:200],
        }
        succeeded = True
        return profile
    finally:
        if owns_workdir and (succeeded or not keep_on_fail):
            shutil.rmtree(work_dir, ignore_errors=True)


__all__ = [
    "PLPEValidationError",
    "analyze_dataset",
    "distribute_chunks",
    "execute_pool",
    "ingest",
    "process_chunk",
    "validate_output",
]
