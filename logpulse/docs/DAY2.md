# LogPulse Day 2 — Agent Architecture & File Contracts

Day 2 consumes Day 1 precomputed artifacts strictly **read-only** (`data/processed/<dataset>/`) and writes any persisted Day 2 outputs strictly under `data/processed/day2/`.

## 1. Configurations (`configs/`)

| Config File | Purpose | Key Rules |
| :--- | :--- | :--- |
| `configs/dependencies.yaml` | Domain architecture dependency edges (`hdfs`, `openstack`, `apache`, `linux`) | Every entry carries `source` and `assumed: true` — explicitly labelled domain knowledge, not derived from logs. |
| `configs/risk.yaml` | 0–100 risk score weights (`anomaly_score=35`, `persistence=15`, `trend=10`, `recurrence=10`, `critical_rule=15`, `blast_radius=15`), RCA `+-N` min windows, EWMA forecast config | Weights sum to `100.0`, never tuned on test. Forecasts carry `"indicative, not validated"`. |
| `configs/playbooks.yaml` | Remediation actions mapped to `anomaly_category` & message patterns | Every action carries `basis`, `verified: true|false`, and `risk_of_action`. |

## 2. Importable Agent Modules (`src/logpulse/agents/`)

| Module | Primary Entry Points | Contract |
| :--- | :--- | :--- |
| `rca.py` | `investigate_anomaly(anomaly_id, dataset_name=None, window_minutes=None, save_output=False)` | Single-dataset correlation only (shared `entity_id`, `service_or_component`, `+-N` min window). Exports NetworkX `evidence_graph` (JSON nodes/edges), `timeline`, `earliest_deviating_events`, `ranked_contributing_events` (with `evidence_ids` & `confidence`), `dependency_context`, and `what_we_cannot_conclude`. |
| `risk.py` | `compute_entity_risk_scores(dataset_name, ...)`, `forecast_metric_threshold(dataset_name, ...)`, `evaluate_hdfs_risk_and_earliness()` | Returns 0–100 `risk_score_0_100` with exact additive `breakdown` summing to total, indicative EWMA/Holt forecast with 95% error band, and HDFS-only Precision@K + block earliness evaluation. |
| `recommend.py` | `recommend_actions(anomaly_id, dataset_name=None, save_output=False)` | Separates `verified_actions` (`verified=true`) from `general_suggestions` (`verified=false`) and cites `evidence_ids`. |
| `advisor.py` | `IncidentAdvisorAgent().answer_question(question, dataset=None, anomaly_id=None)` | Tool-calling LLM (`LOGPULSE_LLM_PROVIDER`, `LOGPULSE_LLM_MODEL`, API key via env vars) with deterministic offline fallback. Refuses unsupported/cross-dataset queries and cites `evidence_ids`. |

## 3. Day 2 Persisted Outputs (`data/processed/day2/`)

When `save_output=True` is passed, agents write:
- `data/processed/day2/rca_<sanitized_anomaly_id>.json`
- `data/processed/day2/risk_<dataset>.json`
- `data/processed/day2/recommend_<sanitized_anomaly_id>.json`

Day 1 tables (`anomaly_results.parquet`, `evidence_records.parquet`, `detector_scores.parquet`, `evaluation_report.json`, `inference_bundle.joblib`) are never modified by Day 2 agents.
