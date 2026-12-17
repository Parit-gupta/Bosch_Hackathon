# Parallel Log Processing Engine (PLPE) — Technical Architecture

## 1. Overview & Integration Boundary

The **Parallel Log Processing Engine (PLPE)** accelerates raw log preprocessing inside LogPulse's existing **Log Analysis Agent** (`src/logpulse/agents/analysis_agent.py`), replacing direct sequential calls to `reader.ingest()` with `plpe.ingest()`.

PLPE is strictly an **ingestion engine**, not a fifth reasoning agent. The existing four-agent LangGraph pipeline (`Log Analysis → Event Correlation → Incident Prediction → Advisor`) and all downstream DuckDB tables (`events`, `metrics`, `templates`, `windows`, `sessions`, `window_scores`, `anomalies`, `incidents`, `predictions`, `recommendations`, `runs`) remain unchanged.

```mermaid
flowchart TD
    A["Raw Dataset (File / Directory)"] --> B["Dataset Analyzer (analyzer.py)"]
    B -->|"Small dataset / workers=1 / disabled"| SEQ["Sequential Fast Path (reader.ingest)"]
    B -->|"Large dataset (≥20 MB or ≥80k lines)"| C["Chunk Distributor (distributor.py)"]
    C --> D["Parallel Worker Pool (worker.py)<br/>Multiline-safe byte ranges + Format/Field parsing + Stateless Drain3 masking"]
    D --> P1["Worker Parquet + Atomic Checkpoint<br/>chunk_000000_events.parquet"]
    D --> P2["Worker Parquet + Atomic Checkpoint<br/>chunk_000001_events.parquet"]
    D --> PN["Worker Parquet + Atomic Checkpoint<br/>chunk_00000N_events.parquet"]
    P1 & P2 & PN --> E["Result Aggregator + Centralized Drain3 (aggregator.py)<br/>Deterministic order -> DrainMiner(pre_masked=True) -> Single-Writer DuckDB"]
    SEQ --> F["Validation & Consistency Layer (validator.py)"]
    E --> F
    F --> G["Unified DuckDB Tables<br/>(events, metrics, templates)"]
    G --> H["Existing Log Analysis Pipeline<br/>(features -> detectors -> fusion -> evidence)"]
    H --> I["Event Correlation Agent"]
    I --> J["Incident Prediction Agent"]
    J --> K["Recommendation / Advisor Agent"]
```

---

## 2. Existing Sequential Bottleneck

Before PLPE, ingestion in `src/logpulse/ingest/reader.py` (`L147–L197`) executed a single-threaded Python loop per file:

1. **Inline parsing & field extraction (`reader.py:L148–L189`):** Every raw log line sequentially ran format-specific regex matching (`formats.py`), multiline continuation stitching (`CONTINUATION_RE`), identifier/telemetry extraction (`fields.py`), and event/metric dict assembly.
2. **Inline Drain3 masking + tree clustering (`reader.py:L178`, `drain.py:L13–L46`):** For every event, `DrainMiner.add()` ran 7 ordered regular expression substitutions (`BLK`, `UUID`, `IP`, `PATH`, `HEX`, `HEX`, `NUM`) followed by stateful Drain3 prefix-tree clustering (`sim_th=0.7`, `depth=5`).
3. **Single-process DataFrame/DuckDB flushes (`reader.py:L191–L197`, `store.py:L45–L85`):** Every 100,000 events were converted to pandas DataFrames and inserted through the single DuckDB write connection (`store.write_session()`), followed by timestamp backfilling and template summary aggregation.

On multi-core hardware, this saturated only ~1 CPU core (~100% single-core utilization) while leaving remaining cores idle during regex parsing, field extraction, and Drain3 masking.

---

## 3. Drain3 Consistency Strategy Comparison

Drain3 (`drain3.TemplateMiner`) is **stateful and order-dependent**: cluster IDs (`T1`, `T2`, ...) are assigned sequentially in arrival order, and token generalization (`<*>`) evolves as similar messages merge into existing clusters.

We evaluated two parallelization architectures:

