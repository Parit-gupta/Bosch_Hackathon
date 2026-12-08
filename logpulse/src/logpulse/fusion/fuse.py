"""Per-dataset Layer 3 calibrated score fusion with deterministic critical rule override.

Rules:
  - Within ML/Statistical/Pattern families: average available finite calibrated scores (renormalise, never zero-fill).
  - HDFS: cross-validated Logistic Regression stacking on VALIDATION split only (+ critical rule override).
  - OpenStack / Apache / Linux: untuned equal rank-average across available non-null families (+ critical rule override).
  - Never tune on test; test split is evaluated once at the end.
"""

from __future__ import annotations

from typing import Any

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import f1_score
from sklearn.model_selection import StratifiedKFold

FAMILIES = ("statistical", "ml", "pattern", "rule")


def aggregate_family_scores(
    calibrated_by_detector: list[dict[str, Any]],
    n_units: int,
    included_detectors: set[str] | None = None,
) -> tuple[dict[str, np.ndarray | None], np.ndarray, np.ndarray]:
    """Compute per-family calibrated scores (renormalized over available finite detectors), plus critical-override mask."""
    fam_arrays: dict[str, list[np.ndarray]] = {f: [] for f in FAMILIES}
    crit_override = np.zeros(n_units, dtype=bool)

    for det in calibrated_by_detector:
        if included_detectors is not None and det["detector_name"] not in included_detectors:
            continue
        fam = det["detector_family"]
        cal = det["calibrated_score"].astype(np.float64)
        fam_arrays[fam].append(cal)
        if det.get("is_critical_override") and det["fired"].any():
            crit_override |= det["fired"]

    fam_scores: dict[str, np.ndarray | None] = {}
    for f in FAMILIES:
        arrs = fam_arrays[f]
        if not arrs:
            fam_scores[f] = None
        elif f == "rule":
            mat = np.vstack(arrs)
            # Max across rules so a critical rule is not diluted by a quiet rule; ignore NaNs
            all_nan = np.all(~np.isfinite(mat), axis=0)
            res = np.nanmax(np.where(np.isfinite(mat), mat, -np.inf), axis=0)
            res[all_nan] = np.nan
            fam_scores[f] = res.astype(np.float32)
        else:
            mat = np.vstack(arrs)
            valid = np.isfinite(mat)
            cnt = np.sum(valid, axis=0)
            total = np.sum(np.where(valid, mat, 0.0), axis=0)
            res = np.where(cnt > 0, total / np.maximum(cnt, 1), np.nan)
            fam_scores[f] = res.astype(np.float32)

    crit_score = np.where(crit_override, 1.0, 0.0).astype(np.float32)
    return fam_scores, crit_override, crit_score


def combine_with_weights(
    fam_scores: dict[str, np.ndarray | None],
    weights: dict[str, float],
    crit_override: np.ndarray,
    n_units: int,
) -> np.ndarray:
    """Weighted average renormalized over available non-null families, plus critical rule override."""
    num = np.zeros(n_units, dtype=np.float64)
    den = np.zeros(n_units, dtype=np.float64)
    for f in FAMILIES:
        s = fam_scores.get(f)
        w = float(weights.get(f, 0.0))
        if s is None or w <= 0.0:
            continue
        valid = np.isfinite(s)
        num = np.where(valid, num + w * s, num)
        den = np.where(valid, den + w, den)
    s_domain = np.where(den > 0, num / den, 0.0)
    final = np.where(crit_override, np.maximum(s_domain, 0.995), s_domain)
    return np.clip(final, 0.0, 1.0).astype(np.float32)


def _stack_feature_matrix(
    fam_scores: dict[str, np.ndarray | None],
    n_units: int,
    avail_families: tuple[str, ...] = FAMILIES,
    fallback_means: np.ndarray | None = None,
) -> np.ndarray:
    """Build family matrix for logistic stacking; any missing cell uses mean of available families (never zero-fill)."""
    cols = []
    for f in avail_families:
        s = fam_scores.get(f)
        if s is None:
            cols.append(np.full(n_units, np.nan, dtype=np.float64))
        else:
            cols.append(s.astype(np.float64))
    X = np.column_stack(cols)
    # Row-wise renormalization for missing entries (never zero-fill)
    row_means = np.nanmean(X, axis=1)
    row_means = np.where(np.isfinite(row_means), row_means, 0.5)
    for j in range(X.shape[1]):
        bad = ~np.isfinite(X[:, j])
        if bad.any():
            X[bad, j] = fallback_means[j] if (fallback_means is not None and np.isfinite(fallback_means[j])) else row_means[bad]
    return X


