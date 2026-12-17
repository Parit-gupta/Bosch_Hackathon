# LogPulse HTML/CSS/JS frontend (Parit's changes)

**Author:** Parit Gupta (`Parit-gupta`)  
**Branch:** `parit`

---

## Overview

Migrated and redesigned the LogPulse dashboard into a pure **HTML5, CSS3, and Vanilla JavaScript (ES6+)** frontend served directly from the existing FastAPI backend—eliminating the need for Docker or Streamlit to run locally while keeping the original Streamlit app (`app/`) completely untouched as a fallback.

---

## What Changed

### 1. New Pure HTML / CSS / Vanilla JS Frontend (`frontend/`)

No frontend frameworks (no React, Next.js, Vue, Tailwind, TypeScript, or build step). Uses Apache ECharts for charts and Lucide for icons.

- **Entry Point & Assets**
  - `frontend/index.html` — Persistent application shell (collapsible sidebar, sticky top toolbar, global pipeline/demo banners, page canvas, global right-side Evidence Drawer, `Ctrl+K` Command Palette, toast notification stack).
  - `frontend/assets/logo.svg` — SVG brand mark.
- **Design System (`frontend/css/`)**
  - `theme.css` — Dark-default design tokens: neutral greys, one blue accent and the four status colours shared with the Streamlit dashboard (`app/ui/theme.py`), a light theme, and `18px` Projector mode.
  - `global.css` — Typography (system UI font + system monospace for numbers and IDs), tabular numerals, custom scrollbars, focus rings, and `prefers-reduced-motion` support.
  - `layout.css` — Responsive sidebar + mobile drawer, sticky topbar, grid utilities, and slide-over drawer layout.
  - `components.css` — Metric tiles, sparklines, status/risk/severity/source badges, meters, sortable tables, XSS-safe log viewer, template highlighter, command palette modal, toasts, and pipeline stage bar.
  - `pages.css` — Page-specific styles for Overview, Explore, Incidents RCA strip/graph/timeline, Ask LogPulse chat, and Validation confusion matrix.
- **Core JavaScript Modules (`frontend/js/`)**
  - `api.js` — Async Fetch API client for all FastAPI endpoints with `X-API-Key` support, `AbortController`, and `X-Total-Count` pagination metadata.
  - `components.js` — Reusable XSS-safe DOM builders (zero `innerHTML` usage), formatters, SVG sparklines, monospace log viewer with variable highlighting, template highlighter, tables, and pipeline state visualiser.
  - `charts.js` — Responsive ECharts wrappers (`ResizeObserver` + automatic disposal on navigation): timeline with brush zoom, stacked volume by level, anomaly swim-lane heatmap, baseline median ± k·MAD normal band, forecast with uncertainty band & failure threshold, and BubbleUp paired bars.
  - `evidence.js` — Global slide-over Evidence Drawer supporting `anomaly`, `incident`, `prediction`, and `line` records across four tabs (`Signals`, `Log Lines` + `±5` context toggle, `What's Different`, `Raw JSON`).
  - `router.js` — Hash router (`#/overview` … `#/live`) with template caching and clean `unmount()` timer/chart teardown.
  - `app.js` — Global state, topbar controls, live pipeline polling banner, 5-step Demo Mode, keyboard shortcuts (`g o / g e / g a / g i / g p / g q / g g / g v / g l`), and `Ctrl+K` Command Palette.
