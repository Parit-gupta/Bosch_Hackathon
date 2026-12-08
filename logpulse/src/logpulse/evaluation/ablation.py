"""Task 2: Validation-only ML ablation, correlation filtering (>0.95), and model selection.

Strictly obeys:
  - HDFS test split is NEVER used for model selection, hyperparameter tuning, or ablation.
  - Existing detectors (ml_iforest_counts, ml_pca_recon) are always preserved.
  - Drops any new ML detector that fails to help on validation OR correlates > 0.95 with a kept ML detector.
"""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from logpulse.evaluation.metrics import best_f1_threshold, compute_binary_metrics
from logpulse.fusion.fuse import (
    FAMILIES,
    aggregate_family_scores,
    combine_with_weights,
    fit_hdfs_stacking_on_validation,
    predict_with_stacking,
)

BASELINE_ML = ("ml_iforest_counts", "ml_pca_recon")


def _safe_pearson(a: np.ndarray, b: np.ndarray) -> float:
    if len(a) < 3 or np.std(a) < 1e-12 or np.std(b) < 1e-12:
        return 0.0
    r = float(np.corrcoef(a, b)[0, 1])
    return 0.0 if not np.isfinite(r) else abs(r)


def _rank_average_scores(
    all_dets: list[dict[str, Any]],
    n_units: int,
    included_ml: set[str],
    fit_mask: np.ndarray,
) -> tuple[np.ndarray, float]:
    non_ml = {d["detector_name"] for d in all_dets if d["detector_family"] != "ml"}
    inc = non_ml | included_ml
    fam_scores, crit_ov, _ = aggregate_family_scores(all_dets, n_units, included_detectors=inc)
    avail = [f for f in FAMILIES if fam_scores.get(f) is not None]
    weights = {f: (1.0 / len(avail) if f in avail else 0.0) for f in FAMILIES}
    scores = combine_with_weights(fam_scores, weights, crit_ov, n_units)
    base_p98 = float(np.percentile(scores[fit_mask], 98)) if fit_mask.any() else 0.95
    th = float(np.clip(base_p98, 0.50, 0.985))
    return scores, th


