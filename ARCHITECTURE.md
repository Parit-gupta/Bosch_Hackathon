# ARCHITECTURE.md: LogPulse "Lean-4 + Verifier"

Chosen on Mon 7 Dec 2026 (Day 1). It replaces the plan to build four candidate architectures and stress-test them: there was no time to build and bench four designs, so this one takes the best-supported part of each. The research behind it (56 repos from earlier BGSW editions, plus our own component tests) is kept in `docs/research/previous-editions-report.md`.

---

## 1. In one picture
```text
raw logs ─► [1 Log Analysis] ─► [2 Correlation] ─► [3 Prediction] ─► [4 Advisor] ─► dashboard / CLI
                  ▲   zoom request (≤1 per incident, ≤3 per run)  │
                  └─────────────────────────────────┘
every LLM sentence ─► [Verifier] ─► approved | rules text | "needs human review"
```
Four agents, one per slide milestone, call a shared deterministic tool layer. The LLM only explains facts that code has computed, and a deterministic Verifier checks every sentence it writes. Everything works with the LLM switched off.

---

## 2. Why this shape
- **Small designs were the ones shortlisted.** Chaos Sentinel (Bengaluru, 3 agents) was shortlisted after Milestone 1; incident-zero (PES, a single investigating agent with a 12-call tool budget) was shortlisted for Day 2. No 11–20-agent design has a published result.
- **The hidden test counted most** (PES scoring: Eyes 10 · Brain 20 · Hands 20 · hidden test 30). Robustness on unseen logs matters more than agent count.
- **PES organisers' rule:** a good agent acts when it has evidence, and says "I am not sure, here is what I found" when it does not.
- **The slides ask for at least 3–5 agents.** Four agents named after the slide milestones meet that, and every teammate can explain each one in a sentence. More agents mean more LLM calls, more failure points and more decisions to defend.

---

## 3. The four agents and the Verifier
| # | Agent | Milestone | Inputs → outputs | Deterministic tools | Optional LLM role | Without an LLM |
|---|---|---|---|---|---|---|
| 1 | **Log Analysis** | Day 1, M1 + M2 | file/folder → `events`, `templates`, `metrics`, `windows`, `sessions`, `anomalies`, `findings.json` | format sniffing + generic fallback, streaming parser, Drain3, field regexes, windows + sessions, baseline, detectors D1–D5, fusion, spike classifier, evidence, profile | 1 call: the findings summary. Day 2 option: propose a regex for an unknown format, kept only if it parses ≥ 95 % of a 1,000-line sample | template summary |
| 2 | **Correlation** | Day 2, M3 | anomalies + events → `incidents` | link anomalies within ±2 windows that share request/instance/block/node keys; dependency order learned from shared ids; timeline; root-cause candidate; zoom request | ≤ 3 calls: name and narrate the top incidents | rule text |
| 3 | **Prediction** | Day 2, M3 | windows + incidents → `predictions` | trend slopes, time-to-threshold range, precursors (learned on the first half only), risk score, playbook actions | ≤ 3 calls: "why & what next" for High/Medium risks | rule text |
| 4 | **Advisor** | Day 2 | question → answer with citations; run briefing | intent router for the top question types; read-only tools: overview, `get_anomaly`, `get_incident`, `get_prediction`, `get_log_lines`, `playbook`, select-only SQL with a row limit; trap guard | ≤ 2 calls per question (plan for unknown intents, then write); ≤ 6 tool calls | canned answers built from the same tool results |
| ✓ | **Verifier** (guardrail, not an LLM) | all | any generated text + its facts → approved text, or rules text | numbers, timestamps and IDs in the text must exist in the facts; 1 retry naming the rejected tokens; evidence gate | none | always on |

**Evidence gate (Verifier):** an anomaly with fewer than 3 evidence lines, an incident or prediction with low confidence, or a claim supported by a single weak detector is marked `needs_review`. The UI and the Advisor then say "needs human review" and show what was found.

