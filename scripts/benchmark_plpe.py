"""Real sequential vs parallel benchmark for LogPulse PLPE (workers = 1, 2, 4, 8).

Runs each (dataset, workers) measurement in a fresh subprocess so parent Peak RSS
is cleanly isolated per run rather than accumulating across runs.

Usage:
    python scripts/benchmark_plpe.py
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from logpulse import store
from logpulse.agents.graph import run_pipeline
from logpulse.context import RunContext
from logpulse.ingest import plpe
from logpulse.settings import ROOT, load_settings
from logpulse.trace import Trace

OPENSTACK_2K = ROOT / "data" / "sample" / "OpenStack_2k.log"
HDFS_2K = ROOT / "data" / "sample" / "HDFS_2k.log"
BGL_2K = ROOT / "data" / "sample" / "BGL_2k.log"


def build_scaled_dataset(target_dir: Path, repeats: int, multi_domain: bool = False) -> Path:
    target_dir.mkdir(parents=True, exist_ok=True)
    os_text = OPENSTACK_2K.read_text(encoding="utf-8")
    (target_dir / "openstack_scaled.log").write_text(os_text * repeats, encoding="utf-8")
    if multi_domain:
        hdfs_text = HDFS_2K.read_text(encoding="utf-8")
        bgl_text = BGL_2K.read_text(encoding="utf-8")
        (target_dir / "hdfs_scaled.log").write_text(hdfs_text * repeats, encoding="utf-8")
        (target_dir / "bgl_scaled.log").write_text(bgl_text * repeats, encoding="utf-8")
    return target_dir


def bench_ingest_once(dataset: Path, workers: int, db: Path) -> dict:
    cfg = load_settings()
    trace = Trace(f"bench-w{workers}")
    t0 = time.perf_counter()
    with store.write_session(db, fresh=True) as con:
        ctx = RunContext(run_id=trace.run_id, con=con, settings=cfg, trace=trace,
                         input_path=dataset, workers=workers)
        profile = plpe.ingest(dataset, ctx, workers_override=workers)
    e2e = round(time.perf_counter() - t0, 4)
    m = profile["plpe"]["metrics"]
    return {
        "workers": workers,
        "mode": m["mode"],
        "records": m["total_records"],
        "events": m["total_events"],
        "templates": profile["n_templates"],
        "chunks": m["total_chunks"],
        "analyze_s": m["analyze_seconds"],
        "distribute_s": m["distribute_seconds"],
        "parse_s": m["parse_seconds"],
        "drain_s": m["drain_seconds"],
        "agg_s": m["aggregation_seconds"],
        "val_s": m["validation_seconds"],
        "ingest_total_s": m["total_seconds"],
        "e2e_with_publish_s": e2e,
        "records_per_s": m["records_per_second"],
        "peak_mb": m["peak_memory_mb"],
        "cpu_pct": m["cpu_utilization_pct"],
    }


def bench_ingest_isolated(dataset: Path, workers: int, tmp_root: Path) -> dict:
    db = tmp_root / f"bench_w{workers}.duckdb"
    proc = subprocess.run(
        [sys.executable, __file__, "--single", str(dataset), str(workers), str(db)],
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(proc.stdout.strip().splitlines()[-1])


def bench_full_pipeline_isolated(dataset: Path, workers: int, db: Path) -> dict:
    proc = subprocess.run(
        [sys.executable, __file__, "--full", str(dataset), str(workers), str(db)],
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(proc.stdout.strip().splitlines()[-1])


def run_full_once(dataset: Path, workers: int, db: Path) -> dict:
    t0 = time.perf_counter()
    res = run_pipeline(dataset, db=db, workers=workers)
    dt = round(time.perf_counter() - t0, 3)
    m = res["profile"]["plpe"]["metrics"]
    return {
        "workers": workers,
        "status": res["status"],
        "end_to_end_s": dt,
        "events": res["profile"]["n_events"],
        "templates": res["profile"]["n_templates"],
        "anomalies": res["summaries"]["log_analysis"]["n_anomalies"],
        "incidents": res["summaries"]["correlation"]["n_incidents"],
        "predictions": res["summaries"]["prediction"]["n_predictions"],
        "ingest_s": m["total_seconds"],
        "peak_mb": m["peak_memory_mb"],
        "cpu_pct": m["cpu_utilization_pct"],
    }


def run_suite() -> dict:
    tmp_root = Path(tempfile.mkdtemp(prefix="logpulse-plpe-bench-"))
    try:
        datasets = [
            ("medium_40k_openstack", build_scaled_dataset(tmp_root / "ds_40k", repeats=20, multi_domain=False)),
            ("large_240k_multidomain", build_scaled_dataset(tmp_root / "ds_240k", repeats=40, multi_domain=True)),
            ("xlarge_480k_multidomain", build_scaled_dataset(tmp_root / "ds_480k", repeats=80, multi_domain=True)),
        ]
        worker_counts = [1, 2, 4, 8]
        all_results: dict[str, list[dict]] = {}

        for name, ds in datasets:
            ds_bytes = sum(p.stat().st_size for p in ds.iterdir() if p.is_file())
            rows = []
            seq_total = None
            seq_parse = None
            for w in worker_counts:
                print(f"[bench] {name} w={w} ...", file=sys.stderr, flush=True)
                r = bench_ingest_isolated(ds, w, tmp_root / name)
                r["dataset_mb"] = round(ds_bytes / (1024 * 1024), 2)
                if w == 1:
                    seq_total = r["ingest_total_s"]
                    seq_parse = r["parse_s"]
                speedup = round(seq_total / max(r["ingest_total_s"], 1e-6), 3)
                parse_speedup = round(seq_parse / max(r["parse_s"], 1e-6), 3)
                eff = round(speedup / w, 3)
                r["speedup"] = speedup
                r["parse_speedup"] = parse_speedup
                r["efficiency"] = eff
                rows.append(r)
                print(
                    f"[bench] {name} w={w}: total={r['ingest_total_s']}s parse={r['parse_s']}s "
                    f"drain={r['drain_s']}s agg={r['agg_s']}s speedup={speedup}x ram={r['peak_mb']}MB",
                    file=sys.stderr,
                    flush=True,
                )
            base_events = rows[0]["events"]
            base_tpls = rows[0]["templates"]
            for r in rows[1:]:
                assert r["events"] == base_events, f"Event count mismatch on {name}: {r}"
                assert r["templates"] == base_tpls, f"Template count mismatch on {name}: {r}"
            all_results[name] = rows

        # Full 4-agent end-to-end equivalence + timing on 40k (w=1 vs w=4)
        e2e_compare: dict[str, dict] = {}
        for label, ds in (("40k_openstack", datasets[0][1]),):
            e2e_compare[label] = {}
            for w in (1, 4):
                print(f"[bench] full_pipeline {label} w={w} ...", file=sys.stderr, flush=True)
                e2e_compare[label][f"w{w}"] = bench_full_pipeline_isolated(
                    ds, w, tmp_root / f"full_{label}_w{w}.duckdb"
                )
                print(
                    f"[bench] full_pipeline {label} w={w}: e2e={e2e_compare[label][f'w{w}']['end_to_end_s']}s",
                    file=sys.stderr,
                    flush=True,
                )
            r1, r4 = e2e_compare[label]["w1"], e2e_compare[label]["w4"]
            for k in ("events", "templates", "anomalies", "incidents", "predictions"):
                assert r1[k] == r4[k], f"Full pipeline mismatch on {label}.{k}: {r1[k]} vs {r4[k]}"
        return {"ingest_benchmarks": all_results, "full_pipeline_e2e": e2e_compare}
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)


if __name__ == "__main__":
    if len(sys.argv) == 5 and sys.argv[1] == "--single":
        print(json.dumps(bench_ingest_once(Path(sys.argv[2]), int(sys.argv[3]), Path(sys.argv[4]))))
    elif len(sys.argv) == 5 and sys.argv[1] == "--full":
        print(json.dumps(run_full_once(Path(sys.argv[2]), int(sys.argv[3]), Path(sys.argv[4]))))
    else:
        report = run_suite()
        print(json.dumps(report, indent=2))
