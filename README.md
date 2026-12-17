# LogPulse: Predictive incident intelligence

**Live Demo:** https://bosch-hackathon.onrender.com

Bosch BGSW AI Innovation Hackathon (VIT Chennai, 7–8 Dec 2026). A multi-agent system that reads application and infrastructure logs, detects abnormal behaviour, correlates it across services, predicts failures and recommends actions, with evidence for every claim.

**Design:** 4 agents (Log Analysis, Correlation, Prediction, Advisor) plus a deterministic Verifier and an adaptive **Parallel Log Processing Engine (PLPE)** inside the Log Analysis Agent. Code computes every number; an LLM (optional) only words the results, and anything it says that isn't in the data is rejected. Details: [ARCHITECTURE.md](ARCHITECTURE.md), [docs/PLPE_ARCHITECTURE.md](docs/PLPE_ARCHITECTURE.md), [CONTRIBUTIONS.md](CONTRIBUTIONS.md), and [README_PARIT.md](README_PARIT.md). Rules, plan and team lanes: [CLAUDE.md](CLAUDE.md). Team setup: [docs/TEAM.md](docs/TEAM.md).

## Run it

Requires **Python 3.11** (Windows: `winget install -e --id Python.Python.3.11`, or python.org).

Windows (PowerShell):
```powershell
git clone https://github.com/Parit-gupta/Bosch_Hackathon.git
cd Bosch_Hackathon
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
pip install -e .
python -m logpulse run data/sample/OpenStack_2k.log
streamlit run app/dashboard.py
```

macOS / Linux:
```bash
git clone https://github.com/Parit-gupta/Bosch_Hackathon.git && cd Bosch_Hackathon
python3.11 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt && pip install -e .
python -m logpulse run data/sample/OpenStack_2k.log
streamlit run app/dashboard.py
```

If PowerShell refuses to run `Activate.ps1`, skip activation and call `.\.venv\Scripts\python.exe -m logpulse ...` directly.

## Commands
| Command | What it does |
|---|---|
| `python -m logpulse run <file or folder>` | all four agents on any logs (auto PLPE sequential/parallel); writes `data/logpulse.duckdb`, `artifacts/findings.json` and a trace |
| `python -m logpulse run <path> --workers 4` | run with an explicit PLPE worker count (`1`=sequential, `2`/`4`/`8`=parallel) |
| `python -m logpulse run <path> --export parquet` | also exports the structured events (Parquet or CSV) |
| `python -m logpulse serve --host 127.0.0.1 --port 8000` | launches the FastAPI server and pure HTML/CSS/JS Web UI at `http://127.0.0.1:8000/ui/` |
| `python -m logpulse ask "Why is nova-compute at risk?"` | Advisor answer with citations, or "needs human review" |
| `python -m logpulse check --quick` | robustness check on logs we never tuned on (`data/unseen/`) |
| `python -m logpulse eval` | metrics against labels, when labels exist |
| `python scripts/benchmark_plpe.py` | real sequential vs. parallel PLPE benchmark (`workers = 1, 2, 4, 8`) with isolated RAM/CPU metrics |
| `streamlit run app/dashboard.py` | Streamlit fallback dashboard on http://localhost:8501 |
| `pytest` | unit, PLPE fault-tolerance, frontend API, and Verifier tests |

## Data
- `data/sample/`: LogHub 2k samples (OpenStack, HDFS, BGL) plus their parsed CSVs for parser checks.
- `data/unseen/`: 13 other LogHub 2k logs. Never tune on these; they stand in for the hidden test.
- `python scripts/get_data.py --full` downloads the full OpenStack dataset (5.4 MB archive) into `data/raw/` (gitignored).

## Runtime LLM
Claude (`claude-opus-5-5`), optional. With `LLM_PROVIDER=none` (the default) every sentence comes from rules over computed facts, so nothing depends on a key or the network. To turn Claude on, set `LLM_PROVIDER=anthropic` in `.env` and sign in with `ant auth login` (a Claude Console account), or set `ANTHROPIC_API_KEY` in `.env` (needed in Docker). Check it with `python -m logpulse llm`. Numbers never come from the LLM: the Verifier rejects any sentence with a number or ID that is not in the facts, and the rules text is shown instead. See `.env.example`.

## Parallel Log Processing Engine (PLPE)

PLPE (`src/logpulse/ingest/plpe/`, designed and developed by Parit on the `parit` branch) is a parallel ingestion subsystem integrated directly inside the **Log Analysis Agent**. It is an execution engine—**not** a fifth reasoning agent—built to accelerate large log datasets while keeping Drain3 templates, DuckDB writes, and all four downstream agents 100% deterministic.

### How to Understand PLPE (Step-by-Step Flow)
```text
Raw Log Datasets (OpenStack / HDFS / BGL / Apache / Linux / JSONL)
      |
      v
1. Dataset Analyzer (analyzer.py)
      |-- Small file (< 20 MiB and < 80,000 lines) --> Sequential fast path (zero spawn overhead)
      |-- Large dataset or explicit --workers N
      v
2. Chunk Distributor (distributor.py)
      |  Splits files by byte range without breaking multiline stack traces
      v
3. Parallel Worker Pool (worker.py — ProcessPoolExecutor)
      |  Separate OS processes parse formats, extract IDs/telemetry, and run stateless
      |  7-regex Drain3 masking -> write isolated chunk Parquet + atomic .done.json checkpoints
      v
4. Result Aggregator + Centralized Drain3 (aggregator.py)
      |  Reads chunk Parquet files in deterministic (file_index, chunk_id) order, runs ONE
      |  centralized DrainMiner(pre_masked=True), and inserts into DuckDB via a single writer
      v
5. Validation & Consistency Layer (validator.py)
      |  Verifies chunk completeness, schema, row counts, zero duplicate (source_file, line_no),
      |  non-null timestamps, template references, and frequency conservation
      v
Unified DuckDB Tables (events, metrics, templates) --> Existing 4-Agent LogPulse Pipeline
```