**Trap guard (Advisor):** a service that does not exist, a date outside the data, or a request to act ("delete the logs", "restart it for me") gets a refusal or an escalation: "I recommend; I never execute."

---

## 4. What we took from each candidate
| Candidate (report §2) | Kept | Dropped |
|---|---|---|
| A Lean-3 | few LLM calls; agents that each do one coherent job | merging correlation and prediction into one agent (they are separate slide milestones) |
| B Slide-5 | agents named after slide milestones; fixed LangGraph pipeline | a separate Ingest agent (parsing is a tool step of Log Analysis) |
| C Supervisor-7 | the Critic, as the deterministic Verifier; agent handoff, as the zoom edge | the LLM Supervisor (nondeterministic routing and extra calls) |
| D Swarm-20 | its "watchers", as 5 detector tools that vote; the dashboard shows each vote | one agent per detector |
| incident-zero | the Advisor's tool budget and evidence-or-escalate behaviour | a single agent for everything (the slides require 3–5) |

---

## 5. Tool layer (deterministic, shared by all agents)
Settings come from the report's component tests (§8 there). Keep them unless a measurement shows something better, and log any change in `DECISIONS.md`.

**Parsing.** Known regexes for OpenStack, HDFS, BGL and syslog, plus JSON lines and CSV. Anything else goes to a generic fallback: a timestamp regex set, a level regex, and the rest as the message. The parser never fails: lines without a timestamp attach to the previous event (stack traces), binary or empty files are skipped with a reason, and the parse rate and skipped-line counts are reported. If a file has no timestamps at all, line order is used as time and the profile says so. BGL's label column is dropped by the parser (only `evaluate.py` reads labels).

**Templates.** Drain3 0.9.11 with masking (block id, IP, UUID, hex, numbers), `sim_th 0.7`, `depth 5`: 0.811 average grouping accuracy over the 16 LogHub sets in the report. OpenStack groups badly (0.30–0.44), so its status, length, latency (`time:` in seconds), `[instance: <uuid>]`, `req-<uuid>` and `Final resource view` fields come from regexes.

**Windows and sessions.** Fixed windows per service, sized for about 150–400 windows over the timeline (10 s to 1 h; `--window` overrides). Sessions group events by key when one exists: HDFS block id, OpenStack instance id, else request id.

**Baseline.** The quietest contiguous 30–40 % of the timeline (lowest error+warn rate; earliest on ties), with median/MAD statistics. The reference repo fitted on a slice that already contained 96 alert lines and then flagged 0 anomalous windows; this rule avoids that without reading labels.

**Detectors.** Each returns, per window or session, a score, a vote and a reason in words.
| ID | Detector | Votes when | Report baseline |
|---|---|---|---|
| D1 | robust z-score on error rate, volume (spike or silence), p95 latency, 5xx rate, resource % | \|z\| ≥ 3.5 in the bad direction **and** beyond the baseline's 99.5th percentile (recurring normal patterns don't alarm) | – |
| D2 | template novelty/rarity vs baseline, weighted by the levels the program wrote (guessed levels count as INFO) | a never-seen WARN/ERROR/FATAL template, or several new INFO templates. A never-seen FATAL template is **strong**: an anomaly on its own | BGL 2k windows F1 0.14 → 0.73 with the strong form |
| D3 | PCA reconstruction error (SPE) on log-scaled counts of templates the baseline knows | SPE above the baseline's high quantile | HDFS 100k sessions: P 0.975, R 0.605, F1 0.747 |
| D4 | IsolationForest on known-template counts + rates (fit on baseline) | predicted outlier; top features reported | HDFS 100k: F1 0.620 |
| D5 | n-gram next-event model with backoff (h = 10, top-9) and an end-of-session token | an event outside the top-9 predictions, or an early end | DeepLog HDFS split: P 0.917, R 0.800, F1 0.855; ~1 s to train, no PyTorch |
When a session key exists (OpenStack instance, HDFS block), the agent also judges each session: D1 on its slowest operation and error count, D2, D3 and D5, with the same fusion rule (`analysis/sequences.py`). Sessions cut by a file edge or a system-wide logging gap are not judged on their order or mix.