| Dimension | Strategy A: Worker-Local Drain3 + Post-Merge Reconciliation | Strategy B (Chosen): Parallel Pre-Masking + Centralized Drain3 |
|---|---|---|
| **How it works** | Each worker runs an independent `DrainMiner`, then the aggregator merges local templates by string equality or re-clustering and remaps `template_id`s. | Workers execute the expensive stateless 7-regex Drain3 masking (`drain.mask_content()`) in parallel and store `_masked` text in Parquet. The aggregator feeds pre-masked strings in exact `(file_index, chunk_id)` order into one centralized `DrainMiner(pre_masked=True)`. |
| **Template ID determinism** | **Broken.** Different chunk boundaries produce different cluster merges and wildcard placements, shifting `T1..Tk` IDs and splitting/merging templates inconsistently. | **Bit-for-bit identical** to sequential ingestion across `workers = 1, 2, 4, 8`. |
| **Session sequences & downstream detectors** | `sessions.event_seq`, template frequencies, unseen-template flags, and ML feature matrices (`D2`–`D5`) can diverge from sequential runs. | **100% identical** `events`, `templates`, `metrics`, `windows`, `sessions`, `anomalies`, `incidents`, and `predictions`. |
| **CPU offloading** | Offloads both masking and tree lookup, but adds merge/re-mapping overhead and correctness risk. | Offloads the heavy 7-regex masking + format/field regexes to workers; centralized prefix-tree lookup on pre-masked strings is fast (~2–5s for 240k–480k events). |

**Implementation (`src/logpulse/ingest/drain.py`):**
- `mask_content(content: str) -> str` wraps Drain3's `LogMasker` with the exact ordered `MASKS` list.
- `DrainMiner(..., pre_masked=True)` sets `cfg.masking_instructions = []` so `TemplateMiner.add_log_message()` skips redundant regex masking while executing the exact same prefix-tree clustering logic on the exact same masked strings in the exact same order.

---

## 4. PLPE Component Breakdown (`src/logpulse/ingest/plpe/`)

| Component | Module | Responsibility |
|---|---|---|
| **A. Dataset Analyzer** | `analyzer.py` | Scans files via `stat()` + bounded `sniff_lines` (default 200 lines) without loading datasets into RAM. Detects format/domain (`openstack`, `hdfs`, `bgl`, `apache`, `syslog`, `jsonl`, `generic`), skips binaries/archives/companion/`*label*` files, estimates line counts and complexity, and picks sequential vs. parallel mode, worker count, and chunk size. |
| **B. Chunk Distributor** | `distributor.py` | Streams 1 MB binary blocks to split large UTF-8/ASCII files into non-overlapping `(byte_start, byte_end, start_line_no)` chunks. Advances split boundaries past blank lines, `CONTINUATION_RE` matches, and non-matching lines so multiline stack traces are never split across chunks. Compressed `.gz` and UTF-16 files are assigned as whole-file chunks. |
| **C. Worker Pool** | `worker.py` | Top-level Windows `spawn`-safe `process_chunk(spec_dict)` parses lines via `formats.py`, extracts IDs/metrics via `fields.py`, runs `drain.mask_content()`, writes chunk-scoped Parquet files (`chunk_XXXXXX_events.parquet`, `chunk_XXXXXX_metrics.parquet`), and atomically writes `chunk_XXXXXX.done.json` checkpoints. `execute_pool()` enforces bounded in-flight backpressure (`workers * max_in_flight_multiplier`), per-chunk timeouts, `BrokenProcessPool` worker-crash recovery with pool rebuild, retries, and Windows `__main__.__file__` spawn isolation. Workers intentionally avoid importing `pandas` or `duckdb` to minimize spawn startup latency. |
| **D & E. Result Aggregator + Centralized Drain3** | `aggregator.py` | Verifies chunk completeness/uniqueness, iterates chunk Parquet files in deterministic `(file_index, chunk_id)` order, runs the single `DrainMiner(pre_masked=True)`, streams events/metrics into DuckDB via `ctx.con` (single writer), runs `reader._fill_timestamps(ctx)` and `reader._build_templates(ctx.con, miner)`, and returns `reader._profile(ctx, files_info)`. |
| **F. Validation & Consistency Layer** | `validator.py` | Validates chunk completeness, DuckDB schema compatibility (`events`, `metrics`, `templates`), record count conservation, zero duplicate `(source_file, line_no)`, non-null timestamps, template referential integrity and frequency sum conservation, source/domain isolation, and positive `line_no`. Raises `PLPEValidationError` on violation. |
| **Orchestrator & Metrics** | `__init__.py`, `models.py` | Exposes `plpe.ingest(path, ctx, workers_override=None, checkpoint_dir=None)` recording `PLPEMetrics` (`mode`, `workers`, `chunks`, `parse_seconds`, `drain_seconds`, `aggregation_seconds`, `validation_seconds`, `total_seconds`, `records_per_second`, `peak_memory_mb`, `cpu_utilization_pct`) onto `profile["plpe"]`, which flows automatically into `findings.json` and `trace.jsonl`. |

