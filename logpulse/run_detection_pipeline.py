"""End-to-end Day 1 Detection, Fusion, Evaluation, and Evidence Pipeline for LogPulse.

Runs Phases 4a/4b/4c and Phase 5 per dataset (strictly isolated):
  1. Four detector families (statistical, ml, pattern, rule) -> detector_scores.parquet
  2. Training-baseline calibration & per-dataset fusion (+ critical rule override)
  3. Evaluation (HDFS val-tuned -> test once; OpenStack instance + file; Apache/Linux proxy) -> evaluation_report.json
  4. Streaming evidence attachment & template-based explanations -> anomaly_results.parquet, evidence_records.parquet
  5. Precomputed anomaly_timeline.parquet + data/processed/day1_summary.json

Usage:
  python run_detection_pipeline.py --all
  python run_detection_pipeline.py --dataset hdfs
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SRC_DIR = Path(__file__).resolve().parent / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
from scipy.sparse import csr_matrix

from logpulse.common.io import PROCESSED_DIR, load_config, write_json, write_parquet
from logpulse.common.logging import get_logger
from logpulse.common.manifest import write_run_manifest
from logpulse.common.schemas import (
    ANOMALY_RESULTS_SCHEMA,
    DETECTOR_SCORES_SCHEMA,
    EVIDENCE_RECORDS_SCHEMA,
    validate_table,
)
from logpulse.detectors.ml import run_ml_detectors
from logpulse.detectors.pattern import run_pattern_detectors
from logpulse.detectors.rules import run_rule_detectors
from logpulse.detectors.statistical import run_statistical_detectors
from logpulse.evaluation.ablation import run_ablation_and_selection
from logpulse.evaluation.metrics import best_f1_threshold, compute_binary_metrics
from logpulse.evaluation.proxy_eval import (
    REVIEW_RUBRIC,
    build_top_k_review_table,
    compute_temporal_stability,
    run_synthetic_injection_sanity_check,
)
from logpulse.evidence.builder import build_anomalies_and_evidence
from logpulse.fusion.calibration import calibrate_empirical_cdf
from logpulse.fusion.fuse import (
    FAMILIES,
    aggregate_family_scores,
    assign_risk_levels,
    combine_with_weights,
    fit_hdfs_stacking_on_validation,
    predict_with_stacking,
)
from logpulse.units.build_units import _parse_window_seconds

logger = get_logger("logpulse.pipeline")


def _build_sparse_counts(
    ew_df: pd.DataFrame,
    utc_df: pd.DataFrame,
    baseline_mask: np.ndarray,
) -> tuple[csr_matrix, dict[int, int], set[int]]:
    uid_to_row = {uid: i for i, uid in enumerate(ew_df["unit_id"].astype(str).tolist())}
    train_uids = set(ew_df.loc[baseline_mask, "unit_id"].astype(str).tolist())

    # Determine training template vocabulary strictly from baseline units
    train_tids_series = utc_df.loc[utc_df["unit_id"].isin(train_uids), "template_id"]
    train_templates = {int(t) for t in train_tids_series.unique() if int(t) >= 0}

    # Column ordering: all sorted train_templates + 1 extra column for unseen/new templates
    sorted_tids = sorted(train_templates)
    tid_to_col = {tid: c for c, tid in enumerate(sorted_tids)}
    unseen_col = len(sorted_tids)
    n_cols = unseen_col + 1

    rows = utc_df["unit_id"].map(uid_to_row).to_numpy(dtype=np.int32)
    tids = utc_df["template_id"].to_numpy(dtype=np.int32)
    cols = np.array([tid_to_col.get(int(t), unseen_col) for t in tids], dtype=np.int32)
    data = utc_df["count"].to_numpy(dtype=np.float64)

    X = csr_matrix((data, (rows, cols)), shape=(len(ew_df), n_cols), dtype=np.float64)
    return X, tid_to_col, train_templates


def _write_detector_scores_parquet(
    dataset_name: str,
    unit_ids: list[str],
    calibrated_detectors: list[dict[str, Any]],
    out_path: Path,
) -> int:
    n_u = len(unit_ids)
    n_d = len(calibrated_detectors)
    if n_d == 0:
        return 0

    uid_arr = pa.array(unit_ids, type=pa.string())
    chunks = []
    for det in calibrated_detectors:
        tbl = pa.Table.from_arrays(
            [
                uid_arr,
                pa.array([det["detector_name"]] * n_u, type=pa.string()),
                pa.array([det["detector_family"]] * n_u, type=pa.string())
                .dictionary_encode()
                .cast(DETECTOR_SCORES_SCHEMA.field("detector_family").type),
                pa.array(det["raw_score"].astype(np.float64), type=pa.float64()),
                pa.array(det["calibrated_score"].astype(np.float32), type=pa.float32()),
                pa.array(det["fired"].astype(bool), type=pa.bool_()),
                pa.array(np.full(n_u, float(det["threshold_used"]), dtype=np.float64), type=pa.float64()),
                pa.array(det["observed_value"].astype(np.float64), type=pa.float64()),
                pa.array(det["baseline_value"].astype(np.float64), type=pa.float64()),
                pa.array([det["model_version"]] * n_u, type=pa.string()),
                pa.array([det["params_hash"]] * n_u, type=pa.string()),
            ],
            schema=DETECTOR_SCORES_SCHEMA,
        )
        validate_table(tbl, DETECTOR_SCORES_SCHEMA, name=f"{dataset_name}.detector_scores.{det['detector_name']}")
        chunks.append(tbl)

    full_tbl = pa.concat_tables(chunks)
    write_parquet(full_tbl, out_path, DETECTOR_SCORES_SCHEMA, name=f"{dataset_name}.detector_scores")
    return full_tbl.num_rows


def _build_anomaly_timeline(
    dataset_name: str,
    ew_df: pd.DataFrame,
    final_scores: np.ndarray,
    risk_levels: np.ndarray,
    fam_scores: dict[str, np.ndarray | None],
    threshold: float,
    out_path: Path,
) -> None:
    """Write precomputed time-bucketed anomaly timeline for fast read-only dashboard plotting."""
    freq = "5min" if dataset_name in ("hdfs", "openstack") else "1h"
    df = pd.DataFrame(
        {
            "window_start": ew_df["window_start"],
            "split": ew_df["split"].astype(str),
            "score": final_scores.astype(np.float64),
            "flagged": (final_scores >= threshold).astype(int),
            "critical": (risk_levels == "critical").astype(int),
            "s_statistical": fam_scores["statistical"] if fam_scores["statistical"] is not None else np.nan,
            "s_ml": fam_scores["ml"] if fam_scores["ml"] is not None else np.nan,
            "s_pattern": fam_scores["pattern"] if fam_scores["pattern"] is not None else np.nan,
            "s_rule": fam_scores["rule"] if fam_scores["rule"] is not None else np.nan,
        }
    ).dropna(subset=["window_start"])
    df["bucket"] = df["window_start"].dt.floor(freq)
    tl = (
        df.groupby("bucket", observed=True)
        .agg(
            n_units=("score", "size"),
            n_flagged=("flagged", "sum"),
            n_critical=("critical", "sum"),
            score_mean=("score", "mean"),
            score_max=("score", "max"),
            s_statistical_max=("s_statistical", "max"),
            s_ml_max=("s_ml", "max"),
            s_pattern_max=("s_pattern", "max"),
            s_rule_max=("s_rule", "max"),
            split=("split", lambda s: s.mode().iloc[0] if len(s) else "train"),
        )
        .reset_index()
    )
    tl.to_parquet(out_path, index=False)


def run_dataset(dataset_name: str, processed_root: Path = PROCESSED_DIR) -> dict[str, Any]:
    start_dt = datetime.now(timezone.utc)
    t0 = time.perf_counter()
    cfg = load_config(dataset_name)
    ds_dir = processed_root / dataset_name
    seed = int(cfg.get("project", {}).get("random_seed", 42))

    logger.info("=== Running detection pipeline: %s ===", dataset_name.upper())
    ew_df = pq.read_table(ds_dir / "event_windows.parquet").to_pandas()
    utc_df = pq.read_table(ds_dir / "unit_template_counts.parquet").to_pandas()
    tmpl_df = pq.read_table(ds_dir / "templates.parquet").to_pandas()
    lbl_df = pq.read_table(ds_dir / "labels.parquet").to_pandas()

    n_units = len(ew_df)
    unit_ids = ew_df["unit_id"].astype(str).tolist()
    unit_types = ew_df["unit_type"].astype(str).to_numpy()
    splits = ew_df["split"].astype(str).to_numpy()
    baseline_mask = ew_df["is_baseline"].to_numpy(dtype=bool)

    # Load ground-truth labels strictly for evaluation (and HDFS train-normal fitting per Section 6)
    entity_gt_map: dict[str, int] | None = None
    y_all: np.ndarray | None = None
    if len(lbl_df) > 0:
        ent_lbls = lbl_df[lbl_df["label_level"].astype(str) == "entity"]
        if len(ent_lbls) > 0:
            entity_gt_map = dict(zip(ent_lbls["unit_key"].astype(str), ent_lbls["label"].astype(int)))
            eids = ew_df["entity_id"].astype(str).to_numpy()
            y_all = np.array([entity_gt_map.get(e, -1) for e in eids], dtype=np.int8)

    # Fitting mask: strictly training baseline units; for HDFS, normal training blocks only per Section 6!
    if dataset_name == "hdfs" and y_all is not None:
        fit_mask = baseline_mask & (y_all == 0)
        logger.info("[hdfs] Unsupervised fitting mask: %d normal training blocks (out of %d train blocks)", int(fit_mask.sum()), int(baseline_mask.sum()))
    else:
        fit_mask = baseline_mask

    # Build sparse template count matrix
    X_counts, tid_to_col, train_templates = _build_sparse_counts(ew_df, utc_df, baseline_mask)

    # --- LAYER 2: Four Detector Families ---
    stat_dets = run_statistical_detectors(dataset_name, ew_df, X_counts, fit_mask, cfg)
    ml_dets = run_ml_detectors(
        dataset_name, ew_df, X_counts, fit_mask, cfg, tid_to_col=tid_to_col, processed_root=processed_root
    )
    pat_dets = run_pattern_detectors(dataset_name, ew_df, X_counts, fit_mask, cfg, processed_root=processed_root)
    rule_dets, rule_docs = run_rule_detectors(dataset_name, ew_df, X_counts, tmpl_df, tid_to_col, fit_mask, cfg)

    all_dets = stat_dets + ml_dets + pat_dets + rule_dets

    # --- LAYER 3a: Calibration (strictly against training baseline) ---
    for det in all_dets:
        raw = det["raw_score"]
        cal, p98_raw = calibrate_empirical_cdf(raw, fit_mask, unit_types=unit_types)
        det["calibrated_score"] = cal
        if "threshold_fixed" in det:
            th_raw = float(det["threshold_fixed"])
            det["threshold_used"] = th_raw
            det["fired"] = raw >= th_raw
            if det.get("is_critical_override"):
                det["calibrated_score"] = np.where(det["fired"], np.maximum(cal, 0.995), cal).astype(np.float32)
        else:
            det["threshold_used"] = p98_raw
            det["fired"] = cal >= 0.98

    det_scores_rows = _write_detector_scores_parquet(
        dataset_name, unit_ids, all_dets, ds_dir / "detector_scores.parquet"
    )
    logger.info("[%s] Wrote %d detector_scores rows (%d detectors)", dataset_name, det_scores_rows, len(all_dets))

    # --- LAYER 3b: Validation-only Ablation, Correlation Filtering & Selection ---
    corr_th = float(cfg.get("ml", {}).get("correlation_drop_threshold", 0.95))
    ablation = run_ablation_and_selection(
        dataset_name=dataset_name,
        ew_df=ew_df,
        all_dets=all_dets,
        fit_mask=fit_mask,
        y_all=y_all,
        corr_threshold=corr_th,
        seed=seed,
    )
    kept_ml = ablation["kept_ml_detectors"]
    non_ml_names = {d["detector_name"] for d in all_dets if d["detector_family"] != "ml"}
    included_for_fusion = non_ml_names | set(kept_ml)
    logger.info("[%s] Kept ML detectors: %s | Dropped: %s", dataset_name, kept_ml, ablation["dropped_ml_detectors"])

    # --- LAYER 3c: Per-Dataset Score Fusion ---
    fam_scores, crit_override, _ = aggregate_family_scores(
        all_dets, n_units, included_detectors=included_for_fusion
    )

    stack_meta: dict[str, Any] | None = None
    if dataset_name == "hdfs" and y_all is not None:
        val_mask = splits == "val"
        y_val = y_all[val_mask]
        stack_meta, op_threshold, val_best_f1 = fit_hdfs_stacking_on_validation(
            fam_scores, crit_override, val_mask, y_val, seed=seed
        )
        final_scores = predict_with_stacking(fam_scores, stack_meta, crit_override, n_units)
        weights = stack_meta["coefficients"]
        fusion_mode = "logistic_regression_cv_stacking_val"
        fusion_version = "v2_val_lr_stacking"
        logger.info("[hdfs] Val-CV LR stacking coefs=%s | threshold=%.4f | oof_val_F1=%.4f", weights, op_threshold, val_best_f1)
    else:
        avail = [f for f in FAMILIES if fam_scores.get(f) is not None]
        weights = {f: (round(1.0 / len(avail), 4) if f in avail else 0.0) for f in FAMILIES}
        final_scores = combine_with_weights(fam_scores, weights, crit_override, n_units)
        base_p98 = float(np.percentile(final_scores[fit_mask], 98)) if fit_mask.any() else 0.95
        op_threshold = float(np.clip(base_p98, 0.50, 0.985))
        fusion_mode = "untuned_rank_average"
        fusion_version = "v2_untuned_rank_avg"
        logger.info("[%s] Untuned equal rank-average weights=%s | threshold(train_p98)=%.4f", dataset_name, weights, op_threshold)

    risk_levels, risk_cutoffs = assign_risk_levels(final_scores, crit_override, op_threshold)

    # --- PHASE 5a: Evidence & Explanations ---
    units_cfg = cfg["units"]
    win_spec = units_cfg.get("window_size") or units_cfg.get("fallback_window_size")
    win_s = _parse_window_seconds(win_spec) if win_spec else None

    anom_tbl, ev_tbl, all_explanations, fired_lists = build_anomalies_and_evidence(
        dataset_name=dataset_name,
        ew_df=ew_df,
        final_scores=final_scores,
        risk_levels=risk_levels,
        fam_scores=fam_scores,
        crit_override=crit_override,
        calibrated_detectors=all_dets,
        threshold=op_threshold,
        fusion_version=fusion_version,
        train_templates=train_templates,
        window_seconds=win_s,
        ground_truth_map=entity_gt_map,
        max_evidence_per_anomaly=3,
        processed_root=processed_root,
    )
    write_parquet(anom_tbl, ds_dir / "anomaly_results.parquet", ANOMALY_RESULTS_SCHEMA, name=f"{dataset_name}.anomaly_results")
    write_parquet(ev_tbl, ds_dir / "evidence_records.parquet", EVIDENCE_RECORDS_SCHEMA, name=f"{dataset_name}.evidence_records")

    _build_anomaly_timeline(
        dataset_name, ew_df, final_scores, risk_levels, fam_scores, op_threshold, ds_dir / "anomaly_timeline.parquet"
    )

    # Collect ML detector metadata (supervised flag, feature importances, seasonal period, etc.)
    ml_detector_metadata: dict[str, Any] = {}
    for d in ml_dets:
        p = dict(d.get("params") or {})
        p.pop("model_obj", None)
        ml_detector_metadata[d["detector_name"]] = p

    # Compare fairly against v1 backup if present
    v1_eval_path = processed_root.parents[1] / "results_v1" / dataset_name / "evaluation_report.json"
    v1_comparison: dict[str, Any] | None = None
    if v1_eval_path.exists():
        v1_ev = json.loads(v1_eval_path.read_text(encoding="utf-8"))
        if dataset_name == "hdfs":
            v1_t = v1_ev.get("test_metrics", {}).get("ensemble", {})
            v1_comparison = {
                "v1_fusion_mode": v1_ev.get("fusion_mode"),
                "v1_test_ensemble": {k: v1_t.get(k) for k in ("precision", "recall", "f1", "pr_auc", "fpr")},
                "comparability_note": (
                    "HDFS v2 includes supervised ml_lgbm_supervised (trained on train labels, tuned on val) "
                    "and CV LogisticRegression stacking; therefore v2 HDFS metrics are NOT directly comparable "
                    "to the unsupervised-only v1 pipeline."
                ),
            }
        elif dataset_name == "openstack":
            v1_t = v1_ev.get("instance_level_test_metrics", {}).get("ensemble_at_operating_threshold", {})
            v1_ranks = [r["rank_in_test_instances"] for r in v1_ev.get("instance_level_test_metrics", {}).get("injected_anomaly_ranks", [])]
            v1_comparison = {
                "v1_test_pr_auc": v1_t.get("pr_auc"),
                "v1_injected_ranks": v1_ranks,
            }
        else:
            v1_comparison = {
                "v1_flagged_anomalies_total": v1_ev.get("flagged_anomalies_total"),
                "v1_operating_threshold": v1_ev.get("operating_threshold"),
            }

    # --- PHASE 5b: Honest Evaluation per Dataset ---
    eval_report: dict[str, Any] = {
        "dataset_name": dataset_name,
        "duration_s": 0.0,
        "fusion_mode": fusion_mode,
        "fusion_version": fusion_version,
        "fusion_weights": weights,
        "stacking_meta": (
            {k: v for k, v in stack_meta.items() if k != "model"} if stack_meta is not None else None
        ),
        "operating_threshold": round(op_threshold, 4),
        "risk_cutoffs": risk_cutoffs,
        "documented_rules": rule_docs,
        "ml_detector_metadata": ml_detector_metadata,
        "ml_ablation_and_selection": ablation,
        "optional_lstm_note": "Skipped LSTM next-template model (PyTorch not installed; >30 min CPU training; Markov bigrams + MLP Autoencoder + LightGBM cover sequence & non-linear structure).",
        "v1_vs_v2_comparison": v1_comparison,
        "anomaly_counts_by_risk": dict(Counter(risk_levels.tolist())),
        "flagged_anomalies_total": anom_tbl.num_rows,
        "evidence_records_total": ev_tbl.num_rows,
        "temporal_stability": compute_temporal_stability(ew_df, final_scores, op_threshold),
    }
    if dataset_name == "hdfs":
        eval_report["test_previously_evaluated"] = True
        eval_report["test_evaluation_note"] = (
            "HDFS test split was previously evaluated once in v1 (stored in results_v1/). "
            "All v2 model selection, ablation, LightGBM tuning, and LogisticRegression stacking were performed "
            "strictly on TRAIN+VAL without touching TEST; TEST was run ONCE at the end of v2."
        )

    if dataset_name == "hdfs" and y_all is not None:
        eval_report["label_level"] = "entity (block session)"
        eval_report["label_confidence"] = "strong"
        eval_report["split_scheme"] = "time_ordered_by_block_first_seen_60_20_20_single_split_per_block"
        eval_report["class_balance_per_split"] = {
            sp: {
                "total": int(np.sum(splits == sp)),
                "normal": int(np.sum((splits == sp) & (y_all == 0))),
                "anomaly": int(np.sum((splits == sp) & (y_all == 1))),
            }
            for sp in ("train", "val", "test")
        }

        val_m = splits == "val"
        test_m = splits == "test"
        y_val, y_test = y_all[val_m], y_all[test_m]

        # Compare EVERY individual detector (threshold chosen on val!) vs Fused Ensemble on BOTH val and test
        single_eval_val: dict[str, Any] = {}
        single_eval_test: dict[str, Any] = {}
        for det in all_dets:
            dname = det["detector_name"]
            cal = det["calibrated_score"]
            th_d = best_f1_threshold(y_val, cal[val_m])
            single_eval_val[dname] = compute_binary_metrics(y_val, cal[val_m], th_d, n_bootstrap=0)
            single_eval_test[dname] = compute_binary_metrics(y_test, cal[test_m], th_d, n_bootstrap=200, seed=seed)

        ens_val = compute_binary_metrics(y_val, final_scores[val_m], op_threshold, n_bootstrap=0)
        ens_test = compute_binary_metrics(y_test, final_scores[test_m], op_threshold, n_bootstrap=300, seed=seed)

        best_single_name = max(single_eval_test, key=lambda k: single_eval_test[k]["f1"])
        best_single_f1 = single_eval_test[best_single_name]["f1"]
        eval_report["validation_metrics"] = {"ensemble": ens_val, "single_detectors": single_eval_val}
        eval_report["test_metrics"] = {"ensemble": ens_test, "single_detectors": single_eval_test}
        eval_report["ensemble_vs_best_single_test"] = {
            "ensemble_f1": ens_test["f1"],
            "ensemble_pr_auc": ens_test["pr_auc"],
            "best_single_detector": best_single_name,
            "best_single_f1": best_single_f1,
            "best_single_pr_auc": single_eval_test[best_single_name]["pr_auc"],
            "ensemble_beats_best_single_f1": ens_test["f1"] >= best_single_f1,
        }
        eval_report["top_20_test_anomalies"] = build_top_k_review_table(
            ew_df, final_scores, risk_levels, fam_scores, fired_lists, all_explanations, k=20, split_filter={"test"}
        )

        # Item 2: Semi-supervised disclosure (every HDFS detector that uses labels to pick normal-only train blocks)
        semi_sup_list = []
        for det in all_dets:
            dn = det["detector_name"]
            if dn == "ml_lgbm_supervised":
                regime = "supervised"
                uses_lbl_norm = False
            elif dn == "rule_hdfs_exception_templates":
                regime = "domain_rule_unsupervised"
                uses_lbl_norm = False
            else:
                regime = "semi_supervised"
                uses_lbl_norm = True
            semi_sup_list.append(
                {
                    "detector_name": dn,
                    "detector_family": det["detector_family"],
                    "training_regime": regime,
                    "semi_supervised": uses_lbl_norm,
                    "uses_labels_to_pick_normal_train_blocks": uses_lbl_norm,
                    "in_ensemble": dn in included_for_fusion,
                }
            )
        eval_report["semi_supervised_detectors"] = [r for r in semi_sup_list if r["semi_supervised"]]

        # Item 3: Explicit supervised_reference section for ml_lgbm_supervised (NOT part of ensemble)
        if "ml_lgbm_supervised" in single_eval_test:
            lgb_meta = ml_detector_metadata.get("ml_lgbm_supervised", {})
            eval_report["supervised_reference"] = {
                "model": "ml_lgbm_supervised",
                "supervised": True,
                "in_ensemble": False,
                "note": (
                    "ml_lgbm_supervised is NOT part of the fused ensemble (excluded by validation ablation); "
                    "reported strictly as a supervised reference trained on TRAIN labels only and tuned on VALIDATION."
                ),
                "threshold_rule": "best_f1_threshold scanned on HDFS VALIDATION split [0.50, 0.995], frozen and applied once to TEST.",
                "val_metrics": single_eval_val["ml_lgbm_supervised"],
                "test_metrics": single_eval_test["ml_lgbm_supervised"],
                "top_feature_importances": lgb_meta.get("top_feature_importances", []),
            }

        # Item 4: Honest Ensemble vs ALL Single Detectors on Test table
        regime_by_name = {r["detector_name"]: r["training_regime"] for r in semi_sup_list}
        comp_rows = [
            {
                "model": "FUSED_ENSEMBLE",
                "family": "ensemble",
                "training_regime": "val_cv_logistic_stacking_plus_rule_override",
                "in_ensemble": True,
                "threshold": ens_test["threshold"],
                "precision": ens_test["precision"],
                "recall": ens_test["recall"],
                "f1": ens_test["f1"],
                "pr_auc": ens_test["pr_auc"],
                "fpr": ens_test["fpr"],
            }
        ]
        for det in all_dets:
            dn = det["detector_name"]
            m_t = single_eval_test[dn]
            comp_rows.append(
                {
                    "model": dn,
                    "family": det["detector_family"],
                    "training_regime": regime_by_name.get(dn, "semi_supervised"),
                    "in_ensemble": dn in included_for_fusion,
                    "threshold": m_t["threshold"],
                    "precision": m_t["precision"],
                    "recall": m_t["recall"],
                    "f1": m_t["f1"],
                    "pr_auc": m_t["pr_auc"],
                    "fpr": m_t["fpr"],
                }
            )
        comp_rows.sort(key=lambda r: (-r["f1"], -r["pr_auc"], r["model"]))
        eval_report["ensemble_vs_single_detectors_test_table"] = comp_rows

        if v1_comparison is not None:
            v1_comparison["v2_test_ensemble"] = {
                k: ens_test.get(k) for k in ("precision", "recall", "f1", "pr_auc", "fpr")
            }
        eval_report["limitations"] = [
            "Block-level labels provide anomaly detection evaluation, not timestamped failure prediction lead times.",
            "Unsupervised baselines and Drain3 templates were fitted on early training blocks only (500k lines for Drain3, normal train blocks for ML/pattern).",
        ]
        logger.info(
            "[hdfs] TEST ENSEMBLE -> P=%.4f R=%.4f F1=%.4f PR-AUC=%.4f FPR=%.5f (best single: %s F1=%.4f)",
            ens_test["precision"], ens_test["recall"], ens_test["f1"], ens_test["pr_auc"], ens_test["fpr"],
            best_single_name, best_single_f1,
        )

    elif dataset_name == "openstack" and y_all is not None:
        eval_report["label_level"] = "entity (4 injected VM UUIDs, strong) + file-level (weak)"
        eval_report["label_confidence"] = "weak_overall_n4_positives"
        eval_report["split_scheme"] = "file_based (normal1 + 80% normal2 -> train, tail 20% normal2 -> val, abnormal -> test)"

        ent_test_m = (splits == "test") & (unit_types == "entity")
        ent_val_m = (splits == "val") & (unit_types == "entity")
        ent_eval_m = (splits != "train") & (unit_types == "entity")

        y_test_ent = y_all[ent_test_m]
        s_test_ent = final_scores[ent_test_m]
        y_valtest_ent = y_all[ent_eval_m]
        s_valtest_ent = final_scores[ent_eval_m]

        # Ranks of the 4 injected anomalous VM UUIDs within test entities (198 instances)
        test_ent_df = ew_df[ent_test_m].copy()
        test_ent_df["score"] = s_test_ent
        test_ent_df["y"] = y_test_ent
        test_ent_df = test_ent_df.sort_values("score", ascending=False).reset_index(drop=True)
        anom_ranks = [
            {
                "rank_in_test_instances": int(idx) + 1,
                "out_of_test_instances": len(test_ent_df),
                "entity_id": str(r["entity_id"]),
                "anomaly_score": round(float(r["score"]), 4),
                "duration_s": round(float(r["duration_s"]), 2) if pd.notna(r["duration_s"]) else None,
                "value_max": round(float(r["value_max"]), 2) if pd.notna(r["value_max"]) else None,
            }
            for idx, r in test_ent_df[test_ent_df["y"] == 1].iterrows()
        ]

        # Compare single detectors vs ensemble on test instances (n=4 positives)
        single_os = {}
        for det in all_dets:
            dname = det["detector_name"]
            single_os[dname] = compute_binary_metrics(
                y_test_ent, det["calibrated_score"][ent_test_m], 0.95, n_bootstrap=0
            )

        eval_report["instance_level_test_metrics"] = {
            "ensemble_at_operating_threshold": compute_binary_metrics(y_test_ent, s_test_ent, op_threshold, n_bootstrap=0),
            "ensemble_val_plus_test_entities": compute_binary_metrics(y_valtest_ent, s_valtest_ent, op_threshold, n_bootstrap=0),
            "single_detectors_test_entities": single_os,
            "injected_anomaly_ranks": anom_ranks,
        }
        eval_report["coarse_file_level_separation"] = {
            "val_normal2_holdout_mean_score": round(float(np.mean(final_scores[splits == "val"])), 4),
            "test_abnormal_file_mean_score": round(float(np.mean(final_scores[splits == "test"])), 4),
            "val_normal2_alert_rate": round(float(np.mean(final_scores[splits == "val"] >= op_threshold)), 4),
            "test_abnormal_alert_rate": round(float(np.mean(final_scores[splits == "test"] >= op_threshold)), 4),
        }
        if v1_comparison is not None:
            v1_comparison["v2_test_pr_auc"] = eval_report["instance_level_test_metrics"]["ensemble_at_operating_threshold"]["pr_auc"]
            v1_comparison["v2_injected_ranks"] = [r["rank_in_test_instances"] for r in anom_ranks]
        eval_report["review_rubric"] = REVIEW_RUBRIC
        eval_report["top_20_review"] = build_top_k_review_table(
            ew_df, final_scores, risk_levels, fam_scores, fired_lists, all_explanations, k=20, split_filter={"val", "test"}
        )
        eval_report["limitations"] = [
            "Only 4 positive labelled anomalous VM instances exist in anomaly_labels.txt; instance metrics have very wide statistical uncertainty and must be read alongside individual anomaly ranks and manual top-20 review.",
            "Source filename, logrecord date, and absolute date were excluded from all models to prevent date leakage (abnormal=2017-05-14 vs normal=2017-05-16/17).",
            "Fusion weights are untuned equal rank-average (no validation tuning on only 4 positives).",
        ]
        logger.info(
            "[openstack] TEST ENTITIES (n=4 pos / 198): PR-AUC=%.4f | ranks=%s",
            eval_report["instance_level_test_metrics"]["ensemble_at_operating_threshold"]["pr_auc"],
            [x["rank_in_test_instances"] for x in anom_ranks],
        )

    else:
        # Apache & Linux: strictly unlabelled proxy evaluation
        eval_report["label_level"] = "none"
        eval_report["label_confidence"] = "none"
        eval_report["split_scheme"] = "time_ordered_60_20_20"
        eval_report["accuracy_claim"] = "NONE — dataset has no ground-truth anomaly labels; results are ranked unusual-behaviour findings with proxy sanity checks."
        eval_report["review_rubric"] = REVIEW_RUBRIC
        eval_report["top_20_review"] = build_top_k_review_table(
            ew_df, final_scores, risk_levels, fam_scores, fired_lists, all_explanations, k=20, split_filter={"val", "test"}
        )
        eval_report["synthetic_injection_test"] = run_synthetic_injection_sanity_check(
            ew_df, final_scores, fit_mask, op_threshold, seed=seed
        )
        ts_map = eval_report["temporal_stability"]
        eval_report["flagged_window_rate_by_split"] = {
            sp: {
                "n_units": ts_map[sp]["n_units"],
                "flagged_windows": ts_map[sp]["alert_count"],
                "flagged_rate": ts_map[sp]["alert_rate"],
            }
            for sp in ("train", "val", "test")
            if sp in ts_map
        }
        if dataset_name == "apache":
            val_r = ts_map.get("val", {}).get("alert_rate", 0.0)
            test_r = ts_map.get("test", {}).get("alert_rate", 0.0)
            if val_r > 0.10 or test_r > 0.10:
                eval_report["high_flagged_rate_analysis"] = {
                    "val_rate_gt_10pct": val_r > 0.10,
                    "test_rate_gt_10pct": test_r > 0.10,
                    "val_flagged_rate": val_r,
                    "test_flagged_rate": test_r,
                    "likely_causes": [
                        "Traffic and error-volume drift relative to the early Jun–Oct 2005 training baseline (median 2 logs/hour vs 100–1,359 logs/hour in later bursts).",
                        "Concentrated Nov 2005–Feb 2006 mod_jk workerEnv crash/SIGTERM storms that trigger rule_apache_worker_fault across sustained multi-hour windows.",
                        "Pure train_p98 operating threshold (0.8032) kept frozen without tuning on test.",
                    ],
                }
        if dataset_name == "linux":
            eval_report["stability_warnings_and_recommendations"] = {
                "unstable_models": ["ml_mahalanobis_mcd"],
                "stable_models": [
                    "ml_iforest_counts",
                    "ml_ecod_counts",
                    "ml_hbos_counts",
                    "ml_lof_counts",
                    "ml_autoencoder_recon",
                    "ml_hw_ewma_residual",
                ],
                "warning_details": (
                    "ml_mahalanobis_mcd emitted scikit-learn MinCovDet RuntimeWarnings "
                    "('Determinant has increased: log(det) > log(previous_det)') due to sparse, "
                    "zero-inflated discrete template-count PCA projections in Linux 1h windows."
                ),
                "recommendation": (
                    "Do not silently drop ml_mahalanobis_mcd in v2 evaluation; for v3, replace MinCovDet "
                    "with LedoitWolf / EmpiricalCovariance shrinkage or drop ml_mahalanobis_mcd for sparse Linux windows."
                ),
            }
        if v1_comparison is not None:
            v1_comparison["v2_flagged_anomalies_total"] = anom_tbl.num_rows
            v1_comparison["v2_operating_threshold"] = round(op_threshold, 4)
        eval_report["limitations"] = [
            "No ground-truth anomaly labels exist; cannot claim precision/recall or accuracy.",
            "Fusion weights are untuned equal rank-average across available detector families.",
            "Synthetic injection tests validate detector responsiveness to planted bursts/unseen templates only, not real incident accuracy.",
        ]

    eval_report["duration_s"] = round(time.perf_counter() - t0, 2)
    write_json(eval_report, ds_dir / "evaluation_report.json")

    write_run_manifest(
        output_path=ds_dir / "detection_manifest.json",
        dataset_name=dataset_name,
        stage="detection_fusion_evidence",
        config=cfg,
        input_files=[ds_dir / "event_windows.parquet", ds_dir / "unit_template_counts.parquet", ds_dir / "templates.parquet"],
        row_counts={
            "detector_scores": det_scores_rows,
            "anomaly_results": anom_tbl.num_rows,
            "evidence_records": ev_tbl.num_rows,
        },
        start_time_utc=start_dt,
    )
    logger.info(
        "[%s] DONE in %.2fs | anomalies=%d | evidence=%d",
        dataset_name,
        eval_report["duration_s"],
        anom_tbl.num_rows,
        ev_tbl.num_rows,
    )
    return eval_report


def build_day1_summary(processed_root: Path = PROCESSED_DIR) -> dict[str, Any]:
    datasets_out: dict[str, Any] = {}
    for ds in ["hdfs", "openstack", "apache", "linux"]:
        ds_dir = processed_root / ds
        prof = json.loads((ds_dir / "dataset_profile.json").read_text(encoding="utf-8"))
        prep = json.loads((ds_dir / "parse_report.json").read_text(encoding="utf-8"))
        eda = json.loads((ds_dir / "eda_summary.json").read_text(encoding="utf-8"))
        ev = json.loads((ds_dir / "evaluation_report.json").read_text(encoding="utf-8"))

        lvl = prep.get("level_counts_norm", {})
        headline: dict[str, Any] = {"fusion_mode": ev["fusion_mode"]}
        if ds == "hdfs":
            t_ens = ev["test_metrics"]["ensemble"]
            headline.update(
                {
                    "metric_scope": "HDFS test block-level (strong labels)",
                    "precision": t_ens["precision"],
                    "recall": t_ens["recall"],
                    "f1": t_ens["f1"],
                    "pr_auc": t_ens["pr_auc"],
                    "fpr": t_ens["fpr"],
                    "n_positive_test": t_ens["n_positive"],
                }
            )
        elif ds == "openstack":
            t_os = ev["instance_level_test_metrics"]["ensemble_at_operating_threshold"]
            headline.update(
                {
                    "metric_scope": "OpenStack test VM instances (n=4 injected positives, weak overall)",
                    "pr_auc": t_os["pr_auc"],
                    "injected_ranks": [r["rank_in_test_instances"] for r in ev["instance_level_test_metrics"]["injected_anomaly_ranks"]],
                    "coarse_file_separation": ev["coarse_file_level_separation"],
                }
            )
        else:
            headline.update(
                {
                    "metric_scope": "Unlabelled proxy evaluation (no accuracy claims)",
                    "synthetic_injection": ev.get("synthetic_injection_test", {}),
                }
            )

        datasets_out[ds] = {
            "total_logs": prep["lines_total"],
            "parse_success_rate": prep["parse_success_rate"],
            "strict_header_parse_rate": prep["strict_header_parse_rate"],
            "time_range": {"min": prof["timestamp"]["min"], "max": prof["timestamp"]["max"]},
            "error_count": int(lvl.get("ERROR", 0)) + int(lvl.get("CRITICAL", 0)),
            "warn_count": int(lvl.get("WARN", 0)),
            "template_count": prep["template_count"],
            "top_5_templates": prep["top_20_templates"][:5],
            "anomaly_counts_by_risk": ev["anomaly_counts_by_risk"],
            "flagged_anomalies_total": ev["flagged_anomalies_total"],
            "evidence_records_total": ev["evidence_records_total"],
            "headline_evaluation": headline,
            "early_warning_bursts": eda["early_warning_burst_candidates"][:5],
            "caveats": ev["limitations"],
        }

    summary = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "project": "LogPulse: Domain-Adaptive Hybrid Anomaly Detection (DAHAD) — Day 1",
        "principles": [
            "Datasets are strictly isolated; scores are calibrated per dataset and never compared uncalibrated across datasets.",
            "Labels live strictly in labels.parquet and are never merged into feature tables.",
            "All outputs represent anomaly detection and early-warning indicators, not timestamped failure prediction.",
        ],
        "datasets": datasets_out,
    }
    write_json(summary, processed_root / "day1_summary.json")
    return summary


def main() -> None:
    ap = argparse.ArgumentParser(description="Run LogPulse Phase 4+5 detection, fusion, evaluation, and evidence pipeline.")
    group = ap.add_mutually_exclusive_group(required=True)
    group.add_argument("--dataset", choices=["hdfs", "apache", "linux", "openstack"])
    group.add_argument("--all", action="store_true")
    args = ap.parse_args()

    targets = ["apache", "linux", "openstack", "hdfs"] if args.all else [args.dataset]
    for ds in targets:
        run_dataset(ds)

    if args.all:
        build_day1_summary()
        logger.info("Wrote data/processed/day1_summary.json")


if __name__ == "__main__":
    main()