**Why it is designed this way:**
- **Exact Drain3 consistency:** Drain3's prefix tree is stateful and order-dependent. Workers run only the stateless 7-regex masking (`drain.mask_content()`) in parallel; one centralized `DrainMiner(pre_masked=True)` clusters pre-masked messages in exact `(file_index, chunk_id)` order so `workers = 1, 2, 4, 8` produce bit-for-bit identical template IDs and downstream anomalies/incidents/predictions.
- **DuckDB write safety:** Workers never open DuckDB; each worker writes isolated PyArrow Parquet files and only the coordinator inserts into DuckDB (`store.write_session()`).
- **Fault tolerance:** Bounded in-flight backpressure (`workers × 2`), per-chunk timeouts, automatic retries, `BrokenProcessPool` worker-crash recovery with pool rebuild, and atomic `.done.json` checkpoint resume.
- **Configuration:** Tune thresholds and worker limits under `parallel:` in [`config/settings.yaml`](config/settings.yaml).

### How to Run PLPE (Terminal)
```powershell
# 1. Activate the virtual environment
.\.venv\Scripts\Activate.ps1

# 2. Auto mode (sequential for small files, automatic parallel for >= 20 MiB or >= 80k lines)
python -m logpulse run data/sample/OpenStack_2k.log

# 3. Force 4 parallel workers on a single file or a multi-domain folder (OpenStack + HDFS + BGL)
python -m logpulse run data/sample --workers 4

# 4. Compare against sequential (1 worker) — produces identical events, templates, and anomalies
python -m logpulse run data/sample --workers 1

# 5. Inspect per-worker OS PIDs, chunks, and timings right in the terminal
python -c "import json; d=json.load(open('artifacts/findings.json'))['profile']['plpe']; print(json.dumps({'metrics': d['metrics'], 'workers_detail': d['workers_detail']}, indent=2))"

# 6. Run on a large real dataset (HDFS 100k, ~39 MB)
python scripts/get_data.py --hdfs100k
python -m logpulse run data/raw/HDFS_100k --workers 4

# 7. Run the sequential vs. parallel benchmark (workers = 1, 2, 4, 8 across 40k, 240k, 480k logs)
python scripts/benchmark_plpe.py

# 8. Run PLPE functional, equivalence, multiline, crash-recovery & checkpoint tests
pytest tests/test_plpe.py -v
```

### How to See & Understand PLPE in the Web UI
1. Start the server:
   ```powershell
   python -m logpulse serve --host 127.0.0.1 --port 8000
   ```
2. Open **`http://127.0.0.1:8000/ui/#/agents`** in your browser.
3. In the top toolbar, choose a dataset, set the **Workers** dropdown (`Workers: Auto`, `1 worker (Seq)`, `2 workers`, `4 workers`, or `8 workers`), and click **Run pipeline**.
4. Read the **Parallel Log Processing Engine (PLPE)** panel on the **Agents** page:
   - **5-Stage Flow Bar:** Shows exact timings for Dataset Analyzer, Chunk Distributor, Worker Pool, Aggregator + Drain3, and Validation.
   - **Worker Cards (`Worker 1`..`Worker N`):** Shows each OS worker's real **PID**, events parsed + percentage share bar, assigned chunk IDs, parse duration, and throughput (`rec/s`).
   - **Chunk Distribution Table:** Expand to inspect every chunk's assigned worker, source file, format, event count, parse time, and checkpoint status.

### Measured Benchmark Highlights (Windows 11, 12 Logical CPUs, Isolated Subprocesses)
| Dataset | `w=1` (Seq) | `w=4` (Parallel) | `w=8` (Parallel) | Parse Speedup | Total Speedup | Peak CPU |
|---|---:|---:|---:|---:|---:|---:|
| **40k OpenStack (11.35 MB)** | **3.20s** *(auto stays seq)* | 6.90s | 12.65s | 0.57x *(spawn overhead)* | 0.46x | 117.5% |
| **240k Multi-Domain (45.78 MB)** | 17.16s | **16.98s** | 19.39s | **1.50x** | **1.01x** | 255.5% |
| **480k Multi-Domain (91.56 MB)** | 41.85s | **31.80s** | **30.85s** | **2.02x – 2.18x** | **1.32x – 1.36x** | **371.9%** |

Full architecture, Drain3 design comparison, and complete benchmark tables: [docs/PLPE_ARCHITECTURE.md](docs/PLPE_ARCHITECTURE.md). Team ownership and contributions: [CONTRIBUTIONS.md](CONTRIBUTIONS.md).

## Live mode, Web UI, Docker
```powershell
python -m logpulse serve --host 127.0.0.1 --port 8000   # API + HTML/CSS/JS Web UI at http://127.0.0.1:8000/ui/ (API docs at /docs)
python scripts/ship_logs.py data/raw/OpenStack --rate 5000 --analyze
streamlit run app/dashboard.py                          # Streamlit fallback dashboard on :8501
docker compose up --build -d                            # all of it in Docker: dashboard :8501, API :8000
python -m logpulse stress                               # stress test T1-T12 + live load -> out/STRESS.md
```