- **All Nine Migrated Pages (`frontend/pages/*.html` & `frontend/js/pages/*.js`)**
  1. **Overview** — KPI row, Service Health grid, Top Risks Now cards, and brushable Anomaly Timeline.
  2. **Explore** — Dataset profile, level distribution, Volume-by-Level chart (with Hide INFO toggle), 7 clickable Key Event cards, searchable/sortable Pattern Explorer, and raw matching log lines.
  3. **Anomalies** — Service × Time Swim Lanes heatmap, Metric with Normal Band (`error_rate`, `n_logs`, `p95_latency_ms`, `ram_pct`), and filterable/sortable Anomaly table linked to the Evidence Drawer.
  4. **Incidents** — Master-detail incident list, `Root Cause → Critical Failure → Impact` RCA strip, summary cards, interactive vanilla SVG Evidence Graph, context inspector, and curated agent timeline.
  5. **Predictions** — Service risk cards, forecast charts with widening uncertainty bands and failure thresholds, `Why` factor breakdown, and human-in-the-loop `Approve / Dismiss` actions (persisted with timestamp, never auto-executed).
  6. **Ask LogPulse** — AI chat interface connected to `POST /api/ask` with LLM/Rules status badge, starter cards, inline log evidence viewer, clickable citation buttons opening the Evidence Drawer, and tool-calls/facts inspector.
  7. **Agents** — Live 5-stage pipeline (`Ingest → Log Analysis → Correlation ⇄ Prediction → Advisor`), clickable stage JSON output viewer, tool steps, zoom handoffs, verifier verdicts, LLM calls, and raw JSON trace.
  8. **Validation** — Precision, Recall, F1, false alarms/hour, lead time, 2×2 Confusion Matrix, Failure Scenarios `S1–S5`, Stress Tests `T1–T12`, evaluation history selector, and on-demand evaluation trigger.
  9. **Live Stream** — Real-time polling (`3s`) of `GET /api/status`, received/pending/analysed KPIs, active sources, recent analyses, `Analyse Now` button, and in-browser log submission form (`POST /api/logs`).

### 2. FastAPI Backend Integration (`src/logpulse/api.py`, `src/logpulse/__main__.py`)

Preserved all existing routes and contracts (`/` still redirects to `/docs` so existing CI tests pass untouched), and added:

- Static mount of `frontend/` at `/ui` (plus `/dashboard` redirect to `/ui/`) and startup banner showing the UI URL.
- CORS middleware + `X-Total-Count` response headers on `/api/templates` and `/api/anomalies` with `offset` pagination support.
- Enriched `/api/anomalies/{id}` evidence lines with `level` and `guessed` fields.
- Optional `run_id` query parameter on `/api/trace`.
- New helper endpoints genuinely required by the nine pages:
  - `GET /api/meta` — Run metadata, ordered services, hosts, time bounds, dataset list, LLM provider, and detector band thresholds.
  - `POST /api/pipeline/run` & `GET /api/pipeline/jobs/{job_id}` — Background subprocess pipeline execution and live trace polling.
  - `GET /api/explore/level-volume` & `GET /api/explore/template-series` — Time-bucketed level counts and template volume sparklines.
  - `GET /api/lines` & `POST /api/lines/batch` — Raw log line retrieval by template ID, `±5` surrounding context, or batch file/line references.
  - `GET /api/evidence/diff` — BubbleUp distribution comparison against the baseline period.
  - `GET /api/approvals` & `POST /api/approvals` — Human-in-the-loop decision persistence (`artifacts/approvals.jsonl`, `executed: false`).
  - `GET /api/validation` & `POST /api/validation/eval` — Saved evaluation/stress artifact loading and on-demand run evaluation.

### 3. Automated Tests (`tests/test_frontend_api.py`)

Added automated tests covering:
- HTTP `200` serving of all 31 frontend static assets (HTML, CSS, JS, SVG) and `/dashboard` redirect.
- End-to-end verification of all new FastAPI endpoints against real ingested OpenStack sample logs.
- Static verification of all 15 ES6 JS modules (valid relative imports/exports, matching HTML DOM IDs, and zero `innerHTML` usage).

---

## How to Run Locally (No Docker Required)

```powershell
# 1. Activate the Python 3.11 virtual environment
.\.venv\Scripts\Activate.ps1

# 2. (Optional) Analyse a dataset from CLI, or run it directly from the UI topbar
python -m logpulse run data/sample/OpenStack_2k.log

# 3. Start FastAPI + the UI
python -m logpulse serve --host 127.0.0.1 --port 8000
```

Open **http://127.0.0.1:8000/ui/** in your browser.

### Verification

```powershell
pytest tests/test_live.py tests/test_frontend_api.py
```

---

## Restyle on merge (8 Dec, Madhav's PC)

