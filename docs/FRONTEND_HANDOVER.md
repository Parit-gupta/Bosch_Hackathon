# Frontend + Docker handover (lane 2)

For whoever builds the dashboard and the Docker setup. Read `CLAUDE.md` §5 (data contracts) and §7 (pages) too. Deployment target: **Docker on the demo laptop** (`docker compose up --build`, dashboard on http://localhost:8501).

## 1. How to push without breaking anything
- You own **`app/`, `Dockerfile`, `docker-compose.yml`, `.dockerignore`**. Don't edit other files; open an issue (label `lane:dashboard`) if you need a change in the core.
- Work on a branch, open a PR, never push to `main`:
  ```powershell
  git checkout main; git pull --rebase
  git checkout -b dashboard/overview-page
  # ... work ...
  git add app/ Dockerfile docker-compose.yml .dockerignore
  git commit -m "dashboard: overview page shows profile and service tiles"
  git pull --rebase origin main
  git push -u origin dashboard/overview-page
  ```
  CI must pass; Madhav's PC runs the demo and merges. No `Co-Authored-By` lines.
- Before each PR: `python -m logpulse run data/raw/OpenStack` (after `python scripts/get_data.py --full`), then click through every page.

## 2. What data exists right now
Run the pipeline once and everything below is in `data/logpulse.duckdb` and `artifacts/`:

| Source | What's in it | Filled now? |
|---|---|---|
| `runs` table | one row per run: lines, events, parse_rate, formats (JSON), window_s, baseline_start/end, status | yes |
| `events` | one row per log line: ts, service, level, template_id, message (raw line), ids, latency_ms, status_code, `level_inferred` (True = level guessed from words; show it as "guessed") | yes |
| `templates` | template_id, template text, n, first_ts, last_ts, max_level | yes |
| `windows` | per service × window: n_logs, error_rate, warn_rate, p50/p95_latency_ms, ram/disk/vcpu_pct, `in_baseline` (for the green band) | yes |
| `anomalies` | see shape below; `scope` = window or session; `is_normal_spike` rows are S5 "normal" spikes | yes |
| `incidents` | Correlation Agent: timeline (JSON; each entry has `first_line` {file, line, ts, text}), root_cause_candidate, confidence, narrative, `context` (JSON: components, hosts, instances, requests, versions, environment, dependencies; "not found in the evidence lines" when absent) | yes |
| `predictions` | Prediction Agent: risk H/M/L, risk_score, ETA range, `drivers` (JSON: as_of, label, risk_patterns, factors with points, trends), actions (action, confidence, impact, recovery_time) | yes |
| `artifacts/findings.json` | Day 1 summary text + profile | yes |
| `artifacts/runs/<id>/trace.jsonl` | agent steps for the Agents page (`agent`, `event` start/end/tool, `tool`, `duration_ms`, `outputs`) | yes |
| `out/PROFILE.md`, `out/FINDINGS.md`, `out/charts/*.png` | Milestone 1/2 reports and charts (you can embed the PNGs) | yes |

JSON columns are text; `json.loads` them. A real anomaly row (A-0005, full OpenStack):
```json
{
  "anomaly_id": "A-0005", "scope": "session", "service": "nova-compute", "severity": "high",
  "window_start": "2017-05-14 21:42:42", "session_id": "a445709b-6ad0-40ec-8860-bec60b6ca0c2",
  "detectors": ["D1"],
  "votes": {"D1": {"fired": true, "score": 30.234, "reason": "max_latency_ms 5.159e+04 vs baseline 2.054e+04 (z 30.2)"},
            "D2": {"fired": false, "score": 0.0, "reason": ""}, "D3": {"fired": false, "score": 0.0, "reason": ""},
            "D5": {"fired": false, "score": 0.0, "reason": ""}},
  "signals": [{"metric": "max_latency_ms", "observed": 51590.0, "baseline": 20540.0, "z": 30.23}],
  "evidence_line_nos": [{"file": "openstack_abnormal.log", "line": 16731}, {"file": "openstack_abnormal.log", "line": 16728}],
  "is_normal_spike": false, "needs_review": false
}
```
Window anomalies have votes D1–D4 and S5; session anomalies have D1, D2, D3, D5. Show every vote, fired or not.

## 3. Option A: Streamlit (the plan): read directly, no API
```python
from logpulse import store, trace
from logpulse.agents import tools
from logpulse.agents.advisor_agent import answer

run = store.try_read_df("SELECT * FROM runs ORDER BY started_at DESC LIMIT 1")     # empty DataFrame if no run
w = store.try_read_df("SELECT * FROM windows ORDER BY service, window_start")
anoms = tools.top_anomalies(store.read_df, limit=20)                              # list of dicts, JSON decoded
lines = tools.get_log_lines(store.read_df, anoms[0]["evidence_line_nos"])        # [{"file", "line", "text"}]
reply = answer("Why is nova-compute at risk?")    # {"answer", "citations", "intent", "needs_review", "source"}
steps = trace.read_trace()                          # latest run's trace events
```
Rules: always go through `store.try_read_df` / `read_df` (short-lived read-only connections). Never keep a DuckDB connection open, or the pipeline can't publish a new run. Use `plotly` for interactive charts (already installed).

## 4. Option B: a separate web app (React etc.), and live mode
**The API exists now:** `python -m logpulse serve` (port 8000; interactive docs at http://localhost:8000/docs). Logs come in over HTTP (`POST /api/logs` with `{"source": "nova-api.log", "lines": [...]}` or `{"source": ..., "events": [{ts, level, service, message}]}`, or `POST /api/logs/{source}` with a raw text body). All four agents re-run on everything received every 15 s; `GET /api/status` shows lines received, pending and the latest runs. Feed it with `python scripts/ship_logs.py data/raw/OpenStack --rate 5000` (replay) or `--follow <file>`. The Streamlit dashboard keeps working unchanged in live mode: it reads the same database, which each analysis republishes. In Docker run `python -m logpulse serve --host 0.0.0.0` and publish port 8000. If `LOGPULSE_API_TOKEN` is set, POSTs need the header `X-API-Key`. Endpoints:

| Endpoint | Returns |
|---|---|
| `GET /api/run` | the latest `runs` row |
| `GET /api/profile` | `artifacts/findings.json` |
| `GET /api/windows?service=` | `windows` rows |
| `GET /api/templates?limit=15` | top templates |
| `GET /api/anomalies` | anomaly rows (shape above) |
| `GET /api/anomalies/{id}` | one anomaly + its evidence lines `[{"file", "line", "text"}]` |
| `GET /api/incidents`, `/api/incidents/{id}`, `GET /api/predictions` | Day 2 rows |
| `POST /api/logs`, `POST /api/logs/{source}`, `POST /api/analyze`, `GET /api/status` | live mode: send logs, analyse now, stream status |
| `GET /api/trace` | latest run's trace events |
| `POST /api/ask` `{"question": "..."}` | the Advisor's answer object |

## 5. Docker on the laptop (done, verified 7 Dec)
`Dockerfile`, `docker-compose.yml` and `.dockerignore` are in the repo. One image, three services sharing a named volume (`state`) for the database, artifacts and live spool:
- `seed` runs all four agents once (full OpenStack from `./data/raw/OpenStack` if present, mounted read-only; otherwise the committed 2k sample), then exits.
- `api` = `python -m logpulse serve --host 0.0.0.0` on port 8000 (live mode; docs at `/docs`).
- `dashboard` = Streamlit on port 8501, talking to the API at `http://api:8000` for the Live page.
```powershell
docker compose up --build -d          # first build ~2 min (downloads python:3.11-slim + packages)
docker compose ps                     # seed exited 0, api healthy, dashboard running
python scripts/ship_logs.py data/raw/OpenStack --rate 5000 --analyze   # stream logs into the container
docker compose down                   # stop (add -v to also delete the database volume)
```
If port 8000 or 8501 is taken on the host, set `LOGPULSE_API_PORT` / `LOGPULSE_DASHBOARD_PORT` (in `.env` or the shell) before `up`. Claude in Docker: put `LLM_PROVIDER=anthropic` and `ANTHROPIC_API_KEY=...` in `.env`; it is passed at run time and never copied into the image (`.dockerignore` excludes `.env`).

## 6. Pages (built 7 Dec, `app/dashboard.py`), in demo order (CLAUDE.md §7)
1 Overview · 2 Trends (baseline band from `windows.in_baseline`, anomaly markers) · 3 Anomalies (table → votes, signals, evidence lines, normal spikes with reason) · 4 Incidents (timeline with first lines, context, root cause) · 5 Predictions (risk, risk pattern, why, ETA, actions) · 6 Ask · 7 Agents (from the trace: orchestrator → log_analysis tool steps → correlation → zoom → correlation → prediction → advisor; the zoom loop appears only when Correlation asked for it) · 8 Validation (`python -m logpulse check` and `python -m logpulse eval` results in `artifacts/eval/`). All 8 pages plus a Live page exist; `tests/test_dashboard.py` renders every page headlessly.
