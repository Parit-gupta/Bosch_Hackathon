"""Task 5 tests for upgraded ML detectors, supervised boundary, schema stability, and v2 bundles."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pyarrow.compute as pc
import pyarrow.parquet as pq
import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = PROJECT_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from logpulse.common.io import PROCESSED_DIR
from logpulse.common.schemas import DETECTOR_SCORES_SCHEMA, validate_table
from logpulse.inference.auto import score_auto
from logpulse.inference.bundle import score_raw_lines

DATASETS = ["apache", "linux", "openstack", "hdfs"]
SAMPLES_DIR = PROJECT_ROOT / "samples"


@pytest.mark.parametrize("ds", DATASETS)
def test_no_label_columns_in_feature_tables(ds: str) -> None:
    ds_dir = PROCESSED_DIR / ds
    ew = pq.read_schema(ds_dir / "event_windows.parquet")
    utc = pq.read_schema(ds_dir / "unit_template_counts.parquet")
    forbidden = {"label", "ground_truth", "anomaly_label", "y"}
    assert forbidden.isdisjoint(set(ew.names))
    assert forbidden.isdisjoint(set(utc.names))


@pytest.mark.parametrize("ds", DATASETS)
def test_detector_scores_schema_and_scores_in_0_1(ds: str) -> None:
    ds_dir = PROCESSED_DIR / ds
    det = pq.read_table(ds_dir / "detector_scores.parquet")
    validate_table(det, DETECTOR_SCORES_SCHEMA, name=f"{ds}.detector_scores")

    cmin = pc.min(det.column("calibrated_score")).as_py()
    cmax = pc.max(det.column("calibrated_score")).as_py()
    assert 0.0 <= cmin <= cmax <= 1.0

    anom = pq.read_table(ds_dir / "anomaly_results.parquet", columns=["anomaly_score"])
    amin = pc.min(anom.column("anomaly_score")).as_py()
    amax = pc.max(anom.column("anomaly_score")).as_py()
    assert 0.0 <= amin <= amax <= 1.0


def test_hdfs_supervised_flag_and_train_only_fit() -> None:
    ev = json.loads((PROCESSED_DIR / "hdfs" / "evaluation_report.json").read_text(encoding="utf-8"))
    assert ev.get("test_previously_evaluated") is True
    assert "v1_vs_v2_comparison" in ev and ev["v1_vs_v2_comparison"] is not None

    meta = ev["ml_detector_metadata"]
    assert meta["ml_lgbm_supervised"]["supervised"] is True
    assert meta["ml_lgbm_supervised"]["fit_split"] == "train_only"
    assert meta["ml_lgbm_supervised"]["smote_used"] is False
    assert len(meta["ml_lgbm_supervised"]["top_feature_importances"]) >= 5

    # Other datasets must remain strictly unsupervised
    for ds in ("openstack", "apache", "linux"):
        ev_other = json.loads((PROCESSED_DIR / ds / "evaluation_report.json").read_text(encoding="utf-8"))
        for dname, dmeta in ev_other["ml_detector_metadata"].items():
            assert dmeta.get("supervised") is False, f"{ds}.{dname} must not be supervised"


def test_patch_requirements_present_across_reports() -> None:
    # 1. OpenStack uses validation-only selection and records descriptive test outcomes separately
    os_ev = json.loads((PROCESSED_DIR / "openstack" / "evaluation_report.json").read_text(encoding="utf-8"))
    os_ab = os_ev["ml_ablation_and_selection"]
    assert "validation_only" in os_ab["selection_split"]
    desc = os_ab["descriptive_test_outcomes_NOT_used_for_selection"]
    assert "injected_ranks_per_model" in desc
    assert "ml_family_alone_ranks" in desc and "fused_ensemble_ranks" in desc

    # 2, 3, 4. HDFS semi-supervised list, supervised_reference, and ensemble_vs_single_detectors_test_table
    hdfs_ev = json.loads((PROCESSED_DIR / "hdfs" / "evaluation_report.json").read_text(encoding="utf-8"))
    assert len(hdfs_ev["semi_supervised_detectors"]) >= 10
    assert all(r["semi_supervised"] is True for r in hdfs_ev["semi_supervised_detectors"])
    sup_ref = hdfs_ev["supervised_reference"]
    assert sup_ref["model"] == "ml_lgbm_supervised" and sup_ref["in_ensemble"] is False
    assert "val_metrics" in sup_ref and "test_metrics" in sup_ref
    comp = hdfs_ev["ensemble_vs_single_detectors_test_table"]
    assert any(r["model"] == "FUSED_ENSEMBLE" for r in comp)
    assert any(r["model"] == "ml_lgbm_supervised" and not r["in_ensemble"] for r in comp)

    # 5. Apache split flagged-window rates + >10% analysis
    ap_ev = json.loads((PROCESSED_DIR / "apache" / "evaluation_report.json").read_text(encoding="utf-8"))
    assert set(ap_ev["flagged_window_rate_by_split"].keys()) == {"train", "val", "test"}
    assert "high_flagged_rate_analysis" in ap_ev

    # 6. Linux stability warnings and recommendations (none silently dropped)
    lx_ev = json.loads((PROCESSED_DIR / "linux" / "evaluation_report.json").read_text(encoding="utf-8"))
    st = lx_ev["stability_warnings_and_recommendations"]
    assert "ml_mahalanobis_mcd" in st["unstable_models"]
    assert len(st["stable_models"]) == 6


@pytest.mark.parametrize("ds", DATASETS)
def test_v2_bundles_load_and_score_sample_files_in_0_1(ds: str) -> None:
    sample_path = SAMPLES_DIR / f"{ds}_demo.log"
    lines = sample_path.read_text(encoding="utf-8").splitlines()
    res = score_raw_lines(ds, lines)
    assert len(res["units"]) >= 1
    for u in res["units"]:
        assert 0.0 <= u["anomaly_score"] <= 1.0
        for v in u["family_scores"].values():
            if v is not None:
                assert 0.0 <= v <= 1.0

    auto_res = score_auto(lines)
    assert auto_res["datasets_detected"] == [ds]
    for au, mu in zip(auto_res["by_dataset"][ds]["units"], res["units"]):
        assert au["anomaly_score"] == mu["anomaly_score"]
        assert au["risk_level"] == mu["risk_level"]