Merged into `main` with no conflicts. Structure, pages and JavaScript are unchanged; only the visual layer changed:
same palette as the Streamlit dashboard (neutral greys, one blue accent, validated status colours, readable status text
in both themes), system fonts (no Google Fonts download, works offline), no gradients, glows, glass blur, coloured tile
strips or uppercase labels, keyboard hints only on hover, plainer copy. Backend: the allow-all CORS middleware was
removed (the UI is same-origin under `/ui`) and `/ui` files are sent with `Cache-Control: no-cache` so a redeploy never
shows a stale UI.

---

## Full Analytics Chart Suite & Chart Explanations (8 Dec, Parit Gupta — `parit` branch)

Exclusively added and refined by **Parit Gupta (`Parit-gupta`)** across the HTML/CSS/JS frontend (`frontend/`) and FastAPI backend (`src/logpulse/api.py`):

1. **Overview — Risk Distribution by Service** *(Stacked Horizontal Bar)*: High / Medium / Low ratings per service.
2. **Overview — Affected Services & Components** *(Stacked Horizontal Bar)*: Critical / Major / Minor flagged anomalies per service.
3. **Overview — Severity Breakdown (Original Logs)** *(Doughnut Chart)*: Raw log level distribution with explicit note when logs lack severity fields.
4. **Explore — Log Volume Over Time + Burst Threshold** *(Line Chart + Dashed `Mean + 2×Std` Threshold)*.
5. **Explore — Error & Warning Rate Over Time** *(Dual-line `%` Chart)*: Tracks explicit `ERROR %` and `WARN %` per window.
6. **Explore — Top 5 Event Templates Over Time** *(Full-width Multi-line Chart with `% of lines` / `Line count` toggle)*.
7. **Anomalies — Anomaly Score & Detector Family Timeline** *(Multi-line + Operating Threshold)*: Powered by new `GET /api/window-scores` showing D1 (`z-score`), D2 (`new template`), D3 (`PCA`), D4 (`IForest`), and fused vote share vs the `2/4` threshold.
8. **Anomalies — Flagged Anomalies per Time Window** *(Stacked Bar Chart)*: Real flagged anomalies vs S5 normal spikes per time bucket.
9. **Predictions — Indicative Forecast (Trend / EWMA)** *(Confidence Band + Threshold)*: Explicitly badged `Indicative · not validated`, plotting linear forecasts (`±1 s.e.`) or an indicative EWMA projection (`±1.5σ` band vs `Mean + 2σ` warning threshold).
10. **Live Stream — Live Replay Score Stream** *(Streaming Line Chart)*: Chronological fused window scores against the alert threshold with Play / Pause / Reset replay controls and live updates.
11. **Validation — Model & Detector Comparison Benchmark** *(Adaptive Grouped Bar)*: Displays F1 / Precision / Recall vs `fused (LogPulse)` on labelled runs, and transparently compares per-detector vote/flagged rates on unlabelled runs without fabricating F1 scores.

- **User-Friendly Chart Guides:** Added a styled **Purpose & Why it matters** explanation panel (`.chart-guide`) directly beneath every graph across Overview, Explore, Anomalies, Incidents, Predictions, Live Stream, and Validation, and removed all extraneous/unrequested charts to keep each page focused and clean.
- **Backend:** Added `GET /api/window-scores` and `risk_weights` / `risk_thresholds` in `GET /api/meta` (`src/logpulse/api.py`).
- **Tests:** Verified via `pytest tests/test_frontend_api.py` (all static assets, API routes, ES6 imports/exports, HTML DOM IDs, and zero `innerHTML`).

---

## Parallel Log Processing Engine (PLPE) & Worker Pool UI (8 Dec, Parit Gupta — `parit` branch)

Exclusively designed, implemented, tested, and benchmarked by **Parit Gupta (`Parit-gupta`)** inside LogPulse's existing **Log Analysis Agent** (preserving the 4-agent LangGraph architecture and all downstream DuckDB schemas without adding a 5th reasoning agent).

