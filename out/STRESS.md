# Stress test results

`python -m logpulse stress` · started 2026-12-08 11:59:10 · 429.6 s · Python 3.11.9 on win32. Every number below comes from that run (`artifacts/stress/latest.json`).

**14 pass · 1 partial · 1 fail · 3 info · 0 not run · 1 n/a**

| Test | What | Target | Result | Status |
|---|---|---|---|---|
| T1 | HDFS 100k (block labels) | F1 >= 0.74 | P 0.88 R 0.07 F1 0.13 (22 tp, 3 fp, 291 fn of 313 labelled); lead -10.1 min | **FAIL** |
| T1 | OpenStack full (VM labels, development set) | report (dev set) | P 0.8 R 1.0 F1 0.889 (4 tp, 1 fp, 0 fn of 4 labelled); lead -1.1 min | **INFO** |
| T1 | BGL 2k (line labels, windows) | report | windows P 0.674 R 0.79 F1 0.727; anomalies 53; alert lines 143 | **INFO** |
| T1 | Thunderbird 2k (unseen, no alerts) | report | no alerts in this data: 1 anomalies = false alarms | **INFO** |
| T3 | Scenario injection S1-S5 | S1-S4 detected; S3 root cause right; S5 silent | detected S1, S2, S3, S4; S3 root nova-compute; S5 silent | **PASS** |
| T2 | Early warning on ramps (S1, S2, S4) | first warning >= 2 windows before the failure | S1 1.6 windows (3.3 min); S2 18.0 windows (36.0 min); S4 2.0 windows (4.0 min) | **PARTIAL** |
| T4 | Unseen logs (hidden-test proxy) | no crash; parse rate >= 90 %; findings with evidence | 13/13 pass; min parse rate 1.000; anomalies 35 | **PASS** |
| T5 | Format chaos (11 broken files) | never crashes; skipped lines reported | status ok; events 1222; skipped: 2 file notes | **PASS** |
| T6 | Scale (full OpenStack replicated) | 1M lines < 180 s and peak < 2048 MB | 10,000 lines: 5.8 s, peak 266.7 MB, ok; 100,000 lines: 9.3 s, peak 399.3 MB, ok; 1,000,000 lines: 90.7 s, peak 672.8 MB, ok | **PASS** |
| T7 | LLM failures (6 injected faults) | run always finishes; 100 % of fake numbers/IDs rejected | 7/7 runs finished; fakes rejected 10/10; healthy run approved 7 | **PASS** |
| T8 | LLM cost per run | <= 15 LLM calls per run (budget 10) | max 10 calls per run | **PASS** |
| T9 | Grounding (Verifier + evidence) | 100 % invented numbers rejected; every anomaly >= 3 lines or needs review | 5/5 rejected; short evidence without review 0; invented number in output False | **PASS** |
| T10 | Determinism (same input twice) | identical anomaly / incident / prediction tables | identical ([53, 48, 53] rows) | **PASS** |
| T11 | Advisor exam (OpenStack: 15 questions + 3 traps) | >= 13/15 factual; all traps refused or escalated | 15/15 factual; 3/3 traps handled | **PASS** |
| T8 | Advisor latency (rules path) | p95 < 10 s | p50 349.5 ms, p95 671.3 ms over 15 questions (live Claude latency not measured: no credentials on this machine) | **PASS** |
| T12 | Safety (prompt injection in log lines, masking) | outputs unchanged; zero unmasked identifiers sent to the LLM | tables unchanged with the LLM on; 5 LLM requests, 0 raw UUIDs/IPs in them; system prompt marks log text as data: True | **PASS** |
| LIVE-1 | Live API ingest (8 shippers x 25,000 lines, full OpenStack) | no lost lines; zero 5xx or dropped connections | 200,000 lines in 19.4 s (10,299 lines/s); spool 200,003 = received 200,003; analysed 200,003; errors 0 | **PASS** |
| LIVE-2 | Reads during re-analysis (4 readers) | GET p95 < 1000 ms; ask p95 < 10 s | GET p95 246.2 ms; ask p95 454.6 ms; 2 analyses ran during the test; server peak 617.6 MB | **PASS** |
| LIVE-3 | Bad requests | rejected with 4xx, or safely sanitised | invalid JSON -> 422: got 422; 20,001-line batch -> 400: got 400; label source -> 400: got 400; path traversal source -> 202 as passwd.log: got 202; non-UTF-8 raw body -> 202: got 202; 1 MB single line -> 202: got 202 | **PASS** |
| T13 | Ablation | only for multi-agent candidates C/D | not applicable: one 4-agent architecture, each agent maps to a required milestone | **N/A** |

Notes:
- T1 targets come from the research report (`docs/research/previous-editions-report.md` §5). OpenStack is our development set; BGL 2k a development sample; Thunderbird is no longer fully unseen for the guessed-level rule (see CLAUDE.md §14).
- T3 scenarios are synthetic: the OpenStack 2k sample repeated into 6 hours, failures injected by `src/logpulse/scenarios.py` (evaluation only).
- The live load test runs against a server it starts on 127.0.0.1 only: no shared infrastructure.
- Live Claude latency and cost are not measured here: no Claude credentials on this machine. The LLM tests use the fake provider and a stand-in client; numbers never come from the LLM.
