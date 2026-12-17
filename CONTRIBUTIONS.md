# Team Contributions

This document summarizes each team member's primary ownership, supporting contributions, and shared work on the **LogPulse** project.

---

## Madhav — System Architecture, Core Multi-Agent Pipeline & Infrastructure

**Primary ownership:** System Architecture, LangGraph Orchestration, Log Analysis Agent, Core Agent Implementations, API/Live Mode, Deployment, and Evaluation

### Responsibilities and contributions
- Architecture and the LangGraph workflow that connects the four agents (including the zoom handoff).
- **Log Analysis Agent:** raw log ingestion and parsing for 7 formats with a fallback for unknown ones, Drain3 template mining, windows and sessions, feature engineering and telemetry extraction, adaptive baselines, anomaly detectors `D1–D5` and their fusion, the normal-spike check, and evidence generation.
- **Correlation Agent:** incidents, dependency order learned from shared IDs, root-cause candidates, evidence graph, and next steps.
- **Prediction Agent:** risk scoring, trends and time to threshold, precursors, playbook, and the backtested ML forecaster.
- **Advisor Agent & Ask chatbot:** read-only tools and cited answers.
- **Deterministic Verifier and masking:** verifying generated numbers/IDs against computed facts and masking sensitive identifiers.
- **LLM integration:** local Qwen through Ollama, Gemini, and Claude with deterministic rules fallback.
- **FastAPI backend and Live mode:** log ingestion, analysis endpoints, Ask, RCA report, serving the UI, and live micro-batch streaming.
- **Streamlit dashboard** (`app/`).
- **Docker and Render deployment.**
- **Evaluation, testing, failure-scenario injection (`S1–S5`), and stress testing (`T1–T12`).**

---

## Parit — Incident Prediction Agent, PLPE Architecture, Frontend, and API Integration

**Primary ownership:** Incident Prediction Agent + Parallel Log Processing Engine (PLPE) + Frontend and API Integration

### Responsibilities and contributions
- Independently designed and developed the **Parallel Log Processing Engine (PLPE)** architecture from scratch. **The PLPE architecture is Parit's individual contribution.**
- Implemented the PLPE pipeline in the `parit` Git branch.
- Designed PLPE as a parallel ingestion subsystem supporting the Log Analysis Agent, not as a fifth reasoning agent.
- Dataset analysis and adaptive selection between sequential and parallel execution.
- Chunk distribution while preserving log-event boundaries, including multiline stack traces.
- Multiprocessing worker-pool architecture for parallel parsing, field and telemetry extraction, and stateless Drain3 regex masking.
- Worker-specific Parquet intermediate outputs and checkpoint-based processing.
- Deterministic result aggregation, centralized Drain3 template mining, and controlled single-writer DuckDB integration.
- Validation of chunk completeness, schemas, row counts, duplicate source lines, and template consistency.
- Fault-tolerance design, including retries, worker-pool recovery, and checkpoint resume.
- Seven-part risk scoring, failure prediction, risk assessment, trend analysis, and forecasting.
- Playbook actions, predictive analytics, and incident prioritization.
- Prediction explainability, model evaluation, and risk visualization.
- Prediction-related API endpoints, dashboard integration, and frontend integration.
- Also contributed supporting help to the Log Analysis Agent and its integration with the prediction workflow.

### PLPE Architecture — Designed and Developed Solely by Parit

PLPE is a parallel ingestion subsystem designed to improve the processing of large log datasets. It supports the existing LogPulse Log Analysis Agent; it is an execution engine, not an additional reasoning agent.

#### Architecture flow
```text
Raw Log Datasets
      |
      v
Dataset Analyzer
      |
      v
Chunk Distributor
      |
      v
Parallel Worker Pool
      |
      v
Worker-specific Parquet Outputs
      |
      v
Result Aggregator
      |
      v
Centralized Drain3 Template Mining
      |
      v
Validation and Consistency Checks
      |
      v
Unified DuckDB Tables
(events, metrics, templates)
      |
      v
Existing LogPulse Analysis Pipeline
```

#### Main architectural components
1. **Dataset Analyzer (`analyzer.py`)**  
   Inspects dataset characteristics and available system resources, then selects sequential or parallel execution. The small-dataset threshold avoids multiprocessing overhead when parallel execution is not worthwhile.
2. **Chunk Distributor (`distributor.py`)**  
   Divides large inputs into manageable chunks while preserving record boundaries and multiline log events. Chunk and source metadata support deterministic reconstruction.
3. **Parallel Worker Pool (`worker.py`)**  
   Uses separate operating-system processes to perform supported-format parsing, field extraction, telemetry extraction, and stateless Drain3 regex masking. Workers write isolated Parquet outputs rather than writing directly to the shared DuckDB database.
4. **Result Aggregator and Centralized Drain3 (`aggregator.py`)**  
   Reads worker outputs in deterministic file and chunk order. A single centralized Drain3 miner performs stateful template clustering, and the coordinator controls writes to DuckDB.
5. **Validation Layer (`validator.py`)**  
   Checks chunk completion, schema validity, row counts, duplicate source-line records, timestamp validity, template references, and frequency conservation.
6. **Fault tolerance and recovery**  
   Uses bounded in-flight work, retries, worker-pool recovery, and completion checkpoints to support recovery from interrupted or failed chunks.

#### Key architectural decisions 
- Parallelize stateless parsing and masking work, but keep stateful Drain3 clustering centralized and ordered.
- Use Parquet as intermediate worker output to avoid concurrent worker writes to the same DuckDB database.
- Use a controlled single-writer path for final database insertion.
- Preserve the existing four-agent LogPulse architecture while accelerating its ingestion stage.

**Branch location:** The PLPE pipeline is in the `parit` branch.

---

## Aarthi G — Correlation Agent and Advisor Agent

**Primary ownership:** Event Correlation Agent + Advisor Agent

### Responsibilities and contributions
- Event correlation and relationship analysis.
- Root-cause analysis (RCA) and diagnosis rules.
- Service-dependency analysis.
- Identification of prevention measures.
- RCA report generation.
- Ask page and natural-language query functionality.
- Large language model (LLM) integration.
- Incident explanations and remediation recommendations.

---

## Shared Team Responsibilities

- Integration and communication between the four agents.
- LangGraph orchestration and end-to-end workflow integration.
- Cross-agent testing and debugging.
- Documentation and deployment coordination.