### Architecture & Components (`src/logpulse/ingest/plpe/`)
```text
Raw Logs -> Dataset Analyzer -> Chunk Distributor -> Parallel Worker Pool (Parquet + Checkpoints)
         -> Result Aggregator + Centralized Drain3 (Single-Writer DuckDB)
         -> Validation & Consistency Layer -> Existing 4-Agent Pipeline
```
- **Dataset Analyzer (`analyzer.py`):** Streams metadata + bounded `sniff_lines` (no full-file RAM load), detects format/domain/complexity, selects dynamic workers from `cpu_count()` + `available_memory_mb()` (`src/logpulse/sysinfo.py`), and keeps small datasets (`< 20 MiB` and `< 80,000` lines) on the sequential fast path to avoid Windows `spawn` overhead.
- **Chunk Distributor (`distributor.py`):** Splits large files by byte range while preserving multiline stack traces (`CONTINUATION_RE`); handles `.gz` and UTF-16 as whole-file chunks.
- **Parallel Worker Pool (`worker.py`):** `ProcessPoolExecutor` workers execute format parsing (`formats.py`), field/telemetry extraction (`fields.py`), and stateless 7-regex Drain3 masking (`drain.mask_content()`), writing chunk-scoped PyArrow Parquet files and atomic `.done.json` checkpoints. Includes bounded in-flight backpressure (`workers × 2`), per-chunk timeouts, retries, `BrokenProcessPool` worker-crash recovery + pool rebuild, and checkpoint resume.
- **Result Aggregator + Centralized Drain3 (`aggregator.py`):** Reads worker Parquet chunks in deterministic `(file_index, chunk_id)` order into a single `DrainMiner(pre_masked=True)` and inserts into DuckDB through the single writer (`store.write_session()`), guaranteeing **bit-for-bit identical** template IDs, templates, and downstream anomalies/incidents/predictions.
- **Validation & Consistency Layer (`validator.py`):** Verifies chunk completeness, DuckDB schema compatibility, row count conservation, zero duplicate `(source_file, line_no)`, non-null timestamps, template referential integrity, and frequency conservation.
- **Web UI Integration (`frontend/pages/agents.html`, `frontend/js/pages/agents.js`, `frontend/index.html`, `src/logpulse/api.py`):**
  - Added a topbar **Workers (`Auto / 1 / 2 / 4 / 8`)** selector wired to `POST /api/pipeline/run`.
  - Added a visual **PLPE Pipeline & Worker Pool** card on the **Agents** page (`#/agents`) displaying the 5-stage timing bar, individual **Worker 1..N** cards (real OS PID, chunk IDs, events parsed, share bar, parse time, throughput), and an expandable Chunk Distribution table.
- **Technical Doc:** Full architecture, Drain3 strategy comparison, and configuration guide in [docs/PLPE_ARCHITECTURE.md](docs/PLPE_ARCHITECTURE.md).

### Real Benchmark Results (`scripts/benchmark_plpe.py` — Isolated Subprocesses, Windows 11, 12 Logical CPUs)
*100% identical event counts, Drain3 template counts, and 4-agent outputs verified across all worker counts.*

| Dataset | `w=1` (Seq) | `w=2` | `w=4` | `w=8` | Parse Speedup (`w=4` / `w=8`) | Total Speedup (`w=4` / `w=8`) | Peak CPU (`w=8`) |
|---|---:|---:|---:|---:|---:|---:|---:|
| **40k OpenStack (11.35 MB)** | **3.20s** *(auto stays seq)* | 6.65s | 6.90s | 12.65s | 0.57x / 0.33x | 0.46x / 0.25x | 117.5% |
| **240k Multi-Domain (45.78 MB)** | 17.16s | 21.65s | **16.98s** | 19.39s | **1.50x** / 1.25x | **1.01x** / 0.89x | 255.5% |
| **480k Multi-Domain (91.56 MB)** | 41.85s | 50.69s | **31.80s** | **30.85s** | **2.02x / 2.18x** | **1.32x / 1.36x** | **371.9%** |

### PLPE Commands & Tests
```powershell
python -m logpulse run data/sample --workers 4             # force 4 parallel workers
python scripts/benchmark_plpe.py                           # sequential vs parallel benchmark (w = 1, 2, 4, 8)
pytest tests/test_plpe.py tests/test_frontend_api.py -v    # 12/12 PLPE + frontend/API tests
```