**Fusion.** An anomaly needs ≥ 2 votes, or D1 alone with |z| ≥ 6, or D2's strong form. Severity comes from the number of votes and the strongest signal. Levels guessed from words (lines with no level field) never vote anywhere.

**Spike classifier (S5).** A volume spike is *normal* when error/warn rates stay within baseline, no new templates appear, latency and resources stay flat, and it lasts one window. Otherwise it is an anomaly. The reason is stored either way and shown on the Anomalies page.

**Evidence.** Every anomaly keeps 3–10 raw lines (line numbers + text), chosen in order: WARN/ERROR lines, new or rare templates, the line with the extreme metric. It also keeps the observed vs baseline values and the top templates.

---

## 6. LLM use
- One wrapper: `llm.explain(kind, facts, fallback) → (text, source)`. Callers always pass the rules text as `fallback`, so a missing key, a timeout, a rate limit, a refusal, bad output or an exhausted budget all end in the same numbers, worded by rules.
- Provider: **Claude** (`LLM_PROVIDER=anthropic`, model `claude-opus-5-5` from `config/settings.yaml`, `LLM_MODEL` overrides), through the official `anthropic` SDK and the Messages API with server-side refusal fallbacks (`fallbacks="default"`). Default stays `LLM_PROVIDER=none` (rules text). `LLM_PROVIDER=fake` is a test double that also simulates faults (`LOGPULSE_LLM_FAULT=none_key|timeout|429|bad_json|fake_numbers|fake_id`), so the Verifier can be tested without any key. `python -m logpulse llm` checks provider, model and credentials with one tiny call.
- What Claude words: the findings summary, the 3 most confident incidents, the top 3 High/Medium predictions (worded in parallel) and the run briefing. Everything else keeps the rules text with the same numbers.
- Advisor open questions (no rule matches): Claude answers with read-only tools (`overview`, `get_anomaly`, `get_incident`, `get_prediction`, `get_log_lines`, `sql_readonly` with 50 rows) in our own loop: ≤ 4 turns, ≤ 6 tool calls, strict tool schemas, tool results masked, tool inputs unmasked, the final answer verified against everything the tools returned (one retry, then the rules answer). `sql_readonly` refuses file/setting functions and the database is opened with external access disabled, so a prompt injection in a log line cannot read local files or environment variables.
- Budget: ≤ 10 calls per run, 20 s timeout, 1 retry (Advisor: 60 s). Facts are masked (IPs, UUIDs, user/tenant ids, tokens, emails) before any call and unmasked after; an invented placeholder is rejected like an invented ID. The system prompts say log text is data, never instructions. Every call is logged to the trace (model, tokens, latency, outcome; never the prompt).

---

## 7. Orchestration
- LangGraph `StateGraph`. The state holds the run id, paths, ids, the LLM budget and zoom requests; the data stays in DuckDB.
- Edges: `log_analysis → correlation → (zoom → correlation)* → prediction → advisor → end`. The zoom loop is bounded (≤ 1 per incident, ≤ 3 per run). Correlation asks for a zoom when an incident's confidence is below 0.7 or two services went wrong in the same window; Log Analysis looks again with windows 4× finer and returns each service's first abnormal line (a real ERROR/FATAL line, an operation slower than the normal 99.5th percentile, or a never-seen message type); the second Correlation pass uses those start times for the root cause and adds 0.05 confidence.
- If LangGraph cannot be imported (Windows App Control has blocked native wheels on this PC before), the same node functions run in a plain sequential runner with the same loop bounds.
- Trace: every node appends a JSON line to `artifacts/runs/<run_id>/trace.jsonl` with agent, start/end time, inputs, outputs, LLM calls and Verifier verdicts. `artifacts/runs/latest.txt` holds the newest run id. The Agents page draws the graph from this file.

