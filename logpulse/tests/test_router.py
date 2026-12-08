"""Task 6 tests for deterministic read-only Auto-detect router, score_auto, CLI override, and report formatting."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = PROJECT_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from logpulse.inference.auto import (
    deduplicated_fired_signals,
    is_low_reliability_unit,
    score_auto,
)
from logpulse.inference.bundle import score_raw_lines
from logpulse.inference.router import load_router_config, route_file, route_lines

SAMPLES_DIR = PROJECT_ROOT / "samples"
SAMPLE_FILES = {
    "hdfs": SAMPLES_DIR / "hdfs_demo.log",
    "openstack": SAMPLES_DIR / "openstack_demo.log",
    "apache": SAMPLES_DIR / "apache_demo.log",
    "linux": SAMPLES_DIR / "linux_demo.log",
}


def test_router_config_weights_loaded_from_yaml() -> None:
    cfg = load_router_config()
    assert set(cfg["datasets"]) == {"hdfs", "openstack", "apache", "linux"}
    w = cfg["weights"]
    assert w["header_regex"] > 0 and w["fingerprint"] > 0 and w["template_hit"] > 0
    assert 0.0 < cfg["thresholds"]["min_confidence"] < 1.0


@pytest.mark.parametrize("ds", ["hdfs", "openstack", "apache", "linux"])
def test_known_sample_line_routes_to_correct_dataset(ds: str) -> None:
    first_line = SAMPLE_FILES[ds].read_text(encoding="utf-8").splitlines()[0]
    res = route_lines([first_line])
    assert len(res) == 1
    assert res[0].dataset == ds
    assert res[0].confidence >= 0.75
    assert "header_regex" in res[0].reason


def test_mixed_four_sample_files_split_correctly_plus_unknown() -> None:
    mixed_lines: list[str] = []
    ground_truth: list[str] = []
    for ds in ["hdfs", "openstack", "apache", "linux"]:
        lines = [ln for ln in SAMPLE_FILES[ds].read_text(encoding="utf-8").splitlines() if ln.strip()]
        mixed_lines.extend(lines)
        ground_truth.extend([ds] * len(lines))

    # Append one non-log sentence (must become unknown, not scored)
    mixed_lines.append("Hello evaluator, this plain sentence is not a system log.")
    ground_truth.append("unknown")

    rf = route_file(mixed_lines)
    assert rf["datasets_detected"] == ["hdfs", "openstack", "apache", "linux"]
    assert rf["unknown_count"] == 1

    # Verify per-dataset accuracy vs known ground truth
    per_ds_correct: dict[str, int] = {ds: 0 for ds in ["hdfs", "openstack", "apache", "linux", "unknown"]}
    per_ds_total: dict[str, int] = {ds: 0 for ds in ["hdfs", "openstack", "apache", "linux", "unknown"]}
    for r, gt in zip(rf["routes"], ground_truth):
        per_ds_total[gt] += 1
        if r.dataset == gt:
            per_ds_correct[gt] += 1

    for ds in ["hdfs", "openstack", "apache", "linux", "unknown"]:
        acc = per_ds_correct[ds] / per_ds_total[ds]
        assert acc == 1.0, f"Routing accuracy for {ds} was {acc:.4f}"

    # Verify score_auto produces 4 separate dataset sections + 1 unknown line
    auto_res = score_auto(mixed_lines)
    assert auto_res["datasets_detected"] == ["hdfs", "openstack", "apache", "linux"]
    assert len(auto_res["unknown_lines"]) == 1
    assert auto_res["unknown_lines"][0]["raw_line"].startswith("Hello evaluator")
    for rec in auto_res["unified_results"]:
        assert rec["dataset_name"] in ("hdfs", "openstack", "apache", "linux")
        assert rec["routing_confidence"] > 0.0
        assert rec["routing_reason"]
        assert "evidence" in rec


def test_non_log_sentence_and_empty_line_route_to_unknown() -> None:
    res = route_lines(["This is a completely random sentence with no log structure.", "", "   "])
    assert res[0].dataset == "unknown"
    assert res[0].confidence < load_router_config()["thresholds"]["min_confidence"]
    assert res[1].dataset == "unknown" and res[1].reason == "empty line"
    assert res[2].dataset == "unknown" and res[2].reason == "empty line"


def test_ambiguous_line_lowers_confidence_and_records_runner_up() -> None:
    # A clean Linux line vs an ambiguous line containing Linux header + HDFS block/component markers
    clean = "Jan 24 10:12:01 combo sshd(pam_unix)[9921]: authentication failure; rhost=218.188.2.4 user=root"
    ambig = "Jan 24 10:12:01 combo custom_app[123]: blk_-1234567890123456789 dfs.DataNode mod_jk error"
    r_clean, r_ambig = route_lines([clean, ambig])
    assert r_clean.dataset == "linux"
    assert r_ambig.runner_up is not None
    assert r_ambig.runner_up_confidence > 0.0
    assert r_ambig.confidence < r_clean.confidence


@pytest.mark.parametrize("ds", ["hdfs", "openstack", "apache", "linux"])
def test_auto_mode_produces_exact_same_scores_as_manual_mode(ds: str) -> None:
    lines = SAMPLE_FILES[ds].read_text(encoding="utf-8").splitlines()
    manual = score_raw_lines(ds, lines)
    auto = score_auto(lines)

    assert auto["datasets_detected"] == [ds]
    auto_units = auto["by_dataset"][ds]["units"]
    assert len(auto_units) == len(manual["units"])

    for au, mu in zip(auto_units, manual["units"]):
        assert au["unit_id"] == mu["unit_id"]
        assert au["anomaly_score"] == mu["anomaly_score"]
        assert au["risk_level"] == mu["risk_level"]
        assert au["flagged"] == mu["flagged"]


def test_linux_exploit_line_auto_and_display_fixes() -> None:
    line = "Jan 24 10:12:01 combo rpc.statd[1234]: gethostbyname error for ^X%8x%hn"
    auto = score_auto([line])
    assert auto["datasets_detected"] == ["linux"]
    u = auto["unified_results"][0]
    assert u["dataset_name"] == "linux"
    assert u["flagged"] is True
    assert u["risk_level"] == "critical"
    assert is_low_reliability_unit(u) is True

    # Deduplicated signals with clean exploit signature message (no "Observed=1.0 vs Baseline=43.86")
    sigs = deduplicated_fired_signals(u, "linux", unit_lines=auto["by_dataset"]["linux"]["parsed_lines"])
    names = [s["detector_name"] for s in sigs]
    assert len(names) == len(set(names))
    rule_sig = [s for s in sigs if s["detector_name"] == "rule_linux_auth_security"][0]
    assert "matched exploit signature" in rule_sig["detail"].lower()
    assert "43.86" not in rule_sig["detail"]


def test_cli_manual_dataset_overrides_router() -> None:
    # Passing a Linux line while forcing --dataset hdfs must respect manual override (not auto-route to linux)
    cmd = [
        sys.executable,
        str(PROJECT_ROOT / "score_input.py"),
        "--dataset",
        "hdfs",
        "--text",
        "Jan 24 10:12:01 combo rpc.statd[1234]: gethostbyname error for ^X%8x%hn",
        "--json",
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=True)
    data = json.loads(proc.stdout)
    assert data["dataset_name"] == "hdfs"
