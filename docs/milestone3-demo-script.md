# Milestone 3 demo script (Predict & Recommend) + how the Anomaly agent works

Checkpoint question: **"Show the end-to-end working solution that correlates, predicts and recommends with clear evidence."**
One story, one incident: **I-002**, slow VM builds in nova-compute on 14 May 2017 (full OpenStack, 207,820 lines).
Every number here comes from that run (`python -m logpulse run data/raw/OpenStack`). LLM is off: explanations are
rules text with the same numbers. Say so if asked.

## Before you start
- UI: **http://localhost:8001/ui/** (Docker on this laptop; from another device on the same Wi-Fi: http://192.168.1.7:8001/ui/).
  Backup: **https://logpulse-2yig.onrender.com** (open 1 minute early, free tier wakes slowly). Last resort: Streamlit http://localhost:8501.
- Top bar: dataset **OpenStack full**, range **All**, all services. Projector toggle on in a big room.
- VS Code open on `Log-pulse/` with the files in the code tour (section C) in tabs.
- Ask page: use the three questions below. Avoid "give me a summary" for now (correct facts, poor wording).

---

## A. Live demo, about 5 minutes (the 5 boxes on the Day 2 slide)

| Time | Click | Say | Point at |
|---|---|---|---|
| 0:00 | **Overview** | "Raw logs go in; four agents turn them into incidents, a risk score and actions, each with the log lines as proof. Full OpenStack: 207,820 lines, 3 services, 100 % parsed, 8 anomalies, 3 incidents." | KPI tiles; Service health: nova-compute is the one in trouble |
| 0:20 | **Anomalies** | "This is the Log Analysis (anomaly) agent's output, Milestone 2, the input to everything today." Use **section B** here if sir asks how it works (1 minute). | Swim lanes, normal band, the table |
| 0:50 | **Incidents → I-002** | **(1) Correlate & enrich.** "The Correlation agent linked 4 anomalies into one incident. It learned nova-api calls nova-compute from 4,129 shared request ids, no service names hard-coded. Root cause nova-compute, confidence 0.90. First signal A-0004: p95 latency 31.7 s vs a normal 21.1 s. Worst point A-0005: a VM build took 51.6 s vs 20.5 s." | Root cause → Critical failure → Impact strip, evidence graph, timeline, context |
| 1:40 | **Evidence** on the root cause | "Every claim opens its proof: which detectors voted, the value against the normal period, and the real log lines with line numbers." | Signals tab, Log lines tab |
| 2:00 | **Predictions → P-001** | **(2) Predict & prioritise.** "Risk 0–100 maps to High / Medium / Low. Right after the first incident nova-compute is **Medium, 66**: recent anomalies 35 + rising trend 15 + a critical anomaly 10 + blast radius 3 + persistence 3. Patterns: increasing latency, resource saturation. The trend reaches the alarm level in 94–240 minutes." | Risk card, forecast with band and threshold, Why factors |
| 2:50 | **What next** (same page) | **(3) Recommend.** "Playbook actions keyed by the pattern: scale out nova-compute and check its slowest dependency, confidence 0.5, recovers in 5–15 min, with why and the risk of acting. A human approves; Approve only records the decision, nothing runs." | Action cards, Approve / Dismiss |
| 3:30 | **Ask LogPulse** | **(4) Advisor.** Type *Why is nova-compute at risk?* → *What should I do?* → *Why is CPU high?* "Answers come from the agents' results and cite IDs and log lines. CPU was normally 5 % and peaked at 6.25 %, so it says CPU is not the cause instead of inventing one." | Citations, source badge |
| 4:20 | **Agents** | **(5) End-to-end.** "One LangGraph workflow: Ingest → Log Analysis → Correlation (which can ask Log Analysis to zoom into finer windows) → Prediction → Advisor. Code computes every number; when the LLM is on it only words them, and a Verifier rejects any number or ID that is not in the facts." | 5-stage pipeline, zoom handoff, Verifier verdicts |
| 4:50 | **Validation** (if asked) | "4 of 4 failing VMs caught, 1 false alarm (F1 0.89). BGL F1 0.73. HDFS recall is weak (0.07), and we say so." | Confusion matrix, S1–S5 |

Close: *"Correlate, predict, recommend, each with the log lines that prove it, and a human in charge of every action."*

---

## B. How the Anomaly (Log Analysis) agent works, 1 minute

Say it as 6 steps. Each step is a traced tool call (you can show them on the **Agents** page → Agent steps).

1. **Read any log** (`ingest`). We guess the format from the first 200 lines with regexes (OpenStack, HDFS, BGL, syslog,
   JSON, CSV), and anything unknown falls back to "timestamp + level + message", so a new format never crashes.
   Lines without a timestamp attach to the line before (stack traces).
2. **Group messages into types** (Drain3 templates). "Took 51.6 seconds to build instance" and "Took 20.5 seconds…"
   become one type with the numbers masked. Fields like latency, request id, VM id and RAM/disk/CPU come from regexes.
3. **Cut time into windows and sessions.** The window size adapts to the data (about 150–400 windows; here 10 minutes).
   Per service and window we count lines, error rate, latency p95, resource %, and how often each message type appears.
   A **session** is everything that shares a key: one VM (OpenStack) or one block (HDFS).
