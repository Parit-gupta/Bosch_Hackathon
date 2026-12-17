# CLAUDE.md: LogPulse, Predictive Incident Intelligence

Bosch BGSW AI Innovation Hackathon · VIT Chennai · Mon 7 to Tue 8 Dec 2026 · team of 4 · repo: github.com/Parit-gupta/Bosch_Hackathon

**Claude Code: read this whole file and `ARCHITECTURE.md` before any task.** This file is the team's single source of truth: the official problem, scope, data, rules, lanes and plan. `ARCHITECTURE.md` is the design. If a request conflicts with either, say so and ask before going ahead. Keep §0 (live status) and §14 (results) current.

---

## 0. Live status (update after every feature change and before each checkpoint)
| Field | Value |
|---|---|
| Repo | github.com/Parit-gupta/Bosch_Hackathon |
| Dataset in use | LogHub 2k samples in `data/sample/` (OpenStack, HDFS, BGL); full OpenStack via `python scripts/get_data.py --full` into `data/raw/`. Bosch dataset: TBD (ask mentors, §15) |
| Checkpoint times / submission cut-off | TBD (ask mentors, §15) |
| Judging criteria | TBD (ask mentors; §9 has what past editions scored) |
| Architecture | Lean-4 + Verifier (`ARCHITECTURE.md`), chosen 7 Dec from the research report without a 4-way bench (no time) |
| Runtime LLM | **Claude (`claude-opus-5-5`, official `anthropic` SDK), built and tested with a stand-in client; not run live yet (no credentials on this PC).** Off by default (`LLM_PROVIDER=none` = rules text). `LLM_PROVIDER=anthropic` + `ant auth login` (laptop) or `ANTHROPIC_API_KEY` (Docker) turns it on; `python -m logpulse llm` checks the setup. Claude words the findings, the top 3 incidents, the top 3 High/Medium predictions and the briefing (≤ 10 calls per run), and answers open Advisor questions with read-only tools; the Verifier rejects any number or ID not in the facts, then rules text is used |
| Python | 3.11 (`.venv`); Docker image `python:3.11-slim` (`docker compose up --build`: seed run + live API + dashboard, verified on Madhav's PC 7 Dec) |
| Milestone 1 (Setup & Exploration) | **Done, verified 7 Dec ~14:40 IST.** `python -m logpulse explore data/raw/OpenStack` (12.4 s) writes `out/events.parquet` (207,820 rows), `out/windows.parquet`, `out/PROFILE.md` (files, parse rate 100 %, services, levels, top templates, key events, per-service baselines, early signals with real lines) and 8 charts in `out/charts/`. Also checked on HDFS, BGL and Apache samples |
| Milestone 2 (Anomaly Detection) | **Done, verified 7 Dec ~16:25 IST.** Log Analysis Agent now also detects per session (OpenStack VM instance / HDFS block): D1 on slowest operation and errors, D2, D3, D5 n-gram event order. Each agent step is traced. `python -m logpulse detect data/raw/OpenStack` writes `out/FINDINGS.md`, `out/anomalies.parquet`, 2 charts. Full OpenStack: 8 anomalies, 7 in the failure-injected period (5 individual slow VM builds, 2 latency windows), 1 recurring error burst |
| Milestone 3 (Predict & Recommend) | **Done, verified 7 Dec ~16:45 IST.** Correlation Agent: incidents with timeline, root-cause candidate, confidence, dependency order learned from shared request ids (full OpenStack: nova-api → nova-compute, 4,129 requests). Prediction Agent: risk 0–100 → H/M/L per service (end of logs + after each incident), trend time-to-alarm range, playbook actions with confidence/impact/recovery. Advisor answers root cause and what to do from them. Both appear in `out/FINDINGS.md` |
| Works end-to-end (verified live) | `run` on any file or folder through LangGraph (4 agents + Verifier); Log Analysis: parsing (7 formats + fallback), Drain3, windows, quietest-slice baseline, D1–D4, fusion, S5 spike classifier, evidence, `findings.json`; Advisor rules answers with traps; `check` 13/13 unseen logs; dashboard stub (Kiyo is replacing it). Verified 7 Dec ~14:30 IST |
| Accuracy (verified 7 Dec ~17:30 IST, `python -m logpulse eval`) | OpenStack per VM: precision 0.8, recall 1.0, F1 0.889 (4/4 failing VMs, 1 of 2,065 healthy flagged); found 1.1 min **after** the first failing VM started (detection, not early warning). BGL 2k windows: precision 0.67, recall 0.79, F1 0.73 (was 0.44 / 0.09 / 0.14 before the strong-FATAL rule); 31 of 53 anomalies contain alerts. Thunderbird 2k (no alerts): 1 false alarm (was 3), marked needs review. Robustness: `check` = 13/13 unseen runs finish cleanly, chaos folder OK, 5/5 invented LLM numbers rejected |
| Day 2 end to end (verified 7 Dec ~17:15 IST) | **Done except the frontend and Docker (lane 2) and the runtime LLM (deferred).** Zoom handoff runs (Correlation → Log Analysis → Correlation; full OpenStack: 1 zoom, BGL 2k: 3). Incidents carry context (components, instances, versions, environment, dependencies; "not found" when absent) and a timeline with each anomaly's first log line. Predictions name the risk pattern. Advisor answers metric questions ("Why is CPU high?") and root cause with evidence + action. `out/FINDINGS.md` ends with a one-incident walkthrough (the Day 2 checkpoint answer) |
| Live mode: logs over an HTTP API (verified 7 Dec ~19:25 IST) | **Done.** `python -m logpulse serve` starts an API (FastAPI, port 8000): log shippers `POST /api/logs` (raw lines or JSON events) and all four agents re-run on everything received every 15 s (micro-batch over a spool in `data/live/`, same pipeline, atomic publish). Results come back over `GET /api/anomalies`, `/api/incidents`, `/api/predictions`, `/api/trace`, `POST /api/ask`. `scripts/ship_logs.py` replays files as a stream or follows a growing file. Full OpenStack streamed over HTTP (207,820 lines in 20.8 s): background run at 70,312 lines (3 anomalies), final run 12.7 s = **same result as the file run** (8 anomalies, 3 incidents, P-001 nova-compute High 73.3) |
| Dashboard + Docker (verified 7 Dec ~23:15 IST) | **Done.** `app/dashboard.py`: Overview (service health), Trends (normal-period band, anomaly markers), Anomalies (votes, signals, evidence), Incidents (timeline, evidence graph, context), Predictions (risk chart, why, actions), Ask, Agents (graph, steps, Verifier verdicts, LLM calls), Validation (stress + eval), Live. `docker compose up --build -d` on Madhav's PC: seed run (full OpenStack: 8 anomalies, 3 incidents, P-001 High 73.3), API healthy, dashboard on :8501; logs streamed into the container's API were analysed and shown |
| Stress test (verified 7 Dec ~23:30 IST) | `python -m logpulse stress` (164 s) → `out/STRESS.md`: **14 pass, 1 partial, 1 fail, 3 info, 1 n/a.** Pass: scenarios S1–S4 found + S3 root cause + S5 silent, 13/13 unseen, chaos, 1M lines 39 s / 670 MB peak, 6 LLM faults, grounding, determinism, Advisor exam 15/15 + 3/3 traps, prompt-injection safety, live API (200k lines, 0 lost, 3 re-analyses during ingest, GET p95 113 ms), bad requests. Partial: early warning S1 1.6 windows (S2 18, S4 2.0). Fail: HDFS 100k block recall 0.07 (P 0.88, F1 0.13) |
| Ported from Parit's repo (verified 8 Dec ~12:30 IST) | **Done.** Risk score = 7 weighted parts that add up to it (recent anomalies 35, persistence 15, trend 15, recurrence 10, critical 10, blast radius 10, precursors 5; config/settings.yaml): full OpenStack P-001 is now **Medium 65.8** (was High 73.3 from parts summing to 110, clipped). New table `window_scores` (every detector per window): detector-scores chart on Anomalies, per-detector percentile bars in the evidence drawer, detector-alone benchmark on Validation (BGL: fused = D2 alone, F1 0.727). Incidents: ranked root-cause candidates, labelled weighted graph links, "what the evidence can't tell us". Overview: risk and severity by service. Explore: template drift, unique message types, bursts (× median). Playbook actions carry basis + risk of acting. Live page: upload/paste with a per-line format check. "What this tells us" line under each new chart. D5 bigram surprise tried and reverted (DECISIONS.md) |
| New main UI (8 Dec ~12:30 IST) | **Parit's HTML/CSS/JS frontend (`frontend/`) is the main UI**, served by the API at `/ui` (`python -m logpulse serve` → http://127.0.0.1:8000/ui/; Docker API port → `/ui`). Restyled to the dashboard palette on merge. Hosted demo https://logpulse-2yig.onrender.com runs the API + UI on one port and opens on `/ui` (`LOGPULSE_ROOT=ui`); log ingestion is off there (`LOGPULSE_HOSTED`). Streamlit (`app/`) stays as the second UI on :8501 in Docker |
| Gemini provider (8 Dec) | `LLM_PROVIDER=gemini` + `GEMINI_API_KEY` (free, Google AI Studio) words findings, narratives, predictions and Advisor answers through the same masking + Verifier; tested with a stand-in HTTP response (`tests/test_llm_gemini.py`). **Verified live 8 Dec ~13:50 IST** with `gemini-3-flash-preview` (2.5-flash returns 404 for new keys): full OpenStack run used the 10-call budget, every returned text passed the Verifier (one narrative fell back to rules), Advisor answers `source=llm`; Docker on :8001 too |
| Local LLM via Ollama (verified 8 Dec ~14:20 IST) | **Demo default.** `LLM_PROVIDER=ollama`, `qwen3:8b` on the RTX 5050 (8 GB). Full OpenStack: 10 calls, every text passed the Verifier (2 narratives after one retry), run 1 min 46 s; Advisor answers 4–6 s (long summaries ~40 s); Docker reaches it via `host.docker.internal:11434`. Gemini free tier = 20 requests/day per model (`gemini-3.1-flash-lite` still has quota) |
| Works but simulated or mocked (say so in the demo) | Claude is built but not run live on this PC (no credentials): without `LLM_PROVIDER=anthropic` + a sign-in or key, every sentence is rules text. Scenario S1–S5 logs are synthetic (the 2k sample repeated into 6 h). HDFS 100k recall is weak (0.07) |
| Next up | Sign in to Claude (`ant auth login` or `ANTHROPIC_API_KEY`) and run `python -m logpulse llm`; HDFS recall: try D3 without per-template standardisation with a time-split check (DECISIONS.md); rehearse the demo on the Docker deployment |

---

## 1. The problem (transcribed from the official slides)
**LogPulse, Predictive Incident Intelligence.** Build an AI multi-agent system that analyses historical application and infrastructure logs to detect abnormal behaviour, spot emerging issues, predict failures before they happen and recommend actions, with evidence for every claim.

### Day 1: "Build the System's Eyes"
*Explore the logs, understand the system behaviour, and detect early signals of potential issues.*
1. **Ingest & explore:** load the provided log dataset (application + infrastructure); explore log formats and schema (JSON, text, structured); understand log sources, services and time range.
2. **Parse & structure:** clean and normalise (remove noise, unify fields); extract timestamp, service, level, error code, message, resource; convert into a queryable structured format (CSV / Parquet / index).
3. **Discover key events & metrics:** identify important events (errors, warnings, restarts, slow requests, timeouts); compute baseline metrics (log volume, error rate, response time, CPU/memory if available); visualise initial trends and patterns.
4. **Detect early anomalies:** basic detection (threshold / statistical / ML); unusual error spikes, response-time increases, resource-usage anomalies; highlight early-warning signals **with evidence (log snippets, metrics, time window)**.
5. **Summarise & share insights:** key findings; top anomalies and affected services/components; insights to feed Day 2 (correlation & prediction).
- **Milestone 1 (Setup & Exploration):** load and explore the dataset; understand log format and structure; identify key services, events and metrics.
- **Milestone 2 (Anomaly Detection):** **build the Log Analysis Agent**; detect unusual patterns and error spikes; identify early-warning signals with evidence.
- **Day 1 checkpoint question:** *"Show us how you explored the logs, what key patterns you found, and what early signals indicate risk."*
- Expected outcome: logs ingested → structured log data → key metrics & trends → early anomalies → findings & evidence.

### Day 2: "Build the System's Brain & Advisor"
*Correlate, predict and recommend to complete the end-to-end solution.*
1. **Correlate & enrich events:** correlate related log events across services and time; enrich with context (service, environment, version, dependency); build an event timeline.
2. **Predict incidents & failures:** use ML/AI models; identify risk patterns (error spike, resource saturation, increasing latency); score and prioritise risks (High / Medium / Low).
3. **Generate actionable recommendations:** remediation for predicted or ongoing issues; next best actions (restart service, scale up, clear queue); confidence and impact (e.g. expected recovery time).
4. **Build the Advisor Agent** (LLM / rules / tools): answer natural-language queries ("Why is CPU high?", "What should I do?"); explain the root cause using evidence from logs, metrics and predictions.
5. **End-to-end demonstration:** integrate all components into one workflow; demonstrate correlation, prediction and recommended actions; simple dashboard with insights (events, risk, actions).
- **Milestone 3 (Predict & Recommend):** **build the Correlation and Prediction Agents**; predict potential incidents or service failures; generate actionable, explainable recommendations.
- **End-to-end demo must show:** the complete multi-agent workflow; detected anomalies, predicted incident and risk; the evidence and recommended actions; a simple, intuitive dashboard.
- **Day 2 checkpoint question:** *"Show the end-to-end working solution that correlates, predicts and recommends with clear evidence."*

### Scenarios to analyse (slide) and how we cover them
| # | Scenario | Covered by |
|---|---|---|
| S1 | Increasing errors before a failure | D1 error-rate z-score + trend slope + precursor templates (§4) |
| S2 | CPU / memory rising before degradation | resource features + D1 + trend + time-to-threshold (§4) |
| S3 | Errors in several services, root cause in one | Correlation Agent: shared keys + earliest anomalous component, sharpened by the zoom handoff (§4) |
| S4 | Response-time spike before an outage | latency p95 + 5xx rate + volume drop per window (§4) |
| S5 | Normal spikes vs real anomalies | spike classifier with a stated reason (§4) |

### Expected deliverables (required)
Working prototype (web or Docker) · multi-agent implementation (**3 to 5 agents**) · dashboard/UI with insights (events, predictions, risks) · prediction results with explanation (**why & what next**) · short presentation (**≤ 5 minutes**).
**Stretch (optional):** root cause analysis with evidence graph · trend forecasting (time to failure) · natural-language query ("What's with your logs?") · interactive dashboard with service health & risk · LLM/agentic framework (LangGraph / CrewAI).

### Out of scope (do not build)
Full monitoring platform (Dynatrace, Grafana integration) · live integration with production systems (our live mode is a local ingest API fed by our own shipper script, not a production hookup) · complex infrastructure (Kubernetes, multi-cluster) · anything that affects other teams or shared infrastructure (so: no multi-GB downloads on venue Wi-Fi, no network scans, no load tests).
Slide motto: *"Build Responsibly. Experiment Safely. Create Impact."*

---

## 2. Data
Slide guidelines for the dataset: application and infrastructure logs (e.g. HDFS, BGL, OpenStack); normal and abnormal operating periods; timestamps, service/component identifiers, error and warning events; CPU, memory and performance metrics (if available); at least one known failure scenario (for validation).

**Ask mentors (§15):** is the dataset provided (where?) or do we choose one? Will judging use unseen data?
**Our default: OpenStack (LogHub).** It has three services, API response times, resource metrics and injected failures, and it is small (207,820 lines, 59 MB; `OpenStack.tar.gz` is 5.4 MB). BGL (per-line labels) and HDFS 100k (session labels, from `logpai/loglizer`) are for extra validation.
Sources: https://github.com/logpai/loghub (2k-line samples plus pre-parsed `*_structured.csv` files to check our parser against) and full sets at https://zenodo.org/records/8196385.

In the repo:
- `data/sample/`: OpenStack, HDFS and BGL 2k logs plus their `_structured.csv` and `_templates.csv` (parser checks). Develop on these.
- `data/unseen/`: the other 13 LogHub 2k logs. **Never tune on these.** They exist only for `python -m logpulse check` (our hidden-test proxy).
- `data/raw/` (gitignored): full datasets, fetched with `scripts/get_data.py`.
- `data/labels/`: notes and label files for evaluation (lane 3).

| Dataset | Line format (verified on the 2k samples) | Useful keys and metrics | Labels |
|---|---|---|---|
| HDFS | `081109 203615 148 INFO dfs.DataNode$PacketResponder: <msg>` = `<Date yyMMdd> <Time HHmmss> <Pid> <Level> <Component>: <Content>` | block id `blk_-?\d+` = session key | per block, `anomaly_label.csv`, only in the full HDFS_v1 download (or loglizer's HDFS 100k) |
| BGL | `- 1117838570 2005.06.03 R02-M1-N0-C:J12-U11 2005-06-03-15.42.50.675872 R02-M1-N0-C:J12-U11 RAS KERNEL INFO <msg>` = `<Label> <Epoch> <Date> <Node> <Time> <NodeRepeat> <Type> <Component> <Level> <Content>` | node location R(rack)-M(midplane)-N(node card) for location correlation | first column: `-` = normal, anything else = alert category (e.g. `KERNDTLB`); in the 2k sample too. **The parser drops this column**; only `evaluate.py` reads it |
| OpenStack | `nova-api.log.1.2017-05-16_13:53:08 2017-05-16 00:00:00.008 25746 INFO nova.osapi_compute.wsgi.server [req-<uuid> …] <msg>` = `<Logrecord> <Date> <Time> <Pid> <Level> <Component> [<ADDR>] <Content>` | service = Logrecord prefix (nova-api / nova-compute / nova-scheduler); `req-<uuid>` and `[instance: <uuid>]` link events across services; latency `status: 200 len: 1893 time: 0.2477829` (seconds); resources `Final resource view: … phys_ram=64172MB used_ram=2560MB phys_disk=15GB used_disk=20GB total_vcpus=16 used_vcpus=1` | full download has normal and abnormal (failure-injected) logs with labels; the 2k sample has none |

Time spans differ hugely (2k samples: OpenStack ≈ 15 minutes, HDFS ≈ 38 hours, BGL ≈ 7 months), so window size must adapt to the data (§4).
**Labels are for evaluation only.** Never use them as features, in prompts, or to pick thresholds on the data we report results on. A past edition's mentors asked exactly this: "How do you guard against reading the answers?"
Never commit `data/raw/`.

---

## 3. Architecture: Lean-4 + Verifier (details in `ARCHITECTURE.md`)
**Principle: code computes, the LLM explains.** Every number, score and ID comes from deterministic code. The LLM (when one is configured) sees only computed facts, masked. The Verifier rejects any generated sentence that mentions a number or ID not in those facts, and the rules text is shown instead.

```text
raw logs ─► [1 Log Analysis] ─► [2 Correlation] ─► [3 Prediction] ─► [4 Advisor] ─► dashboard / CLI
                  ▲   zoom request (≤1 per incident, ≤3 per run)  │
                  └─────────────────────────────────┘
every LLM sentence ─► [Verifier] ─► approved | rules text | "needs human review"
```
- 4 agents, one per slide milestone (Log Analysis = Day 1 Milestone 2; Correlation + Prediction = Milestone 3; Advisor = Day 2), orchestrated by a LangGraph `StateGraph` with a plain sequential fallback.
- Detectors are tools inside the Log Analysis Agent, not agents. They vote; the dashboard shows every vote.
- The Verifier is a deterministic guardrail (no LLM). Weak evidence → "needs human review" with the findings, never a guess.
- Every node appends its inputs, outputs and timing to `artifacts/runs/<run_id>/trace.jsonl`; `artifacts/runs/latest.txt` names the newest run.

---

## 4. Methods (defaults; change one only with a DECISIONS.md entry)
**Parsing:** known regexes for OpenStack, HDFS, BGL and syslog, JSON lines and CSV, plus a generic fallback (timestamp + level + rest = message). Never fail on an unknown format: degrade, and report parse rate and skipped lines. Lines without a timestamp attach to the previous event (stack traces). No timestamps at all → line order is used as time, and the profile says so.
**Templates:** Drain3 with masking (block id, IP, UUID, hex, numbers), `sim_th 0.7`, `depth 5`. OpenStack groups badly under Drain3, so its fields (status, len, latency, instance, request id, resource view) come from regexes.
**Windows:** group events per service into fixed time windows. Size is picked automatically for about 150–400 windows (clamped to 10 s – 1 h), measured on the time that has logs when the data has long gaps; `--window` overrides. Empty windows are kept for up to 3 windows after activity (silence after an outage shows; collection gaps don't). **Sessions** by key (HDFS block, OpenStack instance, request id) when a key exists. Files with "label" in the name are never ingested.
**Features per service × window:** log volume, error rate, warn rate, count per template, new and rare templates (vs baseline), keyword families (restart, timeout, connection refused, out of memory, disk), latency p50/p95 and 5xx rate (if present), used_ram / used_disk / used_vcpus as % of total (if present).
**Baseline:** the **quietest contiguous 30–40 % slice** of the timeline (lowest error+warn rate; earliest on ties). Robust statistics (median, MAD), not mean/std. Labels never used.
**Detectors (each returns a score and a reason):**
- **Levels the program wrote vs levels we guessed:** lines without a level field (syslog, some generic logs) get a level guessed from words ("unable", "failed"). Guessed levels are stored (`events.level_inferred`) and shown, but **never vote**: the error rate D1/D4 use and the "severe" check in D2 count only real levels. Apache/nginx `[error]`-style levels are real levels.
- D1 robust z-score (|z| ≥ 3.5) on error rate, volume (spike or silence), latency p95, 5xx rate, resource %, **and** beyond the baseline's 99.5th percentile (patterns that recur in the normal period don't alarm). Rates need ≥ 5 lines and ≥ 2 errors in the window; p95 needs ≥ 5 timed requests; partial first/last windows are excluded from volume. Warn rate is charted but does not vote. Volume drops never vote alone.
- D2 template novelty/rarity vs baseline, weighted up for WARN/ERROR/FATAL. **Strong form:** a message type the program itself marked FATAL that never occurred in the normal period is strong evidence on its own (catches lone severe lines in sparse windows).
- D3 PCA reconstruction error (SPE) on log-scaled counts of templates the baseline knows (novelty is D2's job).
- D4 IsolationForest on known-template counts plus rates; report the top contributing features.
- D5 n-gram next-event model with backoff and an end-of-session token (sessions; windows when no key exists).

**Fusion:** an anomaly needs ≥ 2 detectors to vote, or D1 alone with |z| ≥ 6, or D2's strong form (a never-seen FATAL message type). Severity comes from the votes and the strongest signal (strong D2 is at least medium).
**S5 spike classifier:** for every volume spike, label it *normal* if the error/warn rate stays within baseline, all templates are known and latency/resources are flat, and it lasts one window; label it *anomaly* if errors, new templates, latency or resources move with it, or it persists ≥ 2 windows. Store and show the reason either way.
**Evidence (every anomaly, no exceptions):** `anomaly_id`, window, service, detector votes, observed vs baseline values, top templates and 3–10 raw log lines (line numbers + text). Fewer than 3 lines → `needs_review`.
**Correlation (Day 2):** link anomalies within ±2 windows that share a key (request id, instance id, block id, node/midplane) or a dependency order **learned from shared ids** (no hard-coded service names). Root-cause candidate = the earliest anomalous component in the chain; confidence from the amount of supporting evidence. Zoom: Correlation may ask Log Analysis to re-run detection at finer windows around an incident (≤ 1 per incident, ≤ 3 per run).
**Prediction (Day 2):**
- Trend: slope of error rate / latency / resource usage over the last k windows; time-to-threshold by linear extrapolation, shown as a range, marked "low confidence" when R² < 0.5.
- Precursors: templates over-represented in the N windows before earlier incidents (learned on the first half of the timeline only).
- Risk score 0–100 = 7 parts, each weight × a 0–1 value, weights summing to 100 (recent anomalies 35, persistence 15, trend 15, recurrence 10, critical 10, blast radius 10, precursors 5; reasons in `config/settings.yaml`), so the parts add up to the score: High ≥ 70, Medium 40–69, Low < 40.

**Recommendations:** `config/playbook.yaml` maps patterns to actions (memory saturation → scale up / raise memory limit; upstream dependency errors → restart the upstream service; disk errors → free disk / rotate logs; queue backlog → clear queue / scale consumers), each with confidence, expected impact and expected recovery time. **We recommend; we never execute.** A human approves every action. When evidence is weak, the system says "needs human review" and shows what it found instead of guessing.
**Evaluation (when labels exist):** precision, recall and F1 at window/session level; false alarms per hour; **lead time** = how long before the known failure the first warning fired. Split by time: tune on the early part, report on the rest.

---

## 5. Data contracts (`src/logpulse/schema.py`; change only on Madhav's PC, tell Kiyo)
- `runs`: run_id, input_path, formats, parse_rate, n_lines, n_events, n_skipped, window_s, baseline_start, baseline_end, started_at, finished_at, llm_provider, llm_calls, status, notes
- `events`: line_no (1-based, per file), source_file (path relative to the input), ts (UTC), service, host, level, component, template_id, message (the raw line, used as evidence), session_id, request_id, instance_id, latency_ms, status_code, level_inferred (True = no level field; level guessed from words, never votes)
- `templates`: template_id, template, n, first_ts, last_ts, max_level
- `metrics`: line_no, source_file, ts, service, host, name, value (resource % and other numeric fields)
- `windows`: service, window_start, window_end, n_logs, n_error, n_warn, error_rate, warn_rate, n_new_templates, n_rare_templates, p50_latency_ms, p95_latency_ms, rate_5xx, ram_pct, disk_pct, vcpu_pct, keyword counts, template_counts (JSON), in_baseline
- `sessions`: session_id, service, start_ts, end_ts, n_events, n_error, event_seq (JSON), in_baseline
- `anomalies`: anomaly_id (`A-0001`), service, window_start, window_end, scope (window/session), session_id, detectors (JSON list), votes (JSON: per detector fired, score, reason), score, severity, signals (JSON: metric, observed, baseline, z), is_normal_spike, reason, needs_review, evidence_line_nos (JSON list of `{"file", "line"}`), top_templates (JSON)
- `window_scores`: service, window_start, window_end, d1–d4 score and fired, n_votes, is_anomaly (every detector per service × window; charts and the detector benchmark)
- `incidents`: incident_id (`I-001`), start_ts, end_ts, services, anomaly_ids, root_cause_candidate, confidence, timeline (JSON; each entry has `first_line` = the anomaly's most telling log line), title, narrative, narrative_source, needs_review, context (JSON: components, hosts, instances, requests, versions, environment, dependencies, candidates = ranked root-cause candidates, graph = labelled weighted links between the anomalies)
- `predictions`: prediction_id (`P-001`), service, risk (H/M/L), risk_score, eta_minutes_low, eta_minutes_high, eta_confidence, drivers (JSON: as_of, label, risk_patterns, factors, trends), actions (JSON: action, confidence, impact, recovery_time), evidence_ids, explanation, explanation_source, needs_review
- `verifier_log`: run_id, ts, agent, kind, verdict, rejected_tokens (JSON), text_source
- `artifacts/findings.json`: Day 1 summary = dataset profile + top anomalies + affected services + early signals
- **Store rule:** the pipeline writes `data/logpulse.tmp.duckdb`, then atomically replaces `data/logpulse.duckdb`. Readers (dashboard, Advisor) use `logpulse.store.read_df(sql)`: short-lived read-only connections that never hold the file open.

---

## 6. Stack, layout and commands
Python 3.11 · pandas + pyarrow · DuckDB (one file, `data/logpulse.duckdb`) · drain3 · scikit-learn · plotly · matplotlib (PNG charts) · Streamlit · FastAPI + uvicorn (live mode API) · LangGraph · pydantic · python-dotenv · pyyaml · pytest. anthropic SDK (Claude, the runtime LLM; optional at run time). Exact versions are pinned in `requirements.txt`; the full freeze is in `requirements.lock`.
Runtime LLM goes through one wrapper, `src/logpulse/llm.py`: provider and model from `.env`, 20 s timeout, 1 retry, returns rules text on any failure. Don't hard-code model names.
Some team laptops run Windows: use `pathlib`, keep the run path pure Python (no bash-only steps), and give PowerShell equivalents in the README.

```text
Log-pulse/
├── CLAUDE.md  ARCHITECTURE.md  README.md  JUDGING.md  DECISIONS.md
├── requirements.txt  requirements.lock  pyproject.toml  .env.example
├── Dockerfile  docker-compose.yml          # lane 2 (Kiyo)
├── config/            settings.yaml  playbook.yaml
├── data/              sample/  unseen/  labels/  raw/ (gitignored)
├── docs/              TEAM.md  data-notes.md  robustness.md  demo-script.md  research/
├── scripts/           get_data.py  check_parser.py  ship_logs.py (sends logs to the API)
├── src/logpulse/
│   ├── __main__.py    # CLI: ingest | analyze | correlate | predict | run | eval | ask | check
│   ├── schema.py  store.py  settings.py  context.py  trace.py  llm.py  verifier.py  masking.py
│   ├── api.py  live.py   # live mode: HTTP ingest + read API, spool + background re-analysis
│   ├── ingest/        formats.py  reader.py  drain.py  fields.py
│   ├── analysis/      features.py  detectors.py  sequences.py  fusion.py  evidence.py  findings.py
│   ├── correlate.py  predict.py  recommend.py  evaluate.py  checks.py  explore.py  detect.py
│   ├── scenarios.py  stress.py  sysinfo.py   # S1-S5 injection, stress test T1-T12 + live load
│   └── agents/        graph.py  analysis_agent.py  correlation_agent.py  prediction_agent.py
│                      advisor_agent.py  tools.py
├── app/dashboard.py   # Streamlit, lane 2 (Kiyo)
├── artifacts/         # findings.json, runs/<run_id>/trace.jsonl, eval reports
├── out/               # Milestone 1: PROFILE.md + charts/ (committed), *.parquet (gitignored)
└── tests/             # smoke + robustness tests
```

These commands must keep working on `main` at all times:
```bash
python -m logpulse run data/sample/OpenStack_2k.log    # full pipeline on the demo sample
python -m logpulse explore data/raw/OpenStack          # Milestone 1: out/PROFILE.md, Parquet, charts
python -m logpulse detect data/raw/OpenStack           # Milestone 2: out/FINDINGS.md, anomalies.parquet, charts
python -m logpulse run <any file or folder>            # must work on unseen data, no code change
python -m logpulse check --quick                       # unseen + chaos + grounding, LLM off
python -m logpulse eval                                # metrics vs labels, when labels exist
python -m logpulse ask "Why is nova-compute at risk?"  # Advisor from the CLI
python -m logpulse llm                                 # check the runtime LLM (Claude) setup with one tiny call
python -m logpulse scenarios                           # inject failures S1-S5 into normal logs and score detection
python -m logpulse stress [--quick]                    # stress test T1-T12 + live API load -> out/STRESS.md
python -m logpulse serve                               # live mode: API on :8000, logs via POST /api/logs (docs at /docs)
python scripts/ship_logs.py data/raw/OpenStack --rate 5000 --analyze   # stream files into the API
streamlit run app/dashboard.py
docker compose up --build                              # dashboard on http://localhost:8501
```

---

## 7. Dashboard (Streamlit, lane 2), pages in demo order
1. **Overview:** dataset profile (lines, parse rate, time range, services, levels, top templates) and service health tiles with H/M/L risk.
2. **Trends:** volume, error rate, latency and resources per service, with the baseline band and anomaly markers.
3. **Anomalies:** table → click → evidence (detector votes, signals vs baseline, raw log lines), including spikes classified as normal, with the reason.
4. **Incidents (Day 2):** event timeline and evidence graph (services → anomalies → log lines), root-cause candidate, zoom result.
5. **Predictions (Day 2):** risk, time-to-failure range, why, what next (actions with confidence, impact, recovery time).
6. **Ask:** Advisor chat; every answer shows the IDs and log lines it cites, or "needs human review".
7. **Agents:** the graph and live trace of the run (which agent ran, inputs, outputs, time, zoom requests, Verifier verdicts).
8. **Validation:** precision/recall and lead time on the known failure scenario; robustness check results.

---

## 8. Rules for Claude Code in this repo
1. The spec is this file plus `ARCHITECTURE.md`. Build what is on today's plan (§11) and the demo path (§12). For anything else, ask first.
2. Make the smallest change that works. No refactors, no new dependencies and no new agents without asking.
3. **Numbers come from code, never from the LLM.** Every LLM call goes through `llm.py` (timeout + fallback) and its output through `verifier.py`.
4. **Generalise.** No templates, thresholds or service names hard-coded to one file (format regexes are fine). Everything must run on a new dataset with one command.
5. **Labels only in `evaluate.py`.** Never in features, prompts or threshold selection on reported data. Never tune on `data/unseen/`.
6. **Mask before any external LLM call:** IPs, UUIDs, user/tenant IDs and tokens become placeholders (`masking.py`).
7. Large files: stream or chunk. Develop on the 2k samples, then run on full data. Never load more than 1 GB into pandas at once.
8. Commit after every working state, message `<area>: <what works now>`. Pull with rebase before pushing. No `Co-Authored-By` trailers: commit authorship is each person's contribution record.
9. Each lane owns its paths (§10). Tell the owner before editing another lane's files. Shared contracts (`schema.py`, `store.py`, `requirements.txt`, `config/`, this file) change only on Madhav's PC.
10. Secrets live in `.env` (gitignored). Keep `.env.example` current, with variable names only.
11. When something becomes Working, Partial or Mocked, update §0 and add the measured numbers to §14.
12. Log every non-obvious choice as one line in `DECISIONS.md`, in your lane's section (decision · why · alternative rejected), so any of us can explain it to the mentors.
13. Keep the GitHub repo **private** until the mentors ask for a link: other teams' public repos are readable by everyone. Don't copy code from other teams.
14. Never say a feature works unless it ran in this session. Otherwise write "not verified".

---

## 9. What the judges look for (known, plus past BGSW campus editions)
- Official criteria for this event: TBD (ask mentors).
- PES University edition (Oct 2026): assigned teams, elimination at the end of each day, pitch to a panel at the end of day 2. Mentors judged teamwork, communication and quality of effort. Coding agents were allowed, but **every decision had to be explained**; planning and communication beat flashy features.
- That edition scored its checkpoints as Eyes 10 · Brain 20 · Hands 20 · **hidden test 30**, where mentors ran unseen cases live. Expect unseen data here too: robustness on new logs matters most.
- Mentor probes seen there: can someone else run it? how do you avoid reading the answers? what if the system can't decide? (Answer: "needs human review" with findings, never a guess.)
- Strong past teams had clear agent roles, a rules fallback, evidence on every claim, human approval before actions, an honest list of what is mocked, and a JUDGING.md that maps each requirement to a command that proves it.
- Research on 56 repos from earlier editions: `docs/research/previous-editions-report.md`.

---

## 10. Team of 4: lanes
| Lane | Owner | Where | Owns (only they edit) | Day 1 | Day 2 |
|---|---|---|---|---|---|
| 1 Core + integration | Madhav | his PC, Claude Code | `src/logpulse/**`, `config/`, `scripts/`, `tests/`, `.github/`, `CLAUDE.md`, `ARCHITECTURE.md`, `DECISIONS.md` (lane 1 section), `requirements*`, `pyproject.toml`, `.env.example` | scaffold, Log Analysis Agent + tools, Verifier, findings, full OpenStack run | Correlation + zoom, Prediction + playbook, Advisor, LLM adapter, eval, robustness fixes |
| 2 Dashboard + Docker | Madhav (teams reshuffled 7 Dec evening; was Kiyo) | his PC, Claude Code | `app/`, `Dockerfile`, `docker-compose.yml`, `.dockerignore` | pages 1–3 | pages 4–8, Docker |
| 3 Data + robustness | TBD | own laptop | `docs/data-notes.md`, `docs/robustness.md`, `data/labels/`, `notebooks/` | data notes, parser check, label notes | unseen + chaos runs → issues; Advisor exam questions |
| 4 Product + pitch | TBD | own laptop / GitHub web | `README.md`, `JUDGING.md`, `docs/pitch/`, `docs/demo-script.md` | mentor answers, clean-laptop README test, JUDGING.md, Day 1 checkpoint script | slides, demo script, backup recording, rehearsals, UX review |

**Git rules:** `main` always runs, and only Madhav's session merges into it. Everyone else works on a branch named `<lane>/<topic>` and opens a PR; CI must pass, then Madhav's PC runs the demo command and squash-merges. `git pull --rebase` before you start and before you push. Never commit `.env`, `data/raw/`, `*.duckdb` or `artifacts/runs/`. Step-by-step setup for each person: `docs/TEAM.md`.

Everyone must be able to explain the whole pipeline in 60 seconds (`ARCHITECTURE.md` §10). Pitch speaker(s): TBD.

---

## 11. Plan
**Mon (Day 1). Goal: Milestones 1 and 2.**
1. Scaffold, walking skeleton, sample data, CI, team onboarding (Madhav). Teammates: set up Python 3.11 and clone (`docs/TEAM.md`).
2. Log Analysis tools I: formats + fallback, chunked reader, Drain3, field regexes, profile → events/templates; parser check (Madhav). In parallel: dashboard pages 1–3 (Kiyo) · data notes (lane 3) · mentor answers + README test (lane 4).
3. Log Analysis tools II: windows + sessions, baseline, D1–D4, fusion, spike classifier, evidence → anomalies (Madhav).
4. Verifier v1, `findings.json`, Log Analysis node complete; D5 if time (Madhav).
5. Full OpenStack run, `check --quick`, update §0 and §14, rehearse the Day 1 checkpoint answer (§13) with lane 4's script (everyone).

**Tue (Day 2). Goal: Milestone 3 and the end-to-end demo.**
1. Correlation (+ zoom), Prediction + playbook, Advisor (Madhav) · pages 4–8 + Docker (Kiyo) · unseen/chaos runs + Advisor exam (lane 3) · slides + JUDGING.md (lane 4).
2. LLM adapter once the provider is decided; eval on OpenStack, HDFS 100k and BGL; S1–S5 scenario injection; fix what lane 3 found.
3. **Feature freeze at least 2 h before the final demo:** only bug fixes, JUDGING.md, slides and two full rehearsals after that.

---

## 12. Demo path and ≤ 5-minute pitch
**Demo path (must never break):** `run` on the dataset → Overview → Trends with anomaly markers → open the top anomaly's evidence and detector votes → (Day 2) incident timeline with root-cause candidate → prediction with why & what next → Advisor answers "Why is <service> at risk?" and "What should I do?" with cited log lines (or "needs human review") → Agents trace with Verifier verdicts.
**Pitch:** problem 0:30 · live demo 2:30 · architecture + agents 0:45 · validation numbers (lead time, precision/recall, robustness checks) 0:45 · limitations + next steps 0:30. Keep a screen recording of the demo as a backup in case the Wi-Fi or the LLM fails.

---

## 13. Checkpoint answers to prepare
- **Day 1:** "How did you explore the logs, what patterns did you find, what early signals indicate risk?" → profile numbers, top templates, baseline charts, then the top 3 anomalies with evidence and why each is an early signal.
- **Day 2:** "End-to-end: correlate, predict, recommend with clear evidence" → one incident traced from the first anomaly to the recommended action, with evidence at each step.
- **Likely probes:** why 4 agents and not 20? (research: shortlisted designs were small; every agent maps to a milestone) · why these detectors and thresholds? · false-alarm rate? · how do you tell normal spikes from anomalies? · what does the LLM do vs the code? · how do the agents hand off? (state + the zoom request) · what happens with a new log format? (generic fallback, parse rate reported) · what if the LLM is down? (rules text, same numbers) · how would this scale in production?

---

## 14. Results (numbers only from code output; give the command and the output path)
| Time | Dataset | Metric | Value | Command / artifact |
|---|---|---|---|---|
| 7 Dec 14:05 IST | LogHub 2k samples | template grouping accuracy vs LogHub ground truth | HDFS 0.998 · BGL 0.879 (113 vs 120 templates) · OpenStack 0.415 | `python scripts/check_parser.py` |
| 7 Dec 14:30 IST | 13 unseen LogHub 2k logs | no crash · parse rate · timestamp rate | 13/13 pass · 1.000 · 1.000 | `python -m logpulse check` |
| 7 Dec 14:30 IST | Full OpenStack (207,820 lines, 3 files) | end-to-end time (laptop) | 10.3–10.7 s (Log Analysis 8.8 s) | `python -m logpulse run data/raw/OpenStack` |
| 7 Dec 14:35 IST | Full OpenStack | anomalies | 3. Two in the failure-injected file (`openstack_abnormal.log`, 14 May 21:00–21:50): nova-compute p95 VM spawn/build time 29.8 s and 31.7 s vs baseline 21.1 s (z 8.3, 10.1), builds up to 51.6 s; one periodic image-cache error burst (normal file) | same; `anomalies` table, evidence lines 16728–17237 |
| 7 Dec 16:25 IST | Full OpenStack, 2,069 VM sessions (1,314 in baseline) | session anomalies | 5, all in the failure-injected file, all slow builds: 51.6 s, 42.8 s, 32.1 s, 30.3 s, 27.6 s vs baseline 20.5 s (z 30.2, 21.7, 11.3, 9.5, 6.9). Total anomalies 8; window votes D1 26 · D2 0 · D3 1 · D4 10; session votes D1 5 · D2 0 · D3 2 · D5 3 | `python -m logpulse detect data/raw/OpenStack` → `out/FINDINGS.md` |
| 7 Dec 16:45 IST | Full OpenStack | incidents · predictions | 3 incidents: I-001 (3 anomalies, conf 0.80) and I-002 (4 anomalies, conf 0.90), both slow VM builds rooted at nova-compute on 14 May; I-003 one recurring error burst (conf 0.50, needs review). Predictions: nova-compute **High 73.3** just after I-001 (top action: scale out and check the slowest dependency), Medium 61.7 after I-002; all services Low at the end of the logs | same; `incidents`, `predictions` tables |
| 7 Dec 17:00 IST | Full OpenStack vs `anomaly_labels.txt` (4 failing VMs) | session-level P / R / F1 · lead time | 0.8 / 1.0 / 0.889 (FP: d7d68893, 27.6 s build, z 6.9) · −1.1 min (first anomaly known 1.1 min after the first failing VM started). OpenStack is our development set: tuned while looking at it (no labels), so optimistic | `python -m logpulse run data/raw/OpenStack` then `python -m logpulse eval` → `artifacts/eval/<run_id>.json` |
| 7 Dec 17:00 IST | BGL 2k (143 alert lines, 81 alert windows) | window-level P / R / F1 · alert-line recall | 0.438 / 0.086 / 0.144 · 0.217; 6 of 7 anomalies contain alerts; 6 alert windows fell inside the baseline | `run data/sample/BGL_2k.log` + `eval` |
| 7 Dec 17:00 IST | Thunderbird 2k (unseen, 0 alert lines) | false alarms | 3 anomalies, all false by the labels, all flagged "needs human review" (baseline only ~5 min) | `run data/unseen/Thunderbird_2k.log` + `eval` |

| 7 Dec 17:30 IST | BGL 2k, after the strong-FATAL rule + guessed-level rule | window-level P / R / F1 · alert-line recall · time split | 0.674 / 0.790 / 0.727 (before 0.438 / 0.086 / 0.144) · 0.853 (before 0.217) · first half F1 0.817 (before 0.192), second half F1 0.557 (before 0.000); 53 anomalies, 31 contain alerts, many "needs review" (sparse windows) | before: last commit's code on the same file; after: current code; same `eval` |
| 7 Dec 17:30 IST | Thunderbird 2k · OpenStack · 13 unseen logs | false alarms · per-VM scores · anomaly counts | Thunderbird 3 → 1 (a startup-like burst of 97 new message types, needs review) · OpenStack unchanged (0.8 / 1.0 / 0.889; its levels are all real) · unseen total 61 → 35 (OpenSSH 18 → 2, Proxifier 16 → 9, HPC 3 → 1, Mac 10 → 11) | `python -m logpulse check`, `eval` |

| 7 Dec 17:15 IST | Full OpenStack · BGL 2k | Day 2 features | Zoom: OpenStack I-003 refined to its first ERROR line at 16:30:35.360 (150 s windows); BGL 3 incidents zoomed. Accuracy unchanged by the Day 2 additions (OpenStack 0.8 / 1.0 / 0.889; BGL 0.674 / 0.790 / 0.727). Advisor: "Why is CPU high?" → CPU normally 5 %, highest 6.25 %, no anomaly involved it | `python -m logpulse detect data/raw/OpenStack` → `out/FINDINGS.md` (walkthrough section); `python -m logpulse ask "Why is CPU high?"` |
| 7 Dec 19:25 IST | Full OpenStack sent over HTTP (live mode) | lines streamed · analysis · result vs file run | 207,820 lines in 20.8 s (2,000-line batches) · background run at 70,312 lines 17.4 s, final run 12.7 s · identical: 8 anomalies, 3 incidents, P-001 nova-compute High 73.3 | `python -m logpulse serve` + `python scripts/ship_logs.py <3 OpenStack logs> --rate 10000 --batch 2000 --analyze`; `GET /api/status` |

| 7 Dec 23:10 IST | HDFS 100k (104,815 lines, 7,940 blocks, 313 labelled anomalous in the data; loglizer) | block-level P / R / F1 · lead | 0.88 / 0.07 / 0.13 (22 tp, 3 fp, 291 fn) · −10.1 min. 177 of the 313 failing blocks start inside the baseline slice and are never flagged; outside it recall is 22/136. Report PCA baseline F1 0.747: **not met** | `python scripts/get_data.py --hdfs100k`, `python -m logpulse run data/raw/HDFS_100k`, `eval` |
| 7 Dec 23:20 IST | Synthetic scenarios (OpenStack 2k repeated to 6 h, 120 s windows) | S1–S5 | S1 error ramp found 3.3 min (1.6 windows) before the burst · S2 RAM ramp found 36 min (18 windows) before the slowdown · S3 one incident, root cause nova-compute · S4 latency ramp found 4.0 min (2 windows) before the outage · S5 5× INFO burst: silent, classed as a normal spike | `python -m logpulse scenarios` |
| 7 Dec 23:30 IST | Full OpenStack replicated | scale | 10k lines 2.6 s / 267 MB · 100k 6.7 s / 399 MB · 1M 39.3 s / 670 MB peak (target < 180 s, < 2 GB) | `python -m logpulse stress` → `out/STRESS.md` |
| 7 Dec 23:30 IST | Live API on 127.0.0.1 | 8 shippers × 25k lines + 4 readers | 200,000 lines in 19.3 s (10,373 lines/s), 0 lost (spool = received = analysed = 200,003), 0 errors, 3 analyses during ingest, GET p95 113 ms, Advisor p95 194 ms, server peak 616 MB; bad requests rejected (422/400) or sanitised | same |

| 8 Dec 12:10 IST | Full OpenStack | risk score before / after the 7-part weighted score | P-001 nova-compute High 73.3 → **Medium 65.8** (recent anomalies 35 + persistence 2.5 + trend 15 + critical 10 + blast radius 3.3); P-002 Medium 61.7 → 57.1; P-003 Low 23.3 → 24.5 (recurrence 6.8 new). Parts now add up to the score (old parts reached 110, clipped). Weights not tuned to restore High | `python -m logpulse run data/raw/OpenStack`; `predictions.drivers.factors` |
| 8 Dec 12:20 IST | BGL 2k (window labels) | each detector alone vs fused · 95 % bootstrap interval | fused P 0.674 R 0.79 F1 0.727 = D2 alone; D1 F1 0.146, D3 0.099, D4 0.000 · precision 0.58–0.76, recall 0.69–0.88, F1 0.66–0.79 | `run data/sample/BGL_2k.log` + `eval` → `detector_benchmark`, `ci95` |
| 8 Dec 12:40 IST | HDFS 100k · full OpenStack | D5 bigram-surprise experiment (time split) | HDFS second-half F1 0.196 → 0.196, first half 0 → 0.017 (1 tp, 2 fp); OpenStack F1 0.889 → 0.727 (2 new false VMs). **Reverted** | scratchpad script: run + `evaluate.run()` per half, `detectors.d5_bigram` on/off |
| 8 Dec 13:00 IST | Stress suite after the port | verdicts | unchanged: 14 pass · 1 partial (S1 early warning) · 1 fail (HDFS recall) · 3 info. Timings slower under load (dev dashboard + Docker running): 1M lines 90.7 s / 673 MB, Advisor p95 671 ms; a lone full OpenStack run is 12.9 s (was 10.3–12.7 s) | `python -m logpulse stress` → `out/STRESS.md` |

**Honesty notes on these numbers:** the two rules have no fitted parameter and were written from principle, then measured once. BGL 2k is a development sample (we had seen its aggregate scores, not its per-window labels). The guessed-level rule was motivated by Thunderbird's false alarms, so Thunderbird is no longer "unseen" for that rule.

**Remaining weaknesses:** (1) BGL anomaly-level precision is 0.58 (22 of 53 anomalies contain no alert; e.g. FATAL register-dump lines that admins don't label as alerts), and the second half is weaker (F1 0.56) than the first. (2) No real lead time on OpenStack; no precursor templates were found. (3) HDFS 100k (report baseline PCA F1 0.747) not evaluated yet: needs a download. (4) Full BGL (57 MB) would allow a proper time-split validation: needs a download.

---

## 15. Open questions for the mentors
- Where is the dataset and in what format? Is there a hidden or unseen test set?
- Checkpoint times, elimination rules, judging criteria, submission format (repo link, zip, video)?
- Are internet access and external LLM APIs allowed during judging?
