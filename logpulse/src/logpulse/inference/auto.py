"""Unified Auto-detect scoring entry point and shared signal-formatting helpers.

Orchestrates:
  1. Deterministic per-line & file-level routing (router.route_file)
  2. Strict per-dataset scoring via existing frozen bundles (bundle.score_raw_lines)
  3. Unified result assembly preserving per-dataset calibration boundaries
  4. Shared, bug-free human-readable signal formatting for CLI and Streamlit UI
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any, Sequence

from logpulse.common.io import PROCESSED_DIR
from logpulse.inference.bundle import _floor_timestamp, score_raw_lines
from logpulse.inference.router import (
    CANONICAL_DATASETS,
    get_cached_bundles,
    load_router_config,
    route_file,
)

CALIBRATION_NOTE = (
    "Scores are calibrated per dataset (0..1) against each domain's own training baseline "
    "and must NOT be compared or ranked across different datasets."
)

DETECTOR_LABELS: dict[str, str] = {
    "stat_rolling_zscore_volume": "Log volume spike above normal baseline (Z-score)",
    "stat_iqr_volume": "Log volume outside normal IQR range",
    "stat_zscore_error_count": "Error count spike above normal baseline (Z-score)",
    "stat_zscore_unit_length": "Unusual number of log events in unit (Z-score)",
    "stat_iqr_duration": "Lifecycle duration outside normal IQR range",
    "stat_zscore_value_max": "Unusual numeric metric / size / latency (Z-score)",
    "stat_template_jsd": "Event pattern mix diverges from normal baseline (JSD)",
    "ml_iforest_counts": "Isolation Forest flagged unusual template-count vector",
    "ml_pca_recon": "PCA reconstruction flagged abnormal event structure",
    "ml_ecod_counts": "ECOD empirical outlier detector flagged template-count tail",
    "ml_hbos_counts": "HBOS histogram outlier detector flagged rare feature bin",
    "ml_lof_counts": "Local Outlier Factor flagged local density deviation",
    "ml_autoencoder_recon": "Autoencoder MLP flagged high reconstruction error",
    "ml_mahalanobis_mcd": "Robust MCD Mahalanobis flagged multivariate count distance",
    "ml_hw_ewma_residual": "Holt-Winters/EWMA forecast-residual burst detected",
    "ml_lgbm_supervised": "Supervised LightGBM classifier flagged anomaly pattern",
    "pattern_unseen_template": "Unseen log template (never observed in training)",
    "pattern_rare_transitions": "Rare or abnormal event sequence transition",
    "pattern_rare_template_burst": "Burst of rare log templates",
    "rule_hdfs_exception_templates": "HDFS exception / interrupted / deletion error signature",
    "rule_hdfs_replica_deviation": "HDFS replica count deviated from normal",
    "rule_openstack_extreme_latency": "OpenStack extreme VM / request latency",
    "rule_openstack_lifecycle_or_error": "OpenStack incomplete VM lifecycle or error signature",
    "rule_apache_error_burst": "Apache error burst above p99 baseline",
    "rule_apache_worker_fault": "Apache worker / mod_jk fault storm",
    "rule_linux_auth_security": "Linux exploit signature or auth brute-force burst",
    "rule_linux_kernel_fault_burst": "Linux kernel / OOM fault burst",
}

CATEGORY_LABELS: dict[str, str] = {
    "security_pattern": "Security / Exploit Pattern",
    "unseen_pattern": "Unseen Event Pattern",
    "repeated_failure": "Repeated Failure / Exception",
    "abnormal_sequence": "Abnormal Event Sequence",
    "frequency_spike": "Frequency / Metric Spike",
    "other": "General Behavioral Anomaly",
}

LOW_RELIABILITY_LINE_THRESHOLD = 2


def is_low_reliability_unit(unit: dict[str, Any]) -> bool:
    """Return True when a unit has too few log lines for reliable statistical/ML density estimates."""
    return int(unit.get("n_logs", 0)) <= LOW_RELIABILITY_LINE_THRESHOLD


def _fmt_num(val: Any) -> str:
    if val is None:
        return "N/A"
    try:
        v = float(val)
    except (TypeError, ValueError):
        return str(val)
    if abs(v) >= 1_000_000:
        return f"{v:,.0f}"
    if abs(v) >= 100:
        return f"{v:,.1f}"
    return f"{v:.3f}"


def lines_for_unit(
    unit: dict[str, Any],
    parsed_lines: list[dict[str, Any]],
    dataset: str,
) -> list[dict[str, Any]]:
    """Return parsed lines belonging to a specific entity or time-window unit."""
    ut = unit.get("unit_type")
    eid = unit.get("entity_id")
    if ut == "entity" and eid:
        return [
            r
            for r in parsed_lines
            if r.get("entity_id") == eid or eid in (r.get("entity_ids_all") or [])
        ]
    uid = str(unit.get("unit_id", ""))
    win_str = uid.split(":window:", 1)[1] if ":window:" in uid else ""
    win_s = 300 if dataset == "openstack" else 3600
    matched = []
    for r in parsed_lines:
        ts = r.get("timestamp")
        if isinstance(ts, datetime) and win_str:
            floored = _floor_timestamp(ts, win_s)
            if floored.isoformat() == win_str:
                matched.append(r)
        elif not win_str:
            matched.append(r)
    return matched if matched else parsed_lines


def select_evidence_lines(unit_lines: list[dict[str, Any]], max_lines: int = 6) -> list[dict[str, Any]]:
    """Prioritize unseen templates, errors/warnings, exceptions, or notable lines."""
    suspicious_kw = (
        "exception", "interrupted", "error", "unexpected", "fail", "killed",
        "out of memory", "unable", "invalid", "gethostbyname", "authentication",
        "denied", "refused", "timeout", "corrupt",
    )

    def _priority(r: dict[str, Any]) -> tuple[int, int]:
        tid = int(r.get("template_id", -1))
        lvl = str(r.get("level_norm", "")).upper()
        msg = str(r.get("template", "") + " " + str(r.get("message", ""))).lower()
        ln = int(r.get("orig_line_no", r.get("line_no", 0)))
        if tid == -1:
            return (0, ln)
        if lvl in ("ERROR", "FATAL", "CRITICAL"):
            return (1, ln)
        if any(k in msg for k in suspicious_kw):
            return (2, ln)
        if lvl == "WARN":
            return (3, ln)
        return (4, ln)

    ranked = sorted(unit_lines, key=_priority)
    picked = ranked[:max_lines]
    return sorted(picked, key=lambda r: int(r.get("orig_line_no", r.get("line_no", 0))))


def format_triggered_signal(
    detector: dict[str, Any],
    dataset: str,
    unit_lines: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build a clean, unambiguous, unit-aware label and detail string for one detector."""
    dname = str(detector["detector_name"])
    label = DETECTOR_LABELS.get(dname, dname)
    obs = detector.get("observed_value")
    base = detector.get("baseline_value")
    cal = float(detector.get("calibrated_score", 0.0))
    is_crit = bool(detector.get("is_critical_override", False))

    # Signature-style rules
    if dname == "rule_linux_auth_security":
        has_exploit = False
        if unit_lines:
            has_exploit = any(
                "gethostbyname error" in str(r.get("message", "")).lower()
                or "gethostbyname error" in str(r.get("template", "")).lower()
                for r in unit_lines
            )
        if has_exploit or (obs is not None and base is not None and float(obs) < float(base)):
            label = "Linux exploit signature detected"
            detail = "matched exploit signature (rpc.statd gethostbyname)"
        else:
            label = "Linux authentication brute-force burst"
            detail = f"{float(obs or 0):.0f} auth failures/hour vs {float(base or 0):.1f} expected (p99)"
    elif dname == "rule_hdfs_exception_templates":
        detail = f"matched {float(obs or 0):.0f} HDFS exception/interruption signature(s) (0 expected)"
    elif dname == "rule_openstack_lifecycle_or_error":
        detail = "matched incomplete VM lifecycle or error signature (0 expected)"
    elif dname == "pattern_unseen_template":
        detail = f"{float(obs or 0):.0f} unseen template(s) (0 expected in training)"
    # Count / rate / latency / metric rules with explicit units
    elif dname in ("stat_rolling_zscore_volume", "stat_iqr_volume"):
        detail = f"{float(obs or 0):.0f} logs/hour vs {float(base or 0):.1f} expected"
    elif dname in ("stat_zscore_error_count", "rule_apache_error_burst"):
        detail = f"{float(obs or 0):.0f} errors/hour vs {float(base or 0):.1f} expected"
    elif dname == "rule_apache_worker_fault":
        detail = f"{float(obs or 0):.0f} worker fault events/hour vs {float(base or 0):.1f} expected"
    elif dname == "rule_linux_kernel_fault_burst":
        detail = f"{float(obs or 0):.0f} kernel faults/hour vs {float(base or 0):.1f} expected"
    elif dname == "stat_zscore_unit_length":
        detail = f"{float(obs or 0):.0f} events/unit vs {float(base or 0):.1f} expected"
    elif dname == "stat_iqr_duration":
        detail = f"{float(obs or 0):.1f}s duration vs {float(base or 0):.1f}s expected"
    elif dname == "rule_openstack_extreme_latency" or (dname == "stat_zscore_value_max" and dataset == "openstack"):
        detail = f"{float(obs or 0):.2f}s latency vs {float(base or 0):.2f}s expected"
    elif dname == "stat_zscore_value_max" and dataset == "hdfs":
        detail = f"{_fmt_num(obs)} bytes vs {_fmt_num(base)} bytes expected"
    elif dname == "rule_hdfs_replica_deviation":
        detail = f"{float(obs or 0):.0f} replicas vs {float(base or 0):.0f} expected"
    elif dname == "stat_template_jsd":
        detail = f"template mix divergence JSD={float(obs or 0):.3f} (0.000 expected)"
    elif dname == "ml_pca_recon":
        detail = f"PCA reconstruction error={_fmt_num(obs)} vs {_fmt_num(base)} baseline"
    elif dname == "ml_iforest_counts":
        detail = f"Isolation Forest outlier score={_fmt_num(obs)} vs {_fmt_num(base)} baseline"
    elif dname == "pattern_rare_transitions":
        detail = f"rare transition score={_fmt_num(obs)} vs {_fmt_num(base)} baseline"
    elif dname == "pattern_rare_template_burst":
        detail = f"rare template burst score={_fmt_num(obs)} vs {_fmt_num(base)} baseline"
    else:
        detail = f"observed={_fmt_num(obs)} vs baseline={_fmt_num(base)}"

    return {
        "detector_name": dname,
        "detector_family": str(detector.get("detector_family", "")),
        "label": label,
        "detail": detail,
        "calibrated_score": round(cal, 4),
        "is_critical_override": is_crit,
    }