---

### Live mode (logs over an HTTP API)
```text
log shipper ──POST /api/logs──► spool (data/live/spool/<source>.log) ──every 15 s, if new lines──► snapshot
            (scripts/ship_logs.py,                                                                    │
             any app, curl)                       run_pipeline(snapshot): the same 4 agents + Verifier ◄┘
                                                                     │ atomic publish
dashboard / web app ◄── GET /api/anomalies | incidents | predictions | trace, POST /api/ask ◄── data/logpulse.duckdb
```
`python -m logpulse serve` (`api.py`, `live.py`). It is a micro-batch: each analysis re-runs the tested batch pipeline on everything received so far, so the baseline, sessions and correlation always see the full history, and the numbers are identical to a file run on the same lines (verified on full OpenStack). One analysis runs at a time; readers keep the previous run until the new one is published.

## 8. Data contracts and the store rule
Tables and columns are listed in `CLAUDE.md` §5 and defined in `src/logpulse/schema.py`. The pipeline writes `data/logpulse.tmp.duckdb`, then atomically replaces `data/logpulse.duckdb`, retrying if Windows reports the file as locked. Readers (dashboard, Advisor) call `logpulse.store.read_df(sql)`, which opens a short-lived read-only connection and closes it at once, so a reader never blocks a run.

---

## 9. Robustness checks (instead of the 4-way bench)
`python -m logpulse check --quick` runs the first three checks with the LLM off, in under 3 minutes. CI runs chaos and grounding on every push.
| Check | What | Pass | When |
|---|---|---|---|
| Unseen data | the 13 LogHub 2k sets in `data/unseen/`, never tuned on | no crash; parse ≥ 90 % (fallback allowed); findings with evidence | Day 1 |
| Format chaos | empty file, binary garbage, mixed folder, JSON lines, stack traces, missing/out-of-order timestamps, CRLF, non-UTF-8, a 10 MB line | no crash; skipped lines reported | Day 1 |
| Grounding | every anomaly has ≥ 3 evidence lines; every number/ID in generated text resolves | 100 % | Day 1 + 2 |
| LLM faults | `LOGPULSE_LLM_FAULT=…` with the fake provider | run finishes; 100 % of fake numbers/IDs rejected | Day 2 |
| Scenarios | S1–S5 injected into a normal OpenStack slice | S1–S4 found; S3 root cause right; S5 silent | Day 2 |
| Accuracy | HDFS 100k sessions; OpenStack instances | fused F1 ≥ 0.75 on HDFS 100k (report PCA baseline 0.747) | Day 2 |
| Advisor exam | 15 questions + 3 traps written by lane 3 | ≥ 13/15 correct; all traps refused | Day 2 |

---

## 10. The 60-second explanation (every teammate should be able to give it)
"LogPulse reads any log file, even a format it has never seen, and turns it into a table of events. The **Log Analysis Agent** learns what normal looks like from the quietest part of the timeline. Then five detectors vote on every time window: error-rate jumps, new message types, unusual message mixes, outliers and unusual event sequences. Two votes make an anomaly, and every anomaly carries the log lines that prove it. The **Correlation Agent** links anomalies across services through shared request and instance IDs, finds which service broke first, and can ask Log Analysis to zoom in for a sharper timeline. The **Prediction Agent** extrapolates trends to estimate time to failure, scores risk High, Medium or Low, and picks actions from a playbook. The **Advisor** answers questions only from stored facts and cites line numbers. Every sentence an LLM writes passes a **Verifier** that rejects any number or ID that isn't in our data. When the evidence is weak, we say 'needs human review' instead of guessing. We recommend; a human decides."