---

## 5. DuckDB Concurrency & Write Safety

DuckDB enforces a **single-writer** concurrency model (`src/logpulse/store.py:L45–L70`), publishing `data/logpulse.duckdb` atomically via a temporary database file. Multiple worker processes writing concurrently to the same DuckDB database file would cause lock contention or corruption.

PLPE guarantees write safety by separating parallel I/O from database insertion:
1. Worker processes **never open DuckDB**. Each worker writes exclusively to its own chunk-scoped PyArrow Parquet files in a temporary/checkpoint directory.
2. Only the coordinator process (`aggregator.py`) holds `ctx.con` inside `store.write_session()` and streams chunk Parquet batches into `events`, `metrics`, and `templates`.

---

## 6. Dynamic Worker Allocation & Configuration

Worker count and chunk size are selected dynamically in `analyzer.py` using `src/logpulse/sysinfo.py` (`cpu_count()` and `available_memory_mb()`):

- **Sequential fast path:** Automatically selected when `parallel.enabled` is `false`, `workers == 1`, or dataset size is below **both** `min_bytes_for_parallel` (default `20 MiB`) and `min_lines_for_parallel` (default `80,000` lines). This avoids Windows `spawn` process overhead on small/medium inputs.
- **CPU bound:** `cpu_cap = min(max_workers, max(1, cpu_count - 1))` (default `max_workers: 4` on Windows, tuned from empirical benchmarks).
- **Memory bound:** `mem_cap = max(1, int((available_memory_mb * 0.5) / estimated_mb_per_worker))`.
- **Work bound:** Avoids allocating more workers than chunks (`min(cpu_cap, mem_cap, max(1, estimated_chunks))`).
- **Backpressure:** At most `workers * max_in_flight_multiplier` (default `2x`) chunks are submitted concurrently to `ProcessPoolExecutor`.

Configuration (`config/settings.yaml`):
```yaml
parallel:
  enabled: true
  min_workers: 1
  max_workers: 4
  workers: null                  # null = auto; integer overrides worker count
  min_bytes_for_parallel: 20971520   # 20 MiB
  min_lines_for_parallel: 80000
  chunk_lines: 50000
  max_chunk_bytes: 16777216      # 16 MiB
  memory_budget_mb: 1024
  max_in_flight_multiplier: 2
  chunk_timeout_s: 300
  max_retries: 2
  checkpoint_dir: null
  keep_checkpoints_on_fail: true
```

CLI override:
```powershell
python -m logpulse run data/my_large_logs --workers 4
python -m logpulse run data/my_large_logs --workers 1   # force sequential
```

---

## 7. Real Benchmark Results (Windows 11, 12 Logical CPUs, Isolated Subprocess Runs)

Measured with `scripts/benchmark_plpe.py` (each `(dataset, workers)` run executes in a fresh Python subprocess so Peak RSS is isolated per run). Across every dataset and worker count (`w = 1, 2, 4, 8`), **event counts, template counts, and full 4-agent outputs were 100% identical**.

### A. Medium Dataset — `40k OpenStack` (`11.35 MB`, `39,981` events, `39` templates)
*Auto-mode keeps this dataset on the sequential fast path because it is below `20 MiB / 80k lines`.*

| Workers | Mode | Chunks | Parse (s) | Drain3 (s) | Aggregation (s) | Total Ingest (s) | Records/sec | Speedup | Parse Speedup | Efficiency | Peak RAM (MB) | Est. CPU % |
|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | sequential | 1 | 3.160 | 0.000* | 0.000* | **3.200** | **12,493** | 1.000x | 1.000x | 100.0% | 207.8 | 95.7% |
| 2 | parallel | 4 | 4.769 | 0.438 | 1.815 | 6.651 | 6,011 | 0.481x | 0.663x | 24.0% | 201.4 | 82.5% |
| 4 | parallel | 8 | 5.541 | 0.358 | 1.318 | 6.902 | 5,793 | 0.464x | 0.570x | 11.6% | 191.7 | 90.3% |
| 8 | parallel | 16 | 9.487 | 0.658 | 3.103 | 12.651 | 3,160 | 0.253x | 0.333x | 3.2% | 125.9 | 117.5% |

*\*In sequential mode, `reader.ingest()` interleaves Drain3 and DuckDB flushes inside `parse_seconds`.*

