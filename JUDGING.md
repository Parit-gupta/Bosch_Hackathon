# JUDGING.md: every requirement, and the command or page that proves it

Fill the "Status" column only from things that ran (CLAUDE.md §8 rule 14). Statuses: working · partial · mocked · not verified.
Last verified on Madhav's PC, 7 Dec 2026 (native Python 3.11 and Docker), unless a row says otherwise; rows mentioning 8 Dec were re-verified on 8 Dec.

| Requirement (slides) | Proof: command / page | Status |
|---|---|---|
| Ingest & explore logs (formats, services, time range) | `python -m logpulse run data/raw/OpenStack` (207,820 lines, parse rate 100 %) → Overview page | working |
| Parse & structure into a queryable format | `--export parquet` → `artifacts/runs/<id>/events.parquet`; `python -m logpulse explore` → `out/events.parquet`; DuckDB `data/logpulse.duckdb` | working |
| Key events & baseline metrics, trends | Overview + Trends pages (normal-period band, anomaly markers); `out/PROFILE.md` | working |
| Early anomalies with evidence (snippets, metrics, window) | Anomalies page → signals vs baseline, every detector vote, real log lines; `out/FINDINGS.md` | working |
| Summary of findings | `artifacts/findings.json`; Overview page "Findings" | working |
| Log Analysis Agent (Milestone 2) | Agents page / `trace.jsonl` (tool steps: ingest, windows, detectors, fusion, evidence) | working |
| Correlate events across services, timeline | Incidents page (timeline, evidence graph, context, zoom result); scenario S3: root cause nova-compute | working |
| Predict incidents, risk High/Medium/Low | Predictions page (risk breakdown: 7 parts that add up to the score, why, ETA, actions); full OpenStack P-001 nova-compute Medium 65.8 (8 Dec; was High 73.3 under the old clipped score, DECISIONS.md) | working |
| Recommendations with confidence and impact | Predictions page (each action with confidence, impact, recovery time, basis and risk of acting); `python -m logpulse ask "What should I do?"` | working |
| Advisor Agent answers NL questions with evidence | Ask page; `python -m logpulse ask "Why is nova-compute at risk?"`; stress T11: 15/15 exam questions, 3/3 traps | working |
| Multi-agent implementation (3–5 agents) | Agents page: 4 agents + Verifier, zoom handoff loop | working |
| Working prototype (web or Docker) | Hosted: https://logpulse-2yig.onrender.com (opens the UI at /ui). Local: `python -m logpulse serve` → http://127.0.0.1:8000/ui/; `docker compose up --build -d` → UI at the API port /ui, Streamlit dashboard http://localhost:8501 | working |
| Normal spikes vs real anomalies (S5) | Anomalies page "Normal spikes"; `python -m logpulse scenarios` S5 stays silent | working |
| Robustness on unseen logs | `python -m logpulse check` (13/13 unseen, chaos, grounding); `python -m logpulse stress` → `out/STRESS.md` | working |
| Live log input over an API | `python -m logpulse serve` + `scripts/ship_logs.py`; stress LIVE-1: 200,000 lines, 0 lost, 0 errors | working |
| Runtime LLM (Claude) explains, never computes | `LLM_PROVIDER=anthropic`; `python -m logpulse llm`; tests with a stand-in client; stress T7/T12 | partial: built and tested offline, not run against the live API (no credentials on this PC) |
| Accuracy against labels | `python -m logpulse eval`; Validation page (confusion matrix, 95 % bootstrap interval when ≥ 10 failures, each detector alone vs fused, flagged vs labelled per time slice); stress T1 | partial: OpenStack per VM F1 0.889 (dev set), BGL 2k windows F1 0.727; HDFS 100k recall 0.07 (F1 0.13) |
| Stretch: root cause with evidence graph | Incidents page (services → anomalies → log lines, links labelled with why and how strongly they connect; ranked root-cause candidates; what the evidence can't tell us) | working |
| Stretch: time to failure | Predictions page (ETA range, low confidence when R² < 0.5) | working |
| Stretch: natural-language query | Ask page / `ask` CLI / `POST /api/ask` | working |
| Stretch: interactive dashboard with service health & risk | Overview service tiles, Trends, Predictions | working |
| Stretch: LangGraph | `src/logpulse/agents/graph.py`; trace shows `engine=langgraph` | working |