def fit_hdfs_stacking_on_validation(
    fam_scores: dict[str, np.ndarray | None],
    crit_override: np.ndarray,
    val_mask: np.ndarray,
    y_val: np.ndarray,
    seed: int = 42,
) -> tuple[dict[str, Any], float, float]:
    """Cross-validated Logistic Regression stacking strictly on HDFS VALIDATION split (+ critical rule override)."""
    avail = tuple(f for f in FAMILIES if fam_scores.get(f) is not None)
    val_fam = {f: (s[val_mask] if s is not None else None) for f, s in fam_scores.items()}
    val_crit = crit_override[val_mask]
    n_val = int(val_mask.sum())

    X_val = _stack_feature_matrix(val_fam, n_val, avail_families=avail)
    col_means = np.mean(X_val, axis=0)

    skf = StratifiedKFold(n_splits=5, shuffle=True, random_state=seed)
    oof_probs = np.zeros(n_val, dtype=np.float64)
    for tr_idx, va_idx in skf.split(X_val, y_val):
        lr = LogisticRegression(C=1.0, max_iter=500, random_state=seed)
        lr.fit(X_val[tr_idx], y_val[tr_idx])
        oof_probs[va_idx] = lr.predict_proba(X_val[va_idx])[:, 1]

    oof_final = np.where(val_crit, np.maximum(oof_probs, 0.995), oof_probs)
    oof_final = np.clip(oof_final, 0.0, 1.0)

    best_f1 = -1.0
    best_tau = 0.50
    for tau in np.linspace(0.10, 0.99, 179):
        preds = oof_final >= tau
        f1 = float(f1_score(y_val, preds, zero_division=0))
        if f1 > best_f1:
            best_f1 = f1
            best_tau = float(tau)

    # Fit final stacking model on full validation split (test remains untouched)
    final_lr = LogisticRegression(C=1.0, max_iter=500, random_state=seed)
    final_lr.fit(X_val, y_val)

    coefs = {f: round(float(c), 4) for f, c in zip(avail, final_lr.coef_[0])}
    stack_meta = {
        "type": "logistic_regression_cv_stacking",
        "avail_families": list(avail),
        "coefficients": coefs,
        "intercept": round(float(final_lr.intercept_[0]), 4),
        "cv_splits": 5,
        "fallback_means": col_means.tolist(),
        "model": final_lr,
        "oof_val_f1": round(best_f1, 4),
    }
    return stack_meta, best_tau, best_f1


def predict_with_stacking(
    fam_scores: dict[str, np.ndarray | None],
    stack_meta: dict[str, Any],
    crit_override: np.ndarray,
    n_units: int,
) -> np.ndarray:
    """Predict fused calibrated score using validation-fitted LogisticRegression + critical rule override."""
    avail = tuple(stack_meta["avail_families"])
    fallback_means = np.asarray(stack_meta.get("fallback_means", [0.5] * len(avail)), dtype=np.float64)
    X = _stack_feature_matrix(fam_scores, n_units, avail_families=avail, fallback_means=fallback_means)
    probs = stack_meta["model"].predict_proba(X)[:, 1]
    final = np.where(crit_override, np.maximum(probs, 0.995), probs)
    return np.clip(final, 0.0, 1.0).astype(np.float32)


def assign_risk_levels(
    scores: np.ndarray,
    crit_override: np.ndarray,
    threshold: float,
) -> tuple[np.ndarray, dict[str, float]]:
    """Map calibrated scores to low/medium/high/critical using operating threshold & documented quantiles."""
    high_cut = float(threshold)
    med_cut = float(max(0.40, high_cut - 0.12))
    crit_cut = float(min(0.995, max(high_cut + 0.04, 0.985)))

    risk = np.full(len(scores), "low", dtype=object)
    risk[scores >= med_cut] = "medium"
    risk[scores >= high_cut] = "high"
    risk[(scores >= crit_cut) | crit_override] = "critical"

    cutoffs = {
        "medium": round(med_cut, 4),
        "high": round(high_cut, 4),
        "critical": round(crit_cut, 4),
    }
    return risk, cutoffs