4. **Learn "normal" without labels.** The baseline is the quietest 30–40 % stretch of the timeline (fewest errors and
   warnings). We use median and MAD (robust), not mean and standard deviation.
5. **Five detectors vote**, each with a score and a reason:
   - **D1 z-score:** a metric far from normal (|z| ≥ 3.5) *and* beyond the normal period's 99.5th percentile.
   - **D2 new message:** a message type never seen in the normal period; a never-seen FATAL is strong evidence alone.
   - **D3 PCA:** the mix of message types doesn't fit the normal pattern (reconstruction error).
   - **D4 IsolationForest:** the window is an outlier across all counts and rates; reports the top features.
   - **D5 sequence (sessions):** an n-gram model of event order; flags an event or an ending it did not expect.
6. **Fuse and prove.** An anomaly needs **2 or more detectors to agree**, or one very strong signal (|z| ≥ 6, or a
   never-seen FATAL). A **spike check (S5)** keeps normal busy periods quiet: volume up but errors, message types and
   latency normal, one window only → "normal spike", with the reason shown. Every anomaly stores 3–10 real log lines;
   fewer than 3 → "needs human review".

Example to point at: **A-0005**, session (one VM): D1 fired on its slowest operation, 51.6 s vs 20.5 s normal, z 30.2.

---

## C. Code tour: which file does what (open these in VS Code)

All code is in `src/logpulse/`. Run everything with `python -m logpulse <command>`.

| Show | File | Look at |
|---|---|---|
| The 4 agents wired together | `agents/graph.py` | `_build_langgraph` (line 80): nodes and the zoom loop; `run_pipeline` (line 125) |
| **Anomaly agent** steps | `agents/analysis_agent.py` | `detect` (line 39): windows → D1–D4 → sessions → fusion → findings, each wrapped in `_step` for the trace |
| Read + parse any format | `ingest/reader.py`, `ingest/formats.py` | `sniff` (reader.py:70), `ingest` (reader.py:98); format regexes in formats.py |
| Message types | `ingest/drain.py` | Drain3 setup and masking |
| Windows, sessions, baseline | `analysis/features.py` | `build` (line 58), `_quietest_slice` (line 38) |
| D1–D4 | `analysis/detectors.py` | `_d1` (27), `_d2` (88), `_d3` (130), `_d4` (167), `run_all` (212) |
| D5 + session detectors | `analysis/sequences.py` | `NGramModel` (27), `detect` (110) |
| Voting, spike check, anomalies | `analysis/fusion.py` | `fuse_and_store` (114); the "≥ 2 votes or very strong signal" rule is a few lines in |
| Evidence lines | `analysis/evidence.py` | `collect` (11) |
| **Correlation agent** | `correlate.py` | `dependencies` (31, learned from shared request ids), `candidates` (103), `evidence_graph` (138), `run` (167) |
| **Prediction agent** | `predict.py` | `_trend` (57, slope + R²), `precursors` (74), `_predict_one` (105, the 7 risk parts) |
| Risk weights + reasons | `config/settings.yaml` (repo root) | `risk.weights` |
| Actions | `recommend.py` + `config/playbook.yaml` | `actions_for` (35); playbook has confidence, impact, recovery, basis, risk of acting |
| **Advisor agent** | `agents/advisor_agent.py` | `answer` (496), `answer_with` (455): routes the question, cites IDs |
| LLM + guardrail | `llm.py`, `verifier.py`, `masking.py` | `explain_many` (llm.py:220); `verifier.check` (78) rejects unknown numbers/IDs; `Masker` hides IPs/UUIDs |
| Labels (evaluation only) | `evaluate.py` | the only file that reads labels |
| Web UI | `frontend/` (repo root) + `api.py` | pages in `frontend/pages/`, logic in `frontend/js/pages/`; served at `/ui` |

Commands worth showing live (each takes seconds on the 2k sample):
```powershell
python -m logpulse run data/sample/OpenStack_2k.log
python -m logpulse ask "Why is nova-compute at risk?"
python -m logpulse eval
```

---

## D. Likely questions
- **Where is the ML?** D3 PCA, D4 IsolationForest, D5 n-gram sequence model, robust statistics in D1, a linear trend with
  R² for forecasting. The LLM only words results and is checked by the Verifier.
- **No labels, so how is it trained?** It learns normal from the quietest part of the same logs. Labels are read only by
  `evaluate.py` to score us afterwards.
- **Why Medium, not High?** Fixed weights with written reasons in `config/settings.yaml`; we did not tune them to get High.
- **How is the dependency learned?** Requests seen first in nova-api and later in nova-compute share ids: 4,129 of them.
- **What if the LLM is down?** Rules text, same numbers. The demo runs that way now.
- **Weak evidence?** "Needs human review" instead of a guess (I-003, confidence 0.55).
- **Early warning?** Injected tests: errors 3.3 min early (S1), RAM 36 min early (S2), latency 4 min early (S4), normal
  spikes silent (S5). On real OpenStack we detect rather than predict: first signal 1.1 min after the first failing VM.
- **Scale?** 1M lines in under 3 minutes, under 700 MB; live API took 200,000 lines with none lost.

## If something breaks
- UI blank → Streamlit http://localhost:8501 (same pages). No browser → the three commands above and `out/FINDINGS.md`.