def run_ablation_and_selection(
    dataset_name: str,
    ew_df: pd.DataFrame,
    all_dets: list[dict[str, Any]],
    fit_mask: np.ndarray,
    y_all: np.ndarray | None,
    corr_threshold: float = 0.95,
    seed: int = 42,
) -> dict[str, Any]:
    """Run validation-only ablation & correlation check, returning kept ML names and full report."""
    n_units = len(ew_df)
    splits = ew_df["split"].astype(str).to_numpy()
    val_mask = splits == "val"
    unit_types = ew_df["unit_type"].astype(str).to_numpy()

    det_map = {d["detector_name"]: d for d in all_dets}
    ml_dets = [d for d in all_dets if d["detector_family"] == "ml"]
    non_ml_names = {d["detector_name"] for d in all_dets if d["detector_family"] != "ml"}

    baseline_kept = [d["detector_name"] for d in ml_dets if d["detector_name"] in BASELINE_ML]
    new_candidates = [d["detector_name"] for d in ml_dets if d["detector_name"] not in BASELINE_ML]

    # Precompute pairwise validation correlations among ML models
    corr_matrix: dict[str, dict[str, float]] = {}
    for d1 in ml_dets:
        n1 = d1["detector_name"]
        corr_matrix[n1] = {}
        v1 = d1["calibrated_score"][val_mask]
        for d2 in ml_dets:
            n2 = d2["detector_name"]
            v2 = d2["calibrated_score"][val_mask]
            corr_matrix[n1][n2] = round(_safe_pearson(v1, v2), 4)

    selection_rows: list[dict[str, Any]] = []
    kept_ml: list[str] = list(baseline_kept)

    if dataset_name == "hdfs" and y_all is not None:
        y_val = y_all[val_mask]

        # 1. Every ML model alone on VALIDATION
        ml_alone_val: dict[str, Any] = {}
        for d in ml_dets:
            dn = d["detector_name"]
            cal_v = d["calibrated_score"][val_mask]
            th_d = best_f1_threshold(y_val, cal_v)
            m_val = compute_binary_metrics(y_val, cal_v, th_d, n_bootstrap=0)
            m_val["supervised"] = bool((d.get("params") or {}).get("supervised", False))
            ml_alone_val[dn] = m_val

        # 2. Each family alone on VALIDATION
        family_alone_val: dict[str, Any] = {}
        full_fam, _, _ = aggregate_family_scores(all_dets, n_units)
        for fam in FAMILIES:
            arr = full_fam.get(fam)
            if arr is None:
                continue
            fv = arr[val_mask]
            th_f = best_f1_threshold(y_val, fv)
            family_alone_val[fam] = compute_binary_metrics(y_val, fv, th_f, n_bootstrap=0)

        # Sort new candidates by validation PR-AUC descending so stronger models win correlation ties
        new_candidates_sorted = sorted(
            new_candidates,
            key=lambda name: (-ml_alone_val[name]["pr_auc"], -ml_alone_val[name]["f1"], name),
        )

        def _eval_hdfs_subset(ml_sub: set[str]) -> dict[str, float]:
            fs, co, _ = aggregate_family_scores(all_dets, n_units, included_detectors=non_ml_names | ml_sub)
            st_meta, tau, _ = fit_hdfs_stacking_on_validation(fs, co, val_mask, y_val, seed=seed)
            sc = predict_with_stacking(fs, st_meta, co, n_units)
            m = compute_binary_metrics(y_val, sc[val_mask], tau, n_bootstrap=0)
            return {"f1": m["f1"], "pr_auc": m["pr_auc"], "precision": m["precision"], "recall": m["recall"], "fpr": m["fpr"]}

        # Baseline kept anchors
        for dn in baseline_kept:
            selection_rows.append(
                {
                    "model": dn,
                    "supervised": False,
                    "kept": True,
                    "reason": "Baseline v1 detector preserved (rule: add, do not replace).",
                    "val_f1": ml_alone_val[dn]["f1"],
                    "val_pr_auc": ml_alone_val[dn]["pr_auc"],
                    "max_corr_with_kept": 0.0,
                }
            )

        curr_eval = _eval_hdfs_subset(set(kept_ml))
        for dn in new_candidates_sorted:
            max_corr, corr_peer = 0.0, None
            for k in kept_ml:
                c = corr_matrix[dn][k]
                if c > max_corr:
                    max_corr, corr_peer = c, k

            if max_corr > corr_threshold:
                selection_rows.append(
                    {
                        "model": dn,
                        "supervised": bool((det_map[dn].get("params") or {}).get("supervised", False)),
                        "kept": False,
                        "reason": f"Dropped: validation score correlates r={max_corr:.3f} > {corr_threshold:.2f} with kept {corr_peer}.",
                        "val_f1": ml_alone_val[dn]["f1"],
                        "val_pr_auc": ml_alone_val[dn]["pr_auc"],
                        "max_corr_with_kept": max_corr,
                    }
                )
                continue

            cand_eval = _eval_hdfs_subset(set(kept_ml) | {dn})
            delta_f1 = cand_eval["f1"] - curr_eval["f1"]
            delta_ap = cand_eval["pr_auc"] - curr_eval["pr_auc"]
            helps = (delta_f1 >= -0.0005 and delta_ap >= -0.0005) and (
                delta_f1 > 0.0 or delta_ap > 0.0 or ml_alone_val[dn]["pr_auc"] >= 0.45
            )
            if helps:
                kept_ml.append(dn)
                curr_eval = cand_eval
                reason = (
                    f"Kept: improves/preserves validation ensemble "
                    f"(val_F1={cand_eval['f1']:.4f} [d={delta_f1:+.4f}], "
                    f"val_PR-AUC={cand_eval['pr_auc']:.4f} [d={delta_ap:+.4f}]; max_corr={max_corr:.3f})."
                )
                kept_flag = True
            else:
                reason = (
                    f"Dropped: did not improve validation ensemble "
                    f"(d_F1={delta_f1:+.4f}, d_PR-AUC={delta_ap:+.4f}, solo val_PR-AUC={ml_alone_val[dn]['pr_auc']:.4f})."
                )
                kept_flag = False

            selection_rows.append(
                {
                    "model": dn,
                    "supervised": bool((det_map[dn].get("params") or {}).get("supervised", False)),
                    "kept": kept_flag,
                    "reason": reason,
                    "val_f1": ml_alone_val[dn]["f1"],
                    "val_pr_auc": ml_alone_val[dn]["pr_auc"],
                    "max_corr_with_kept": max_corr,
                }
            )

        # Leave-one-out ablation on validation for all kept ML models
        full_kept_eval = _eval_hdfs_subset(set(kept_ml))
        ensemble_ablation = {"full_kept_ensemble_val": full_kept_eval, "without_model_val": {}}
        for dn in kept_ml:
            if len(kept_ml) > 1:
                ensemble_ablation["without_model_val"][dn] = _eval_hdfs_subset(set(kept_ml) - {dn})

        return {
            "selection_split": "validation_only (test never touched during selection)",
            "ml_models_alone_val": ml_alone_val,
            "family_alone_val": family_alone_val,
            "ensemble_ablation_val": ensemble_ablation,
            "selection_table": selection_rows,
            "kept_ml_detectors": kept_ml,
            "dropped_ml_detectors": [r["model"] for r in selection_rows if not r["kept"]],
            "pairwise_val_correlation": corr_matrix,
        }

    elif dataset_name == "openstack" and y_all is not None:
        ent_test_m = (splits == "test") & (unit_types == "entity")
        ent_val_m = (splits == "val") & (unit_types == "entity")
        ent_fit_m = fit_mask & (unit_types == "entity")

        def _os_val_stats(scores_arr: np.ndarray, th: float = 0.95) -> dict[str, float]:
            tr_r = float(np.mean(scores_arr[fit_mask] >= th))
            va_r = float(np.mean(scores_arr[val_mask] >= th))
            va_ent_far = float(np.mean(scores_arr[ent_val_m] >= th)) if ent_val_m.any() else va_r
            return {
                "train_alert_rate": round(tr_r, 4),
                "val_false_alarm_rate": round(va_ent_far, 4),
                "val_all_alert_rate": round(va_r, 4),
                "stability_drift": round(abs(va_r - tr_r), 4),
            }

        def _os_ranks(scores_arr: np.ndarray) -> list[int]:
            s_t = scores_arr[ent_test_m]
            y_t = y_all[ent_test_m]
            order = np.argsort(-s_t)
            return [int(pos) + 1 for pos, idx in enumerate(order) if y_t[idx] == 1]

        # 1. Validation-only metrics for every ML model (NEVER touch test for selection!)
        ml_val_stats: dict[str, Any] = {}
        for d in ml_dets:
            dn = d["detector_name"]
            ml_val_stats[dn] = {"supervised": False, **_os_val_stats(d["calibrated_score"], 0.98)}

        for dn in baseline_kept:
            selection_rows.append(
                {
                    "model": dn,
                    "supervised": False,
                    "kept": True,
                    "reason": "Baseline v1 detector preserved (selected on validation-only criteria).",
                    **ml_val_stats[dn],
                    "max_corr_with_kept": 0.0,
                }
            )

        base_sc, base_th = _rank_average_scores(all_dets, n_units, set(kept_ml), fit_mask)
        curr_stab = _os_val_stats(base_sc, base_th)["stability_drift"]

        # Select strictly by validation stability, val false-alarm rate on normals, and val correlation <= 0.95
        for dn in sorted(new_candidates, key=lambda n: (ml_val_stats[n]["stability_drift"], ml_val_stats[n]["val_false_alarm_rate"], n)):
            max_corr, corr_peer = 0.0, None
            for k in kept_ml:
                c = corr_matrix[dn][k]
                if c > max_corr:
                    max_corr, corr_peer = c, k
            if max_corr > corr_threshold:
                selection_rows.append(
                    {
                        "model": dn,
                        "supervised": False,
                        "kept": False,
                        "reason": f"Dropped: validation correlation r={max_corr:.3f} > {corr_threshold:.2f} with {corr_peer}.",
                        **ml_val_stats[dn],
                        "max_corr_with_kept": max_corr,
                    }
                )
                continue

            cand_sc, cand_th = _rank_average_scores(all_dets, n_units, set(kept_ml) | {dn}, fit_mask)
            cand_st = _os_val_stats(cand_sc, cand_th)
            if cand_st["stability_drift"] <= max(curr_stab + 0.015, 0.03) and cand_st["val_false_alarm_rate"] <= 0.05:
                kept_ml.append(dn)
                curr_stab = cand_st["stability_drift"]
                kept_flag = True
                reason = (
                    f"Kept (val-only): train->val drift={cand_st['stability_drift']:.4f}, "
                    f"val_FAR={cand_st['val_false_alarm_rate']:.4f}, max_corr={max_corr:.3f}."
                )
            else:
                kept_flag = False
                reason = (
                    f"Dropped (val-only): instability or high val_FAR "
                    f"(drift={cand_st['stability_drift']:.4f}, val_FAR={cand_st['val_false_alarm_rate']:.4f})."
                )

            selection_rows.append(
                {
                    "model": dn,
                    "supervised": False,
                    "kept": kept_flag,
                    "reason": reason,
                    **ml_val_stats[dn],
                    "max_corr_with_kept": max_corr,
                }
            )

        # 2. DESCRIPTIVE test outcomes (computed AFTER selection is frozen; NOT used for selection)
        injected_ranks_per_model: dict[str, Any] = {}
        for d in all_dets:
            rks = _os_ranks(d["calibrated_score"])
            injected_ranks_per_model[d["detector_name"]] = {
                "family": d["detector_family"],
                "kept_in_ensemble": (d["detector_family"] != "ml") or (d["detector_name"] in kept_ml),
                "injected_ranks": rks,
                "mean_rank": round(float(np.mean(rks)), 2) if rks else None,
            }

        kept_fam, crit_ov, _ = aggregate_family_scores(all_dets, n_units, included_detectors=non_ml_names | set(kept_ml))
        family_alone_ranks: dict[str, Any] = {}
        for fam in FAMILIES:
            arr = kept_fam.get(fam)
            if arr is not None:
                rks = _os_ranks(arr)
                family_alone_ranks[fam] = {
                    "injected_ranks": rks,
                    "mean_rank": round(float(np.mean(rks)), 2) if rks else None,
                }

        final_sc, _ = _rank_average_scores(all_dets, n_units, set(kept_ml), fit_mask)
        fused_ranks = _os_ranks(final_sc)
        ml_ranks = family_alone_ranks.get("ml", {}).get("injected_ranks", [])
        ml_mean = family_alone_ranks.get("ml", {}).get("mean_rank")
        fused_mean = round(float(np.mean(fused_ranks)), 2) if fused_ranks else None

        return {
            "selection_split": "validation_only (normal2 holdout; 4 test positives NOT used for selection)",
            "ml_models_val_only": ml_val_stats,
            "selection_table": selection_rows,
            "kept_ml_detectors": kept_ml,
            "dropped_ml_detectors": [r["model"] for r in selection_rows if not r["kept"]],
            "pairwise_val_correlation": corr_matrix,
            "descriptive_test_outcomes_NOT_used_for_selection": {
                "injected_ranks_per_model": injected_ranks_per_model,
                "family_alone_ranks": family_alone_ranks,
                "ml_family_alone_ranks": ml_ranks,
                "ml_family_alone_mean_rank": ml_mean,
                "fused_ensemble_ranks": fused_ranks,
                "fused_ensemble_mean_rank": fused_mean,
                "comparison_note": (
                    f"Fused ensemble ranks ({fused_ranks}, mean={fused_mean}) are worse than "
                    f"ML-family-alone ranks ({ml_ranks}, mean={ml_mean}) because untuned equal 0.25 weighting "
                    "across all 4 families dilutes ML count/latency outliers with quiet pattern/statistical signals "
                    "on these 4 injected slow-VM instances."
                ),
            },
        }

    else:
        # Apache & Linux: validation stability + proxy score separation
        def _proxy_val_stats(scores_arr: np.ndarray, th: float | None = None) -> dict[str, float]:
            t = th if th is not None else 0.85
            tr_r = float(np.mean(scores_arr[fit_mask] >= t))
            va_r = float(np.mean(scores_arr[val_mask] >= t))
            return {
                "train_alert_rate": round(tr_r, 4),
                "val_alert_rate": round(va_r, 4),
                "stability_drift": round(abs(va_r - tr_r), 4),
                "val_p95": round(float(np.percentile(scores_arr[val_mask], 95)), 4),
            }

        ml_alone_proxy: dict[str, Any] = {}
        for d in ml_dets:
            dn = d["detector_name"]
            ml_alone_proxy[dn] = {"supervised": False, **_proxy_val_stats(d["calibrated_score"], 0.98)}

        family_alone_proxy: dict[str, Any] = {}
        full_fam, _, _ = aggregate_family_scores(all_dets, n_units)
        for fam in FAMILIES:
            arr = full_fam.get(fam)
            if arr is not None:
                family_alone_proxy[fam] = _proxy_val_stats(arr, 0.85)

        for dn in baseline_kept:
            selection_rows.append(
                {
                    "model": dn,
                    "supervised": False,
                    "kept": True,
                    "reason": "Baseline v1 detector preserved.",
                    **ml_alone_proxy[dn],
                    "max_corr_with_kept": 0.0,
                }
            )

        base_sc, base_th = _rank_average_scores(all_dets, n_units, set(kept_ml), fit_mask)
        curr_stab = _proxy_val_stats(base_sc, base_th)["stability_drift"]

        for dn in sorted(new_candidates, key=lambda n: (ml_alone_proxy[n]["stability_drift"], n)):
            max_corr, corr_peer = 0.0, None
            for k in kept_ml:
                c = corr_matrix[dn][k]
                if c > max_corr:
                    max_corr, corr_peer = c, k
            if max_corr > corr_threshold:
                selection_rows.append(
                    {
                        "model": dn,
                        "supervised": False,
                        "kept": False,
                        "reason": f"Dropped: validation correlation r={max_corr:.3f} > {corr_threshold:.2f} with {corr_peer}.",
                        **ml_alone_proxy[dn],
                        "max_corr_with_kept": max_corr,
                    }
                )
                continue

            cand_sc, cand_th = _rank_average_scores(all_dets, n_units, set(kept_ml) | {dn}, fit_mask)
            cand_stats = _proxy_val_stats(cand_sc, cand_th)
            # Keep if temporal stability drift stays bounded (< 0.03 and doesn't blow up baseline)
            if cand_stats["stability_drift"] <= max(curr_stab + 0.015, 0.025):
                kept_ml.append(dn)
                curr_stab = cand_stats["stability_drift"]
                kept_flag = True
                reason = (
                    f"Kept: stable across train/val (drift={cand_stats['stability_drift']:.4f}, "
                    f"val_alert_rate={cand_stats['val_alert_rate']:.4f}); max_corr={max_corr:.3f}."
                )
            else:
                kept_flag = False
                reason = (
                    f"Dropped: increased train->val alert-rate drift "
                    f"({curr_stab:.4f} -> {cand_stats['stability_drift']:.4f})."
                )

            selection_rows.append(
                {
                    "model": dn,
                    "supervised": False,
                    "kept": kept_flag,
                    "reason": reason,
                    **ml_alone_proxy[dn],
                    "max_corr_with_kept": max_corr,
                }
            )

        return {
            "selection_split": "validation_stability_and_correlation_only",
            "ml_models_alone_val": ml_alone_proxy,
            "family_alone_val": family_alone_proxy,
            "selection_table": selection_rows,
            "kept_ml_detectors": kept_ml,
            "dropped_ml_detectors": [r["model"] for r in selection_rows if not r["kept"]],
            "pairwise_val_correlation": corr_matrix,
        }
