"""Day 1 findings: dataset profile + top anomalies + affected services + early signals -> artifacts/findings.json."""
from __future__ import annotations

import json
from pathlib import Path

from ..settings import artifacts_dir
from ..trace import utcnow


def _load_profile() -> dict:
    p = artifacts_dir() / "findings.json"
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8")).get("profile", {})
    return {}


def _strongest(signals) -> dict | None:
    sig = json.loads(signals) if isinstance(signals, str) else (signals or [])
    sig = [s for s in sig if s.get("z") is not None]
    return max(sig, key=lambda s: abs(s["z"])) if sig else None


def build(ctx) -> dict:
    prof = ctx.profile or _load_profile()
    win = ctx.window_info or {}
    a = ctx.q("SELECT * FROM anomalies ORDER BY score DESC")
    real = a[~a["is_normal_spike"].fillna(False).astype(bool)] if not a.empty else a
    top, early, affected = [], [], {}
    if not real.empty:
        for _, r in real.head(5).iterrows():
            top.append({"anomaly_id": r["anomaly_id"], "service": r["service"], "severity": r["severity"],
                        "window_start": str(r["window_start"]), "detectors": json.loads(r["detectors"] or "[]"),
                        "strongest_signal": _strongest(r["signals"]), "needs_review": bool(r["needs_review"])})
        for _, r in real.sort_values("window_start").head(3).iterrows():
            early.append({"anomaly_id": r["anomaly_id"], "service": r["service"],
                          "window_start": str(r["window_start"]), "strongest_signal": _strongest(r["signals"])})
        affected = {k: int(v) for k, v in real["service"].value_counts().items()}
    services = prof.get("services", {})
    facts = {
        "n_files": prof.get("n_files", 0), "formats": prof.get("formats", {}), "lines": prof.get("n_lines", 0),
        "events": prof.get("n_events", 0), "parse_rate": prof.get("parse_rate", 0.0),
        "time_start": prof.get("time_start"), "time_end": prof.get("time_end"),
        "n_services": len(services), "services": services, "levels": prof.get("levels", {}),
        "key_events": prof.get("key_events", {}), "window_s": win.get("window_s"),
        "baseline_start": win.get("baseline_start"), "baseline_end": win.get("baseline_end"),
        "n_anomalies": int(len(real)),
        "n_needs_review": int(real["needs_review"].fillna(False).astype(bool).sum()) if not real.empty else 0,
        "n_normal_spikes": int(len(a) - len(real)) if not a.empty else 0,
        "top_anomalies": top, "affected_services": affected, "early_signals": early,
    }
    return {"facts": facts, "summary_rules": rules_summary(facts)}


def rules_summary(f: dict) -> str:
    services = list(f["services"])
    formats = ", ".join(k for k in f["formats"] if k != "skipped") or "none"
    parts = [
        f"Parsed {f['lines']:,} lines from {f['n_files']} file(s) (format: {formats}; parse rate "
        f"{100 * f['parse_rate']:.1f}%), from {f['time_start']} to {f['time_end']}, across {f['n_services']} "
        f"service(s): {', '.join(services[:5])}{' and others' if len(services) > 5 else ''}."
    ]
    if f["levels"]:
        parts.append("Levels: " + ", ".join(f"{k} {v:,}" for k, v in f["levels"].items()) + ".")
    ke = {k: v for k, v in f["key_events"].items() if v}
    if ke:
        parts.append("Key events: " + ", ".join(f"{v:,} {k.replace('_', ' ')}" for k, v in ke.items()) + ".")
    if f["n_anomalies"] == 0:
        parts.append("No anomaly was confirmed by two or more detectors.")
    else:
        parts.append(f"{f['n_anomalies']} anomalies confirmed ({f['n_needs_review']} need human review). "
                     "Most affected: " + ", ".join(f"{k} ({v})" for k, v in list(f["affected_services"].items())[:3])
                     + ".")
        if f["early_signals"]:
            e = f["early_signals"][0]
            s = e.get("strongest_signal")
            detail = (f": {s['metric']} {s['observed']:.4g} vs baseline {s['baseline']:.4g} (z {s['z']:.1f})"
                      if s else "")
            parts.append(f"Earliest signal: {e['anomaly_id']} in {e['service']} at {e['window_start']}{detail}.")
    if f["n_normal_spikes"]:
        parts.append(f"{f['n_normal_spikes']} volume spike(s) were classified as normal.")
    return " ".join(parts)


def write(ctx, f: dict, exp) -> Path:
    out = {"run_id": ctx.run_id, "generated_at": utcnow().isoformat(timespec="seconds"),
           "summary": exp.text, "summary_source": exp.source, "verifier_verdict": exp.verdict,
           **f["facts"], "profile": ctx.profile}
    text = json.dumps(out, indent=2, default=str)
    main = artifacts_dir() / "findings.json"
    main.parent.mkdir(parents=True, exist_ok=True)
    main.write_text(text, encoding="utf-8")
    (ctx.trace.dir / "findings.json").write_text(text, encoding="utf-8")
    return main
