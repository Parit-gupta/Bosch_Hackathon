"""Settings and paths. config/settings.yaml is merged over the defaults below."""
from __future__ import annotations

import copy
import os
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(os.environ.get("LOGPULSE_HOME") or Path(__file__).resolve().parents[2])

DEFAULTS: dict[str, Any] = {
    "windows": {"target_min": 150, "target_max": 400, "min_seconds": 10, "max_seconds": 3600},
    "baseline": {"fraction": 0.35, "mode": "quietest", "min_minutes": 60, "min_windows": 20},
    "drain": {"sim_th": 0.7, "depth": 5, "max_children": 100},
    "detectors": {
        "z_threshold": 3.5,
        "z_extreme": 6.0,
        "min_logs_for_rate": 5,
        "rare_max_count": 1,
        "pca_variance": 0.95,
        "pca_quantile": 0.995,
        "iforest_contamination": 0.02,
        "ngram_history": 10,
        "ngram_topk": 9,
        "random_state": 42,
    },
    "fusion": {"min_votes": 2},
    "evidence": {"min_lines": 3, "max_lines": 10},
    "correlation": {"window_slack": 2, "max_zooms": 3},
    "risk": {"high": 70, "medium": 40},
    "llm": {"max_calls_per_run": 10, "timeout_s": 20, "retries": 1, "model": "claude-opus-5-5", "effort": "low",
            "max_tokens": 4000, "top_incidents": 3, "top_predictions": 3, "parallel": 3,
            "advisor_effort": "medium", "advisor_timeout_s": 60, "advisor_max_turns": 4, "advisor_max_tool_calls": 6},
    "ingest": {"chunk_lines": 100_000, "sniff_lines": 200, "max_line_chars": 20_000},
    "parallel": {
        "enabled": True,
        "min_workers": 1,
        "max_workers": 4,
        "workers": None,
        "min_bytes_for_parallel": 20_971_520,
        "min_lines_for_parallel": 80_000,
        "chunk_lines": 50_000,
        "max_chunk_bytes": 16_777_216,
        "memory_budget_mb": 1024,
        "max_in_flight_multiplier": 2,
        "chunk_timeout_s": 120.0,
        "max_retries": 2,
        "checkpoint_dir": None,
        "keep_checkpoints_on_fail": True,
    },
    "live": {"interval_s": 15, "max_lines_per_request": 20_000},
}


def _merge(base: dict, override: dict) -> dict:
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            _merge(base[key], value)
        else:
            base[key] = value
    return base


def load_settings(path: Path | None = None) -> dict[str, Any]:
    cfg = copy.deepcopy(DEFAULTS)
    p = Path(path) if path else ROOT / "config" / "settings.yaml"
    if p.exists():
        with open(p, encoding="utf-8") as f:
            _merge(cfg, yaml.safe_load(f) or {})
    return cfg


def db_path() -> Path:
    """The DuckDB file readers use. Override with LOGPULSE_DB."""
    return Path(os.environ.get("LOGPULSE_DB") or ROOT / "data" / "logpulse.duckdb")


def artifacts_dir() -> Path:
    """Where findings.json and run traces go. Override with LOGPULSE_ARTIFACTS."""
    return Path(os.environ.get("LOGPULSE_ARTIFACTS") or ROOT / "artifacts")


def live_dir() -> Path:
    """Where logs received over the HTTP API are spooled (python -m logpulse serve). Override with LOGPULSE_LIVE."""
    return Path(os.environ.get("LOGPULSE_LIVE") or ROOT / "data" / "live")
