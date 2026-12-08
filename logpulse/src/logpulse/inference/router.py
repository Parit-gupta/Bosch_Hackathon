"""Deterministic, read-only log line and file router for LogPulse Auto-detect mode.

Routes raw log lines to one of the four frozen per-dataset models (hdfs, openstack,
apache, linux) or "unknown" using three explainable, config-weighted evidence signals:
  1. Adapter header regex match (reused directly from each adapter / YAML config)
  2. Domain content fingerprints
  3. Frozen Drain3 template match (template_id != -1)

Hard guarantees:
  - Read-only: never modifies any model, bundle, template dictionary, or Day 1 artifact.
  - Deterministic, zero network or LLM calls.
  - Never guesses silently: lines below min_confidence return dataset="unknown".
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Sequence

import joblib
import yaml

from logpulse.adapters.registry import get_adapter
from logpulse.common.io import CONFIGS_DIR, PROCESSED_DIR, load_config

CANONICAL_DATASETS: tuple[str, ...] = ("hdfs", "openstack", "apache", "linux")

# Content fingerprint patterns per domain (cheap, explainable evidence)
FINGERPRINTS: dict[str, list[tuple[str, re.Pattern[str]]]] = {
    "hdfs": [
        ("blk_id", re.compile(r"\bblk_-?\d+\b")),
        ("dfs_component", re.compile(r"\bdfs\.[A-Za-z0-9_$]+")),
        ("hdfs_ops", re.compile(r"\b(?:PacketResponder|NameSystem\.(?:allocateBlock|addStoredBlock|delete)|DataXceiver|FSDataset|volumeMap)\b")),
    ],
    "openstack": [
        ("req_or_instance", re.compile(r"\breq-[0-9a-f-]{36}\b|\[instance:\s*[0-9a-f-]{36}\]")),
        ("nova_component", re.compile(r"\b(?:nova(?:-[a-z]+)?\.|oslo_service\.|keystonemiddleware\.)")),
        ("nova_logrecord", re.compile(r"\bnova-(?:api|compute|scheduler)\.log")),
        ("openstack_http", re.compile(r'"(?:GET|POST|PUT|DELETE|HEAD|PATCH)\s+/v\d+/[^\s"]+\s+HTTP/[\d.]+"\s+status:\s*\d+')),
    ],
    "apache": [
        ("apache_bracket_lvl", re.compile(r"^\[[A-Z][a-z]{2}\s+[A-Z][a-z]{2}\s+\d{2}\s+\d{2}:\d{2}:\d{2}\s+\d{4}\]\s+\[(?:error|notice|warn|crit|alert|emerg|info|debug)\]")),
        ("mod_jk_or_httpd", re.compile(r"\b(?:mod_jk2?|jk2_init|workerEnv|scoreboard|httpd)\b")),
        ("apache_client_msg", re.compile(r"\[client\s+[^\]]+\]|script not found or unable to stat|Directory index forbidden by rule|File does not exist:")),
    ],
    "linux": [
        ("syslog_daemon_pid", re.compile(r"^(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+\d{1,2}\s+\d{2}:\d{2}:\d{2}\s+\S+\s+[A-Za-z0-9_./()-]+(?:\[\d+\])?:")),
        ("linux_daemons", re.compile(r"\b(?:sshd(?:\(pam_unix\))?|rpc\.statd|kernel:|su\(pam_unix\)|ftpd|named\[\d+\]|syslogd|klogd|crond|xinetd|gdm|cups|anacron|ntpd)\b")),
        ("linux_msgs", re.compile(r"\b(?:authentication failure;|check pass; user unknown|Out of Memory: Killed process|gethostbyname error for|last message repeated \d+ times|session (?:opened|closed) for user)\b")),
    ],
}

_ROUTER_CFG_CACHE: dict[str, Any] | None = None
_ADAPTER_CACHE: dict[str, Any] = {}
_BUNDLE_CACHE: dict[str, dict[str, Any]] = {}


@dataclass
class RouteResult:
    line_no: int
    raw_line: str
    dataset: str
    confidence: float
    reason: str
    runner_up: str | None = None
    runner_up_confidence: float = 0.0
    smoothed: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def load_router_config(config_path: Path | None = None) -> dict[str, Any]:
    """Load router weights, thresholds, and smoothing rules from configs/router.yaml."""
    global _ROUTER_CFG_CACHE
    if config_path is None and _ROUTER_CFG_CACHE is not None:
        return _ROUTER_CFG_CACHE
    p = config_path or (CONFIGS_DIR / "router.yaml")
    with p.open("r", encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    if config_path is None:
        _ROUTER_CFG_CACHE = cfg
    return cfg


def get_cached_adapters(datasets: Sequence[str] = CANONICAL_DATASETS) -> dict[str, Any]:
    """Reuse existing domain adapters (and their compiled header regexes) without duplicating patterns."""
    out: dict[str, Any] = {}
    for ds in datasets:
        if ds not in _ADAPTER_CACHE:
            _ADAPTER_CACHE[ds] = get_adapter(ds, load_config(ds))
        out[ds] = _ADAPTER_CACHE[ds]
    return out


def get_cached_bundles(
    datasets: Sequence[str] = CANONICAL_DATASETS,
    processed_root: Path = PROCESSED_DIR,
) -> dict[str, dict[str, Any]]:
    """Load frozen per-dataset inference bundles read-only (cached in memory)."""
    out: dict[str, dict[str, Any]] = {}
    for ds in datasets:
        cache_key = f"{processed_root}:{ds}"
        if cache_key not in _BUNDLE_CACHE:
            bp = processed_root / ds / "inference_bundle.joblib"
            if bp.exists():
                _BUNDLE_CACHE[cache_key] = joblib.load(bp)
        if cache_key in _BUNDLE_CACHE:
            out[ds] = _BUNDLE_CACHE[cache_key]
    return out


def _score_line_for_dataset(
    raw_line: str,
    ds: str,
    adapter: Any,
    bundle: dict[str, Any] | None,
    weights: dict[str, float],
) -> tuple[float, list[str]]:
    """Score one line against one candidate dataset using header regex, fingerprints, and Drain3 template hit."""
    score = 0.0
    reasons: list[str] = []
    extracted_msg: str | None = None

    # 1. Header regex match (reused directly from adapter.line_re)
    m = adapter.line_re.match(raw_line)
    header_matched = False
    if m is not None:
        header_matched = True
        w_h = float(weights["header_regex"])
        score += w_h
        reasons.append(f"header_regex(+{w_h:.2f})")
        try:
            extracted_msg = m.group("content") or ""
        except IndexError:
            extracted_msg = raw_line
    else:
        # Apache continuation regex (reused directly from ApacheAdapter.continuation_re)
        cont_re = getattr(adapter, "continuation_re", None)
        if cont_re is not None and cont_re.match(raw_line) is not None:
            header_matched = True
            w_c = float(weights["continuation_regex"])
            score += w_c
            reasons.append(f"continuation_regex(+{w_c:.2f})")
            extracted_msg = raw_line

    # 2. Content fingerprints
    fp_hits: list[str] = []
    for fp_name, fp_re in FINGERPRINTS.get(ds, []):
        if fp_re.search(raw_line) is not None:
            fp_hits.append(fp_name)
    if fp_hits:
        w_f = float(weights["fingerprint"])
        score += w_f
        reasons.append(f"fingerprint[{','.join(fp_hits)}](+{w_f:.2f})")

    # 3. Frozen Drain3 template match (only attempted when header or fingerprint gave at least some signal,
    #    or against raw_line for partial fragments, guarding against pure-wildcard templates)
    if bundle is not None and (header_matched or fp_hits):
        drain = bundle.get("drain3_miner")
        if drain is not None:
            candidate_text = extracted_msg if extracted_msg is not None else raw_line
            if candidate_text.strip():
                cluster = drain.match(candidate_text)
                if cluster is not None:
                    tid = int(cluster.cluster_id)
                    tmpl = str(bundle.get("drain3_template_map", {}).get(tid, cluster.get_template()))
                    # Guard: ignore degenerate template composed solely of wildcards
                    non_wild = [tok for tok in tmpl.split() if not (tok.startswith("<") and tok.endswith(">"))]
                    if non_wild:
                        w_t = float(weights["template_hit"])
                        score += w_t
                        reasons.append(f"template_hit[T{tid}](+{w_t:.2f})")

    return min(score, 1.0), reasons


def route_lines(
    lines: Sequence[str],
    bundles: dict[str, dict[str, Any]] | None = None,
    config: dict[str, Any] | None = None,
    processed_root: Path = PROCESSED_DIR,
) -> list[RouteResult]:
    """Route each raw log line independently to a dataset or 'unknown' with explainable confidence."""
    cfg = config or load_router_config()
    datasets: list[str] = list(cfg.get("datasets", CANONICAL_DATASETS))
    weights: dict[str, float] = cfg["weights"]
    th: dict[str, float] = cfg["thresholds"]
    min_conf = float(th["min_confidence"])
    amb_margin = float(th.get("ambiguity_margin", 0.20))
    amb_penalty = float(th.get("ambiguity_penalty_factor", 0.25))

    adapters = get_cached_adapters(datasets)
    if bundles is None:
        bundles = get_cached_bundles(datasets, processed_root=processed_root)

    results: list[RouteResult] = []
    for idx, raw in enumerate(lines, 1):
        line = raw.rstrip("\r\n")
        if not line.strip():
            results.append(
                RouteResult(
                    line_no=idx,
                    raw_line=line,
                    dataset="unknown",
                    confidence=0.0,
                    reason="empty line",
                )
            )
            continue

        scored: list[tuple[float, str, list[str]]] = []
        for ds in datasets:
            sc, rlist = _score_line_for_dataset(line, ds, adapters[ds], bundles.get(ds), weights)
            scored.append((sc, ds, rlist))

        # Deterministic tie-break by canonical dataset order
        scored.sort(key=lambda x: (-x[0], datasets.index(x[1])))
        best_score, best_ds, best_reasons = scored[0]
        ru_score, ru_ds, _ = scored[1] if len(scored) > 1 else (0.0, None, [])

        runner_up = ru_ds if ru_score > 0.0 else None
        runner_up_conf = round(ru_score, 4) if runner_up else 0.0

        # Apply documented ambiguity penalty whenever a runner-up has competing evidence
        final_conf = best_score
        extra_note = ""
        if runner_up is not None and best_score > 0.0:
            ratio = ru_score / best_score
            final_conf = max(0.0, best_score * (1.0 - amb_penalty * ratio))
            margin = best_score - ru_score
            if margin < amb_margin:
                extra_note = f"; ambiguous_with={runner_up}({ru_score:.2f})"
            else:
                extra_note = f"; runner_up={runner_up}({ru_score:.2f})"

        final_conf = round(min(max(final_conf, 0.0), 1.0), 4)

        if final_conf < min_conf:
            reason = (
                f"below min_confidence ({final_conf:.2f} < {min_conf:.2f}); "
                + (
                    f"best={best_ds}({', '.join(best_reasons)})"
                    if best_reasons
                    else "no header, fingerprint, or template evidence matched"
                )
                + extra_note
            )
            results.append(
                RouteResult(
                    line_no=idx,
                    raw_line=line,
                    dataset="unknown",
                    confidence=final_conf,
                    reason=reason,
                    runner_up=best_ds if best_score > 0.0 else None,
                    runner_up_confidence=round(best_score, 4) if best_score > 0.0 else 0.0,
                )
            )
        else:
            reason = " + ".join(best_reasons) + extra_note
            results.append(
                RouteResult(
                    line_no=idx,
                    raw_line=line,
                    dataset=best_ds,
                    confidence=final_conf,
                    reason=reason,
                    runner_up=runner_up,
                    runner_up_confidence=runner_up_conf,
                )
            )

    return results


def route_file(
    lines: Sequence[str],
    bundles: dict[str, dict[str, Any]] | None = None,
    config: dict[str, Any] | None = None,
    processed_root: Path = PROCESSED_DIR,
) -> dict[str, Any]:
    """Route every line in a file, apply isolated-line contiguity smoothing, and group by dataset."""
    cfg = config or load_router_config()
    datasets: list[str] = list(cfg.get("datasets", CANONICAL_DATASETS))
    min_conf = float(cfg["thresholds"]["min_confidence"])
    sm_cfg = cfg.get("smoothing", {})
    sm_enabled = bool(sm_cfg.get("enabled", True))
    sm_max_conf = float(sm_cfg.get("max_confidence_to_smooth", 0.44))
    sm_conf = float(sm_cfg.get("smoothed_confidence", 0.55))

    routes = route_lines(lines, bundles=bundles, config=cfg, processed_root=processed_root)

    # Documented contiguity smoothing rule:
    # Smooth an isolated non-empty line with low confidence (<= sm_max_conf) or "unknown"
    # ONLY when BOTH its immediately preceding and immediately following non-empty neighbors
    # routed confidently (>= min_confidence) to the exact same dataset.
    if sm_enabled and len(routes) >= 3:
        non_empty_indices = [i for i, r in enumerate(routes) if r.raw_line.strip()]
        smoothed_updates: list[tuple[int, str]] = []
        for pos in range(1, len(non_empty_indices) - 1):
            idx = non_empty_indices[pos]
            r = routes[idx]
            if r.dataset == "unknown" or r.confidence <= sm_max_conf:
                prev_r = routes[non_empty_indices[pos - 1]]
                next_r = routes[non_empty_indices[pos + 1]]
                if (
                    prev_r.dataset != "unknown"
                    and prev_r.dataset == next_r.dataset
                    and prev_r.confidence >= min_conf
                    and next_r.confidence >= min_conf
                ):
                    smoothed_updates.append((idx, prev_r.dataset))
        for idx, target_ds in smoothed_updates:
            old = routes[idx]
            routes[idx] = RouteResult(
                line_no=old.line_no,
                raw_line=old.raw_line,
                dataset=target_ds,
                confidence=round(sm_conf, 4),
                reason=f"smoothed_by_neighbors(prev={target_ds}, next={target_ds}); prior={old.reason}",
                runner_up=old.runner_up,
                runner_up_confidence=old.runner_up_confidence,
                smoothed=True,
            )

    grouped_lines: dict[str, list[tuple[int, str]]] = {ds: [] for ds in datasets}
    grouped_routes: dict[str, list[RouteResult]] = {ds: [] for ds in datasets}
    unknown_routes: list[RouteResult] = []

    for r in routes:
        if r.dataset in grouped_lines:
            grouped_lines[r.dataset].append((r.line_no, r.raw_line))
            grouped_routes[r.dataset].append(r)
        else:
            unknown_routes.append(r)

    summary: dict[str, dict[str, Any]] = {}
    for ds in datasets:
        rlist = grouped_routes[ds]
        if rlist:
            confs = [r.confidence for r in rlist]
            summary[ds] = {
                "count": len(rlist),
                "mean_confidence": round(sum(confs) / len(confs), 4),
                "min_confidence": round(min(confs), 4),
                "max_confidence": round(max(confs), 4),
                "smoothed_count": sum(1 for r in rlist if r.smoothed),
            }

    non_empty_total = sum(1 for r in routes if r.raw_line.strip())
    unknown_non_empty = [r for r in unknown_routes if r.raw_line.strip()]

    dominant_dataset: str | None = None
    dominant_confidence = 0.0
    if summary:
        dominant_dataset = max(summary.keys(), key=lambda d: (summary[d]["count"], summary[d]["mean_confidence"]))
        dominant_confidence = summary[dominant_dataset]["mean_confidence"]

    return {
        "total_lines": len(routes),
        "non_empty_lines": non_empty_total,
        "datasets_detected": [ds for ds in datasets if ds in summary],
        "summary": summary,
        "unknown_count": len(unknown_non_empty),
        "empty_count": len(unknown_routes) - len(unknown_non_empty),
        "dominant_dataset": dominant_dataset,
        "dominant_confidence": dominant_confidence,
        "grouped_lines": {ds: v for ds, v in grouped_lines.items() if v},
        "grouped_routes": {ds: v for ds, v in grouped_routes.items() if v},
        "unknown_lines": unknown_routes,
        "routes": routes,
    }