### B. Large Multi-Domain Dataset — `240k` (`45.78 MB`, OpenStack + HDFS + BGL, `239,922` events, `169` templates)

| Workers | Mode | Chunks | Parse (s) | Drain3 (s) | Aggregation (s) | Total Ingest (s) | Records/sec | Speedup | Parse Speedup | Efficiency | Peak RAM (MB) | Est. CPU % |
|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | sequential | 1 | 17.096 | 0.000* | 0.000* | 17.161 | 13,980 | 1.000x | 1.000x | 100.0% | 332.1 | 101.6% |
| 2 | parallel | 7 | 17.537 | 1.431 | 3.932 | 21.646 | 11,084 | 0.793x | 0.975x | 39.7% | 270.6 | 137.6% |
| 4 | parallel | 9 | **11.386** | 2.129 | 5.420 | **16.977** | **14,132** | **1.011x** | **1.501x** | 25.3% | 298.8 | 206.7% |
| 8 | parallel | 17 | 13.659 | 1.915 | 5.565 | 19.394 | 12,371 | 0.885x | 1.252x | 11.1% | 254.5 | 255.5% |

### C. Extra-Large Multi-Domain Dataset — `480k` (`91.56 MB`, OpenStack + HDFS + BGL, `479,842` events, `169` templates)

| Workers | Mode | Chunks | Parse (s) | Drain3 (s) | Aggregation (s) | Total Ingest (s) | Records/sec | Speedup | Parse Speedup | Efficiency | Peak RAM (MB) | Est. CPU % |
|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | sequential | 1 | 41.739 | 0.000* | 0.000* | 41.850 | 11,466 | 1.000x | 1.000x | 100.0% | 380.9 | 102.1% |
| 2 | parallel | 12 | 37.708 | 5.308 | 12.696 | 50.685 | 9,467 | 0.826x | 1.107x | 41.3% | 355.2 | 158.8% |
| 4 | parallel | 12 | 20.637 | 5.248 | 10.857 | 31.804 | 15,087 | **1.316x** | **2.023x** | 32.9% | 378.0 | 228.2% |
| 8 | parallel | 17 | **19.148** | 3.761 | 11.496 | **30.852** | **15,553** | **1.356x** | **2.180x** | 17.0% | 407.2 | 371.9% |

### D. Full 4-Agent End-to-End Equivalence (`40k OpenStack`, `w=1` vs `w=4`)

| Workers | Status | Events | Templates | Anomalies | Incidents | Predictions | Ingest (s) | End-to-End (s) | Peak RAM (MB) |
|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | ok | 39,981 | 39 | 2 | 2 | 5 | 3.392 | 11.256 | 253.1 |
| 4 | ok | 39,981 | 39 | 2 | 2 | 5 | 7.454 | 15.204 | 228.3 |

---

## 8. Remaining Limitations

1. **Amdahl's Law from centralized Drain3 & single-writer DuckDB:** In the 480k benchmark (`w=4`), parallel parsing drops from `41.74s` to `20.64s` (**2.02x** parse speedup), but sequential aggregation (`10.86s`, comprising `5.25s` centralized Drain3 + ~`5.6s` Parquet read and DuckDB `INSERT`) caps overall ingest speedup at **1.32x–1.36x**.
2. **Windows `spawn` startup overhead:** Unlike Linux `fork`, Windows spawns fresh Python interpreters per worker process. Datasets under ~40 MB pay more in spawn + Parquet round-trip overhead than they save; the adaptive analyzer therefore defaults to sequential mode below `20 MiB / 80k lines` (and on Windows, `4` workers is the practical sweet spot while `8` workers hits diminishing returns on <100 MB inputs).
3. **Compressed `.gz` and UTF-16 files:** Because byte-offset seeking inside gzip streams is not possible without decompression, `.gz` and UTF-16 files are processed as whole-file chunks (parallelism still applies across *multiple* `.gz` files in a directory, but a single huge `.gz` file runs in one chunk).
4. **Parent-only Peak RSS metric:** `PLPEMetrics.peak_memory_mb` reports the coordinator process's peak working set (`GetProcessMemoryInfo` on Windows); spawned worker processes each maintain their own separate working set (~40–70 MB each) during the parallel parse phase.
5. **Downstream stages remain sequential:** Feature extraction (`analysis/features.py`), detector scoring (`analysis/detect.py`), correlation, prediction, and advisor stages are intentionally preserved as-is to protect analytical compatibility.
