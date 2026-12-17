"""CLI: python -m logpulse <command>. Commands that must keep working on main are listed in CLAUDE.md §6."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def _print_run(res: dict) -> None:
    p = res.get("profile") or {}
    la = (res.get("summaries") or {}).get("log_analysis") or {}
    print(f"run {res['run_id']}  status={res['status']}  engine={res['engine']}  llm_calls={res['llm_calls']}")
    print(f"  files={p.get('n_files')} formats={p.get('formats')}")
    print(f"  lines={p.get('n_lines')} events={p.get('n_events')} parse_rate={p.get('parse_rate')} "
          f"ts_rate={p.get('ts_rate')} templates={p.get('n_templates')}")
    print(f"  time={p.get('time_start')} .. {p.get('time_end')}  services={list((p.get('services') or {}))[:6]}")
    print(f"  anomalies={la.get('n_anomalies')} window_s={la.get('window_s')}")
    for name in ("correlation", "prediction", "advisor"):
        out = (res.get("summaries") or {}).get(name) or {}
        print(f"  {name}: " + json.dumps({k: v for k, v in out.items() if k != "summary"}, default=str)[:200])
    if la.get("summary"):
        print(f"  summary ({la.get('summary_source')}): {la['summary'][:600]}")
    for e in res.get("errors") or []:
        print(f"  ERROR {e}")
    print(f"  trace: {res['trace']}")


def _stage(name: str, db: str | None) -> int:
    """Re-run one agent on the current database (debugging)."""
    from . import store
    from .agents import correlation_agent, prediction_agent, analysis_agent
    from .analysis.findings import _load_profile
    from .context import RunContext
    from .settings import load_settings
    from .trace import Trace, latest_run_id, new_run_id

    fn = {"analyze": analysis_agent.detect, "correlate": correlation_agent.run, "predict": prediction_agent.run}[name]
    run_id = latest_run_id() or new_run_id()
    with store.write_session(db, fresh=False) as con:
        ctx = RunContext(run_id=run_id, con=con, settings=load_settings(), trace=Trace(run_id))
        ctx.profile = _load_profile()
        row = con.execute("SELECT window_s, baseline_start, baseline_end FROM runs "
                          "ORDER BY started_at DESC LIMIT 1").fetchone()
        if row and row[0]:  # correlate/predict need the run's window size and baseline
            ctx.window_info = {"window_s": float(row[0]), "baseline_start": str(row[1]), "baseline_end": str(row[2])}
        out = fn({"run_id": run_id}, ctx)
        ctx.flush_verifier_log()
    print(json.dumps(out, indent=2, default=str)[:2000])
    return 0


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    p = argparse.ArgumentParser(prog="python -m logpulse", description="LogPulse: predictive incident intelligence")
    sub = p.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="run all four agents on a log file or folder")
    r.add_argument("path")
    r.add_argument("--db", help="database path (default data/logpulse.duckdb)")
    r.add_argument("--window", type=float, help="window size in seconds (default: automatic)")
    r.add_argument("--export", choices=["parquet", "csv"], help="also export structured events")
    r.add_argument("--run-id", help="use this run id (the dashboard follows its trace live)")
    r.add_argument("--workers", type=int, help="PLPE worker count override (1=sequential, 2/4/8=parallel, default=auto)")

    i = sub.add_parser("ingest", help="same as run (the whole pipeline); kept for the slide step names")
    i.add_argument("path")
    i.add_argument("--db")
    i.add_argument("--export", choices=["parquet", "csv"])

    x = sub.add_parser("explore", help="Milestone 1: Parquet tables, out/PROFILE.md, charts, early signals")
    x.add_argument("path")
    x.add_argument("--out", default="out", help="output folder (default out/)")
    x.add_argument("--db")
    x.add_argument("--window", type=float, help="window size in seconds (default: from the time span)")

    dt = sub.add_parser("detect", help="Milestone 2: anomalies with evidence -> out/FINDINGS.md, charts, parquet")
    dt.add_argument("path")
    dt.add_argument("--out", default="out", help="output folder (default out/)")
    dt.add_argument("--db")
    dt.add_argument("--window", type=float, help="window size in seconds (default: from the time span)")

    for name, text in (("analyze", "re-run Log Analysis detection on the current database"),
                       ("correlate", "re-run the Correlation Agent on the current database"),
                       ("predict", "re-run the Prediction Agent on the current database")):
        s = sub.add_parser(name, help=text)
        s.add_argument("--db")

    e = sub.add_parser("eval", help="metrics against labels, when labels exist")
    e.add_argument("--labels")

    a = sub.add_parser("ask", help="ask the Advisor a question")
    a.add_argument("question")
    a.add_argument("--db")
    a.add_argument("--json", action="store_true", help="print the full answer as JSON")

    c = sub.add_parser("check", help="robustness checks (unseen logs)")
    c.add_argument("--quick", action="store_true")

    sub.add_parser("llm", help="check the runtime LLM: provider, model, credentials (one tiny call)")

    stp = sub.add_parser("stress", help="stress test T1-T12 + live API load -> out/STRESS.md")
    stp.add_argument("--quick", action="store_true", help="smaller sizes (no 1M-line run), ~2 min")

    sc = sub.add_parser("scenarios", help="inject failure scenarios S1-S5 into normal logs and score detection")

    sv = sub.add_parser("serve", help="live mode: HTTP API that receives logs and re-runs the agents on them")
    sv.add_argument("--host", default="127.0.0.1", help="use 0.0.0.0 inside Docker")
    sv.add_argument("--port", type=int, default=8000)
    sv.add_argument("--interval", type=float, help="seconds between analyses (default config live.interval_s)")
    sv.add_argument("--fresh", action="store_true", help="forget logs received before (start a new stream)")
    sv.add_argument("--db")

    args = p.parse_args(argv)

    if args.cmd == "stress":
        from . import stress

        res = stress.run(quick=args.quick)
        for r in res["tests"]:
            print(f"{r['status']:8s} {r['test']:7s} {r['name']}: {r['result']}")
        print(f"report: {res['report']}  ({res['seconds']} s)")
        return 0 if not any(r["status"] == "FAIL" for r in res["tests"]) else 1

    if args.cmd == "scenarios":
        from . import scenarios

        res = scenarios.run()
        for name, s in res["scenarios"].items():
            print(f"{'PASS' if s.get('passed') else 'FAIL'} {name}: status={s.get('status')} detected={s.get('detected')} "
                  f"lead={s.get('lead_minutes')} min ({s.get('lead_windows')} windows) root={s.get('root_cause')} "
                  f"in-window anomalies={s.get('anomalies_in_window')} normal spikes={s.get('normal_spikes_in_window')}")
        print(json.dumps(res["summary"]))
        return 0 if all(s.get("passed") for s in res["scenarios"].values()) else 1

    if args.cmd == "llm":
        from . import llm

        res = llm.selftest()
        print(json.dumps(res, indent=2, default=str))
        return 0 if res.get("ok", res["provider"] != "anthropic") else 1

    if args.cmd == "serve":
        import uvicorn

        from .api import create_app

        app = create_app(db=args.db, interval_s=args.interval, fresh=args.fresh)
        print(f"LogPulse UI  on http://{args.host}:{args.port}/ui/")
        print(f"LogPulse API on http://{args.host}:{args.port}  (docs: /docs; send logs to POST /api/logs)")
        uvicorn.run(app, host=args.host, port=args.port, log_level="warning")
        return 0

    if args.cmd in ("run", "ingest"):
        from .agents.graph import run_pipeline

        if not Path(args.path).exists():
            print(f"not found: {args.path}", file=sys.stderr)
            return 2
        res = run_pipeline(args.path, db=args.db, window_s=getattr(args, "window", None), export=args.export,
                           run_id=getattr(args, "run_id", None), workers=getattr(args, "workers", None))
        _print_run(res)
        return 0 if res["status"] in ("ok", "partial") else 1

    if args.cmd == "explore":
        from . import explore

        if not Path(args.path).exists():
            print(f"not found: {args.path}", file=sys.stderr)
            return 2
        res = explore.run(args.path, out_dir=args.out, db=args.db, window_s=args.window)
        _print_run(res["run"])
        print(f"  profile: {res['profile_md']}")
        print(f"  parquet: {', '.join(res['parquet'])}")
        print(f"  charts:  {', '.join(res['charts'])}")
        return 0

    if args.cmd == "detect":
        from . import detect

        if not Path(args.path).exists():
            print(f"not found: {args.path}", file=sys.stderr)
            return 2
        res = detect.run(args.path, out_dir=args.out, db=args.db, window_s=args.window)
        _print_run(res["run"])
        print(f"  findings: {res['findings_md']}")
        print(f"  parquet:  {res['parquet']}")
        print(f"  charts:   {', '.join(res['charts'])}")
        return 0

    if args.cmd in ("analyze", "correlate", "predict"):
        return _stage(args.cmd, args.db)

    if args.cmd == "eval":
        from . import evaluate

        print(json.dumps(evaluate.run(args.labels), indent=2, default=str))
        return 0

    if args.cmd == "ask":
        from .agents.advisor_agent import answer

        res = answer(args.question, db=args.db)
        if args.json:
            print(json.dumps(res, indent=2, default=str))
        else:
            print(res["answer"])
            if res["citations"]:
                print("cites: " + ", ".join(map(str, res["citations"])))
            print(f"[{res['intent']}, source={res['source']}, needs_review={res['needs_review']}]")
        return 0

    if args.cmd == "check":
        from . import checks

        res = checks.run(quick=args.quick)
        for row in res["unseen"]:
            mark = "PASS" if (row["status"] == "ok" and row["parse_rate"] >= 0.9) else "FAIL"
            print(f"{mark} {row['input']:24s} status={row['status']:8s} parse={row['parse_rate']:.3f} "
                  f"ts={row.get('ts_rate', 0):.3f} events={row.get('events')} anomalies={row.get('anomalies')} "
                  f"{row['seconds']}s {'; '.join(row.get('errors') or [])[:200]}")
        ch, gr = res["chaos"], res["grounding"]
        print(f"{'PASS' if ch['ok'] else 'FAIL'} chaos: {ch['input']} status={ch['status']} events={ch.get('events')} "
              f"skipped={ch.get('skipped')} {'; '.join(ch.get('errors') or [])[:200]}")
        print(f"{'PASS' if gr['ok'] else 'FAIL'} grounding: {gr['input']}: {gr.get('fake_rejected')}/"
              f"{gr.get('llm_attempts')} invented numbers rejected, anomalies with < 3 evidence lines and no review "
              f"flag: {gr.get('short_evidence_without_review')}, invented number in output: "
              f"{gr.get('fake_number_in_output')}")
        print(json.dumps(res["summary"]))
        s = res["summary"]
        ok = s["crashes"] == 0 and s["partial_runs"] == 0 and s["unseen_passed"] == s["unseen_total"]
        return 0 if ok and s["chaos_ok"] and s["grounding_ok"] else 1
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