def deduplicated_fired_signals(
    unit: dict[str, Any],
    dataset: str,
    unit_lines: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Return each fired detector AT MOST ONCE, sorted by calibrated_score descending, with clean labels."""
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    fired = [d for d in unit.get("detectors", []) if d.get("fired")]
    for d in sorted(fired, key=lambda x: (-float(x.get("calibrated_score", 0.0)), str(x.get("detector_name", "")))):
        dname = str(d.get("detector_name", ""))
        if not dname or dname in seen:
            continue
        seen.add(dname)
        out.append(format_triggered_signal(d, dataset, unit_lines=unit_lines))
    return out


def _coerce_lines(lines_or_file: Sequence[str] | str | Path) -> list[str]:
    if isinstance(lines_or_file, Path):
        return lines_or_file.read_text(encoding="utf-8", errors="replace").splitlines()
    if isinstance(lines_or_file, str):
        p = Path(lines_or_file)
        if "\n" not in lines_or_file and "\r" not in lines_or_file and p.exists() and p.is_file():
            return p.read_text(encoding="utf-8", errors="replace").splitlines()
        return lines_or_file.splitlines()
    return [str(ln) for ln in lines_or_file]


def score_auto(
    lines_or_file: Sequence[str] | str | Path,
    bundles: dict[str, dict[str, Any]] | None = None,
    config: dict[str, Any] | None = None,
    processed_root: Path = PROCESSED_DIR,
) -> dict[str, Any]:
    """Auto-route raw log lines by dataset and score each detected dataset with its own frozen model.

    Returns a unified response keeping per-dataset sections separate (scores are calibrated per dataset).
    Unknown lines are listed separately as 'could not be routed' and never scored by a guessed model.
    """
    raw_lines = _coerce_lines(lines_or_file)
    cfg = config or load_router_config()
    datasets = list(cfg.get("datasets", CANONICAL_DATASETS))
    if bundles is None:
        bundles = get_cached_bundles(datasets, processed_root=processed_root)

    routing = route_file(raw_lines, bundles=bundles, config=cfg, processed_root=processed_root)

    by_dataset: dict[str, dict[str, Any]] = {}
    unified_results: list[dict[str, Any]] = []

    for ds in routing["datasets_detected"]:
        pairs = routing["grouped_lines"][ds]
        ds_routes = routing["grouped_routes"][ds]
        orig_line_nos = [ln_no for ln_no, _ in pairs]
        ds_raw_lines = [txt for _, txt in pairs]

        # Score using the existing frozen per-dataset scorer (untouched models/thresholds/calibrators)
        ds_res = score_raw_lines(
            ds,
            ds_raw_lines,
            bundle=bundles.get(ds),
            processed_root=processed_root,
        )

        # Attach original line numbers & routing metadata to each parsed line (non-destructive)
        route_by_orig = {r.line_no: r for r in ds_routes}
        for row, orig_ln in zip(ds_res["parsed_lines"], orig_line_nos):
            row["orig_line_no"] = orig_ln
            rr = route_by_orig.get(orig_ln)
            if rr is not None:
                row["routing_confidence"] = rr.confidence
                row["routing_reason"] = rr.reason

        ds_summary = routing["summary"][ds]
        ds_mean_conf = ds_summary["mean_confidence"]
        ds_sample_reason = ds_routes[0].reason if ds_routes else ""

        enriched_units: list[dict[str, Any]] = []
        for u in ds_res["units"]:
            u_lines = lines_for_unit(u, ds_res["parsed_lines"], ds)
            ev_lines = select_evidence_lines(u_lines, max_lines=6)
            u_confs = [r.get("routing_confidence", ds_mean_conf) for r in u_lines if "routing_confidence" in r]
            u_conf = round(sum(u_confs) / len(u_confs), 4) if u_confs else ds_mean_conf
            u_reasons = [r.get("routing_reason", "") for r in u_lines if r.get("routing_reason")]
            u_reason = u_reasons[0] if u_reasons else ds_sample_reason
            low_rel = is_low_reliability_unit(u)

            evidence_payload = [
                {
                    "line_no": int(r.get("orig_line_no", r["line_no"])),
                    "template_id": int(r["template_id"]),
                    "message": str(r.get("message") or r.get("template") or ""),
                    "parse_status": str(r.get("parse_status", "ok")),
                }
                for r in ev_lines
            ]

            unified_rec = {
                **u,
                "dataset_name": ds,
                "routing_confidence": u_conf,
                "routing_reason": u_reason,
                "low_reliability": low_rel,
                "evidence": evidence_payload,
                "formatted_signals": deduplicated_fired_signals(u, ds, unit_lines=u_lines),
            }
            enriched_units.append(unified_rec)
            unified_results.append(unified_rec)

        ds_res["routing_summary"] = ds_summary
        ds_res["units"] = enriched_units
        by_dataset[ds] = ds_res

    unknown_payload = [
        {
            "line_no": r.line_no,
            "raw_line": r.raw_line,
            "confidence": r.confidence,
            "reason": r.reason,
            "runner_up": r.runner_up,
            "runner_up_confidence": r.runner_up_confidence,
        }
        for r in routing["unknown_lines"]
    ]

    return {
        "mode": "auto",
        "calibration_note": CALIBRATION_NOTE,
        "datasets_detected": routing["datasets_detected"],
        "routing": {
            "total_lines": routing["total_lines"],
            "non_empty_lines": routing["non_empty_lines"],
            "summary": routing["summary"],
            "unknown_count": routing["unknown_count"],
            "empty_count": routing["empty_count"],
            "dominant_dataset": routing["dominant_dataset"],
            "dominant_confidence": routing["dominant_confidence"],
        },
        "by_dataset": by_dataset,
        "unified_results": unified_results,
        "unknown_lines": unknown_payload,
    }
