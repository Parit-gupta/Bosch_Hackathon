"""CLI tool to score new raw log lines against LogPulse's frozen Day 1 models (read-only).

Default mode is --dataset auto (deterministic, read-only routing to the matching domain model).
Manual overrides (--dataset hdfs|openstack|apache|linux) remain supported.

Usage:
  python score_input.py --file samples\\hdfs_demo.log
  python score_input.py --dataset auto --text "Jan 24 10:12:01 combo rpc.statd[1234]: gethostbyname error for ^X%8x%hn"
  python score_input.py --dataset hdfs --file samples\\hdfs_demo.log
  Get-Content samples\\hdfs_demo.log | python score_input.py
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import textwrap
from pathlib import Path
from typing import Any

SRC_DIR = Path(__file__).resolve().parent / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from logpulse.inference.auto import (
    CATEGORY_LABELS,
    deduplicated_fired_signals,
    is_low_reliability_unit,
    lines_for_unit,
    score_auto,
    select_evidence_lines,
)
from logpulse.inference.bundle import score_raw_lines


class _Ansi:
    def __init__(self, enabled: bool) -> None:
        self.on = enabled

    def _c(self, code: str, text: str) -> str:
        return f"\033[{code}m{text}\033[0m" if self.on else text

    def bold(self, s: str) -> str:
        return self._c("1", s)

    def dim(self, s: str) -> str:
        return self._c("2", s)

    def red(self, s: str) -> str:
        return self._c("1;31", s)

    def green(self, s: str) -> str:
        return self._c("1;32", s)

    def yellow(self, s: str) -> str:
        return self._c("1;33", s)

    def cyan(self, s: str) -> str:
        return self._c("1;36", s)

    def magenta(self, s: str) -> str:
        return self._c("1;35", s)


def _enable_windows_ansi() -> bool:
    if os.environ.get("NO_COLOR"):
        return False
    if not sys.stdout.isatty():
        return False
    if os.name == "nt":
        try:
            import ctypes

            k32 = ctypes.windll.kernel32
            handle = k32.GetStdHandle(-11)  # STD_OUTPUT_HANDLE
            mode = ctypes.c_uint32()
            if k32.GetConsoleMode(handle, ctypes.byref(mode)):
                k32.SetConsoleMode(handle, mode.value | 0x0004)
        except Exception:
            pass
    return True


def _bar(score: float | None, width: int = 16) -> str:
    if score is None:
        return "[" + "-" * width + "]  N/A "
    s = max(0.0, min(1.0, float(score)))
    filled = int(round(s * width))
    return "[" + "#" * filled + "." * (width - filled) + f"] {s:5.2f}"


def _short_unit(unit_id: str) -> str:
    parts = unit_id.split(":", 2)
    return parts[2] if len(parts) == 3 else unit_id


def _risk_badge(risk: str, flagged: bool, c: _Ansi) -> str:
    r = risk.upper()
    if not flagged:
        return c.green(f"{r}")
    if r == "CRITICAL":
        return c.red(r)
    if r == "HIGH":
        return c.yellow(r)
    return c.cyan(r)


def render_report(
    res: dict[str, Any],
    source_label: str,
    show_all_lines: bool,
    use_color: bool,
    routing_meta: dict[str, Any] | None = None,
) -> None:
    c = _Ansi(use_color)
    ds = res["dataset_name"].upper()
    parsed = res["parsed_lines"]
    units = res["units"]
    n_flagged = sum(1 for u in units if u["flagged"])
    n_normal = len(units) - n_flagged
    n_ok = sum(1 for r in parsed if r.get("parse_status") in ("ok", "continuation"))
    parse_pct = (100.0 * n_ok / len(parsed)) if parsed else 0.0

    w = 88
    print()
    print(c.cyan("=" * w))
    print(c.bold(f"  LOGPULSE LIVE ANOMALY DETECTION REPORT  |  Dataset: {ds}"))
    print(c.cyan("=" * w))
    print(f"  Input Source   : {source_label}")
    if routing_meta is not None:
        print(
            f"  Routing Info   : Auto-routed {routing_meta['count']} line(s) "
            f"(mean confidence={routing_meta['mean_confidence']:.2f}, "
            f"smoothed={routing_meta.get('smoothed_count', 0)})"
        )
    print(f"  Logs Parsed    : {len(parsed)} lines ({parse_pct:.1f}% parsed)  |  Units Analyzed: {len(units)}")
    print(
        f"  Alert Threshold: {res['operating_threshold']:.4f}  |  "
        f"Fusion Mode: {res['fusion_mode']}"
    )
    verdict_line = (
        c.red(f"{n_flagged} ANOMALY FLAGGED") if n_flagged > 0 else c.green("0 ANOMALIES FLAGGED")
    )
    print(f"  Overall Result : {verdict_line}  /  {c.green(f'{n_normal} NORMAL')}")
    print(c.cyan("=" * w))

    # 1. At-a-glance Summary Table
    print()
    print(c.bold("  SUMMARY BY UNIT"))
    print("  " + "-" * (w - 2))
    print(f"  {'VERDICT':<11} {'UNIT':<28} {'RISK':<9} {'SCORE':>7} {'THRESH':>7} {'LOGS':>5} {'UNSEEN':>6}")
    print("  " + "-" * (w - 2))
    for u in units:
        verdict_raw = "ANOMALY" if u["flagged"] else "NORMAL"
        verdict_col = c.red(f"{verdict_raw:<11}") if u["flagged"] else c.green(f"{verdict_raw:<11}")
        uname = _short_unit(u["unit_id"])
        if len(uname) > 27:
            uname = uname[:24] + "..."
        risk_str = f"{u['risk_level'].upper():<9}"
        risk_col = _risk_badge(risk_str, u["flagged"], c)
        print(
            f"  {verdict_col} {uname:<28} {risk_col} "
            f"{u['anomaly_score']:>7.4f} {u['operating_threshold']:>7.4f} "
            f"{u['n_logs']:>5d} {u['n_new_templates']:>6d}"
        )
    print("  " + "-" * (w - 2))

    # 2. Detailed Card per Unit
    for idx, u in enumerate(units, 1):
        uname = _short_unit(u["unit_id"])
        flagged = u["flagged"]
        cat_human = CATEGORY_LABELS.get(u["anomaly_category"], u["anomaly_category"])
        low_rel = is_low_reliability_unit(u)
        unit_lines = lines_for_unit(u, parsed, res["dataset_name"])

        print()
        if flagged:
            banner = c.red(f"  [{idx}/{len(units)}] FLAGGED ANOMALY  |  {uname}")
        else:
            banner = c.green(f"  [{idx}/{len(units)}] NORMAL UNIT      |  {uname}")
        print(banner)
        print("  " + "-" * (w - 2))

        score_str = f"{u['anomaly_score']:.4f}"
        if flagged:
            override_txt = "  [CRITICAL DOMAIN RULE OVERRIDE]" if u["rule_override"] else ""
            print(
                f"  Verdict        : {c.red('ANOMALY DETECTED')} "
                f"(Risk: {_risk_badge(u['risk_level'], True, c)}, "
                f"Score: {c.bold(score_str)} >= Threshold {u['operating_threshold']:.4f})"
                f"{c.magenta(override_txt)}"
            )
            print(f"  Incident Type  : {c.bold(cat_human)}")
        else:
            print(
                f"  Verdict        : {c.green('NORMAL')} "
                f"(Score: {score_str} < Alert Threshold {u['operating_threshold']:.4f}; "
                f"Risk Band: {u['risk_level'].upper()})"
            )
            print(
                f"  Assessment     : No alert triggered. Routine behavior "
                f"({u['n_logs']} logs, {u['n_error']} errors, {u['n_new_templates']} unseen templates)."
            )

        # Detector Family Bars (with low-reliability warning for sparse units)
        print()
        print(c.bold("  Detector Family Scores (0.00 = Normal, 1.00 = Highly Anomalous):"))
        fam = u["family_scores"]
        for label, key in [
            ("Statistical", "statistical"),
            ("ML (IF/PCA)", "ml"),
            ("Pattern    ", "pattern"),
            ("Domain Rule", "rule"),
        ]:
            val = fam.get(key)
            bar_str = _bar(val)
            if val is not None and val >= 0.85:
                bar_str = c.red(bar_str)
            elif val is not None and val >= 0.60:
                bar_str = c.yellow(bar_str)
            elif val is not None:
                bar_str = c.green(bar_str)
            rel_note = (
                c.yellow("  [low reliability: very few lines]")
                if (low_rel and key in ("statistical", "ml"))
                else ""
            )
            print(f"    {label}  {bar_str}{rel_note}")

        # Deduplicated Fired Detectors Breakdown (each signal ONCE under its OWN label)
        signals = deduplicated_fired_signals(u, res["dataset_name"], unit_lines=unit_lines)
        print()
        if signals:
            title = (
                "  Why It Was Flagged (Triggered Signals):"
                if flagged
                else "  Minor Signals Observed (Below Alert Threshold):"
            )
            print(c.bold(title))
            for sig in signals:
                tag = c.magenta(" [CRITICAL RULE]") if sig["is_critical_override"] else ""
                print(
                    f"    * {sig['label']}{tag}\n"
                    f"      Score={sig['calibrated_score']:.2f} | {sig['detail']} "
                    f"({c.dim(sig['detector_name'])})"
                )
        else:
            print(c.bold("  Triggered Signals:") + " None (all detectors within normal baseline)")

        # Supporting Evidence Log Lines
        if flagged and unit_lines:
            ev_lines = select_evidence_lines(unit_lines, max_lines=6)
            print()
            print(c.bold(f"  Supporting Log Evidence ({len(ev_lines)} key lines from {len(unit_lines)} in unit):"))
            for r in ev_lines:
                tid = int(r["template_id"])
                tid_badge = c.red("UNSEEN") if tid == -1 else f"T{tid:<5d}"
                ln_no = int(r.get("orig_line_no", r["line_no"]))
                msg = str(r.get("message") or r.get("template") or "").strip()
                if len(msg) > 95:
                    msg = msg[:92] + "..."
                print(f"    L{ln_no:02d} [{tid_badge}] {msg}")
        elif not flagged and unit_lines:
            print()
            print(
                c.dim(
                    f"  Unit Log Summary: {len(unit_lines)} routine log lines "
                    f"(use --show-lines to inspect every parsed line)."
                )
            )

    if show_all_lines:
        print()
        print(c.cyan("=" * w))
        print(c.bold(f"  ALL PARSED LOG LINES — {ds} ({len(parsed)} lines)"))
        print(c.cyan("=" * w))
        for r in parsed:
            tid = int(r["template_id"])
            tid_s = c.red("  -1") if tid == -1 else f"{tid:>4d}"
            ln_no = int(r.get("orig_line_no", r["line_no"]))
            ent = r.get("entity_id") or "-"
            val = "-" if r.get("value") is None else str(r["value"])
            tmpl = str(r.get("template", ""))
            wrapped = textwrap.shorten(tmpl, width=68, placeholder="...")
            print(f"  L{ln_no:02d} [{r['parse_status']:<4}] tid={tid_s} | ent={ent:<24} | val={val:<8} | {wrapped}")
    print()


def render_auto_report(
    auto_res: dict[str, Any],
    source_label: str,
    show_all_lines: bool,
    use_color: bool,
) -> None:
    c = _Ansi(use_color)
    rt = auto_res["routing"]
    w = 88

    print()
    print(c.cyan("=" * w))
    print(c.bold("  LOGPULSE AUTO-DETECT ROUTING SUMMARY"))
    print(c.cyan("=" * w))
    print(f"  Input Source   : {source_label}")
    print(
        f"  Total Lines    : {rt['total_lines']} ({rt['non_empty_lines']} non-empty)  |  "
        f"Datasets Detected: {len(auto_res['datasets_detected'])}  |  "
        f"Unknown: {rt['unknown_count']}"
    )
    print(f"  Note           : {c.dim(auto_res['calibration_note'])}")
    print("  " + "-" * (w - 2))
    print(f"  {'DATASET':<14} {'LINES':>8} {'MEAN CONF':>11} {'MIN CONF':>10} {'SMOOTHED':>10} {'FLAGGED':>10}")
    print("  " + "-" * (w - 2))
    for ds in auto_res["datasets_detected"]:
        s = rt["summary"][ds]
        ds_flagged = sum(1 for u in auto_res["by_dataset"][ds]["units"] if u["flagged"])
        ds_units = len(auto_res["by_dataset"][ds]["units"])
        print(
            f"  {ds.upper():<14} {s['count']:>8d} {s['mean_confidence']:>11.4f} "
            f"{s['min_confidence']:>10.4f} {s['smoothed_count']:>10d} "
            f"{f'{ds_flagged}/{ds_units}':>10}"
        )
    if rt["unknown_count"] > 0:
        print(f"  {c.yellow('UNKNOWN'):<14} {rt['unknown_count']:>8d} {'-':>11} {'-':>10} {'0':>10} {'NOT SCORED':>10}")
    print("  " + "-" * (w - 2))

    # Render each detected dataset as its own clearly separated section
    for ds in auto_res["datasets_detected"]:
        ds_res = auto_res["by_dataset"][ds]
        render_report(
            ds_res,
            source_label=f"{source_label} [auto-routed -> {ds.upper()}]",
            show_all_lines=show_all_lines,
            use_color=use_color,
            routing_meta=rt["summary"][ds],
        )

    # Render unknown / unrouted lines separately (never scored by a guessed model)
    unk_non_empty = [u for u in auto_res["unknown_lines"] if u["raw_line"].strip()]
    if unk_non_empty:
        print(c.yellow("=" * w))
        print(c.bold(f"  COULD NOT BE ROUTED ({len(unk_non_empty)} unknown line(s) — NOT SCORED)"))
        print(c.yellow("=" * w))
        for u in unk_non_empty:
            snippet = u["raw_line"] if len(u["raw_line"]) <= 80 else u["raw_line"][:77] + "..."
            print(f"  L{u['line_no']:02d} (conf={u['confidence']:.2f}) | {snippet}")
            print(f"      Reason: {u['reason']}")
        print()


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    ap = argparse.ArgumentParser(description="Score new raw log lines with LogPulse frozen models.")
    ap.add_argument(
        "--dataset",
        default="auto",
        choices=["auto", "hdfs", "openstack", "apache", "linux"],
        help="Target dataset model, or 'auto' (default) to route lines automatically.",
    )
    inp = ap.add_mutually_exclusive_group(required=False)
    inp.add_argument("--file", type=Path, help="Path to raw .log/.txt file to score.")
    inp.add_argument("--text", type=str, help="Raw log text (use \\n for multiple lines).")
    ap.add_argument("--show-lines", action="store_true", help="Also print every parsed log line at the bottom.")
    ap.add_argument("--no-color", action="store_true", help="Disable ANSI terminal colors.")
    ap.add_argument("--json", action="store_true", help="Output full JSON result.")
    args = ap.parse_args()

    if args.file:
        lines = args.file.read_text(encoding="utf-8", errors="replace").splitlines()
        source_label = str(args.file)
    elif args.text is not None:
        lines = args.text.replace("\\n", "\n").splitlines()
        source_label = "inline --text"
    elif not sys.stdin.isatty():
        lines = sys.stdin.read().splitlines()
        source_label = "stdin"
    else:
        ap.error("Provide --file, --text, or pipe log lines via stdin.")
        return

    use_color = (not args.no_color) and _enable_windows_ansi()

    if args.dataset == "auto":
        auto_res = score_auto(lines)
        if args.json:
            print(json.dumps(auto_res, indent=2, default=str))
            return
        render_auto_report(auto_res, source_label=source_label, show_all_lines=args.show_lines, use_color=use_color)
    else:
        res = score_raw_lines(args.dataset, lines)
        if args.json:
            print(json.dumps(res, indent=2, default=str))
            return
        render_report(res, source_label=source_label, show_all_lines=args.show_lines, use_color=use_color)


if __name__ == "__main__":
    main()
