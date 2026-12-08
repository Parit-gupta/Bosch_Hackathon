"""ML detector family: Isolation Forest, PCA, ECOD, HBOS, LOF, Autoencoder, MCD Mahalanobis, HW/EWMA, and HDFS Supervised LightGBM.

Hard Rules Enforced:
  - Unsupervised models fit strictly on fit_mask (normal-only train on HDFS; all train elsewhere).
  - Supervised HDFS LightGBM reads labels.parquet strictly inside its own training function from TRAIN units only,
    uses class_weight='balanced' (no SMOTE), tunes hyperparameters on VALIDATION only, and sets supervised=True.
  - No arbitrary contamination cutoffs; every detector outputs continuous raw scores calibrated on training baseline.
  - Existing detectors (ml_iforest_counts, ml_pca_recon) are preserved intact.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pyarrow.parquet as pq
from pyod.models.ecod import ECOD
from pyod.models.hbos import HBOS
from scipy.sparse import csr_matrix
from sklearn.covariance import EmpiricalCovariance, MinCovDet
from sklearn.decomposition import PCA
from sklearn.ensemble import IsolationForest, RandomForestClassifier
from sklearn.metrics import average_precision_score
from sklearn.neighbors import LocalOutlierFactor
from sklearn.neural_network import MLPRegressor
from sklearn.preprocessing import StandardScaler

from logpulse.common.io import PROCESSED_DIR, config_hash

try:
    from lightgbm import LGBMClassifier

    HAS_LIGHTGBM = True
except Exception:  # pragma: no cover
    HAS_LIGHTGBM = False


def build_ml_features(
    dataset_name: str,
    ew_df: pd.DataFrame,
    X_counts: csr_matrix,
) -> np.ndarray:
    """Build log1p template-count matrix (plus numeric latency/duration features for OpenStack)."""
    X_log = np.log1p(X_counts.toarray().astype(np.float64))
    if dataset_name == "openstack":
        dur = np.nan_to_num(ew_df["duration_s"].to_numpy(dtype=np.float64), nan=0.0)
        vmean = np.nan_to_num(ew_df["value_mean"].to_numpy(dtype=np.float64), nan=0.0)
        vmax = np.nan_to_num(ew_df["value_max"].to_numpy(dtype=np.float64), nan=0.0)
        nlogs = ew_df["n_logs"].to_numpy(dtype=np.float64)
        extra = np.column_stack([np.log1p(np.maximum(dur, 0.0)), vmean, vmax, np.log1p(nlogs)])
        return np.hstack([X_log, extra])
    return X_log


def build_hdfs_supervised_features(
    ew_df: pd.DataFrame,
    X_counts: csr_matrix,
    tid_to_col: dict[int, int] | None = None,
) -> tuple[np.ndarray, list[str]]:
    """Build HDFS supervised feature matrix: log1p(template counts) + log1p(n_logs) + log1p(duration_s)."""
    X_log = np.log1p(X_counts.toarray().astype(np.float64))
    nlogs = np.log1p(np.maximum(ew_df["n_logs"].to_numpy(dtype=np.float64), 0.0))
    dur = np.log1p(np.maximum(np.nan_to_num(ew_df["duration_s"].to_numpy(dtype=np.float64), nan=0.0), 0.0))
    X_sup = np.hstack([X_log, np.column_stack([nlogs, dur])])

    names: list[str] = []
    if tid_to_col is not None:
        inv = {c: tid for tid, c in tid_to_col.items()}
        for c in range(X_log.shape[1]):
            names.append(f"T{inv[c]}" if c in inv else "UNSEEN_TEMPLATE")
    else:
        names = [f"col_{c}" for c in range(X_log.shape[1])]
    names.extend(["log1p_n_logs", "log1p_duration_s"])
    return X_sup, names


def _deterministic_subsample(X: np.ndarray, max_rows: int, seed: int) -> np.ndarray:
    if len(X) <= max_rows:
        return X
    rng = np.random.default_rng(seed)
    idx = rng.choice(len(X), size=max_rows, replace=False)
    idx.sort()
    return X[idx]


def _select_seasonal_period_from_train(y_train: np.ndarray) -> tuple[int | None, str]:
    """Select daily seasonality (24h) on 1h windows strictly from train split via lag-24 autocorrelation."""
    if len(y_train) < 48 or np.std(y_train) < 1e-8:
        return None, "train_too_short_or_constant_using_ewma"
    y_c = y_train - np.mean(y_train)
    denom = float(np.dot(y_c, y_c))
    if denom <= 1e-12:
        return None, "zero_variance_train_using_ewma"
    acf24 = float(np.dot(y_c[:-24], y_c[24:]) / denom)
    if acf24 >= 0.25:
        return 24, f"24h_daily_cycle_selected(train_acf24={acf24:.3f}>=0.25)"
    return None, f"no_strong_daily_cycle(train_acf24={acf24:.3f}<0.25)_using_ewma"


def _fit_and_score_hw_ewma_series(
    y: np.ndarray,
    fit_mask: np.ndarray,
    seasonal_period: int | None,
    alpha: float = 0.30,
    gamma: float = 0.20,
) -> tuple[np.ndarray, np.ndarray, dict[str, Any]]:
    """Sequential causal Holt-Winters / EWMA one-step-ahead forecast residual detector."""
    n = len(y)
    resid = np.zeros(n, dtype=np.float64)
    level = float(np.median(y[fit_mask])) if fit_mask.any() else float(np.median(y))
    season = np.zeros(seasonal_period, dtype=np.float64) if seasonal_period else None

    if seasonal_period and int(fit_mask.sum()) >= seasonal_period * 2:
        y_fit = y[fit_mask]
        for k in range(seasonal_period):
            season[k] = float(np.mean(y_fit[k::seasonal_period]) - level)

    for i in range(n):
        val = float(y[i])
        if seasonal_period and season is not None:
            s_idx = i % seasonal_period
            pred = level + season[s_idx]
            err = abs(val - pred)
            resid[i] = err
            prev_level = level
            level = alpha * (val - season[s_idx]) + (1.0 - alpha) * prev_level
            season[s_idx] = gamma * (val - level) + (1.0 - gamma) * season[s_idx]
        else:
            pred = level
            resid[i] = abs(val - pred)
            level = alpha * val + (1.0 - alpha) * level

    scale = max(float(np.std(resid[fit_mask])) if fit_mask.any() else float(np.std(resid)), 1e-6)
    norm_resid = resid / scale
    base = np.full(n, float(np.median(norm_resid[fit_mask])) if fit_mask.any() else 0.0, dtype=np.float64)
    state = {
        "seasonal_period": seasonal_period,
        "alpha": alpha,
        "gamma": gamma,
        "final_level": float(level),
        "final_season": season.tolist() if season is not None else None,
        "resid_scale": float(scale),
    }
    return norm_resid, base, state


def _train_supervised_hdfs_lgbm(
    ew_df: pd.DataFrame,
    X_counts: csr_matrix,
    tid_to_col: dict[int, int] | None,
    cfg: dict[str, Any],
    processed_root: Path,
) -> tuple[np.ndarray, np.ndarray, dict[str, Any]]:
    """Train supervised LightGBM (fallback RandomForest) strictly on HDFS TRAIN split, tuned on VALIDATION."""
    seed = int(cfg.get("project", {}).get("random_seed", 42))
    ds_dir = processed_root / "hdfs"
    lbl_df = pq.read_table(ds_dir / "labels.parquet").to_pandas()
    ent_lbls = lbl_df[lbl_df["label_level"].astype(str) == "entity"]
    gt_map = dict(zip(ent_lbls["unit_key"].astype(str), ent_lbls["label"].astype(int)))
    y_all = np.array([gt_map.get(str(e), -1) for e in ew_df["entity_id"]], dtype=np.int8)

    splits = ew_df["split"].astype(str).to_numpy()
    train_mask = (splits == "train") & (y_all >= 0)
    val_mask = (splits == "val") & (y_all >= 0)

    X_sup, feat_names = build_hdfs_supervised_features(ew_df, X_counts, tid_to_col=tid_to_col)
    X_tr, y_tr = X_sup[train_mask], y_all[train_mask]
    X_va, y_va = X_sup[val_mask], y_all[val_mask]

    best_model = None
    best_params: dict[str, Any] = {}
    best_val_ap = -1.0

    if HAS_LIGHTGBM:
        candidates = [
            {"n_estimators": 150, "learning_rate": 0.05, "num_leaves": 15, "max_depth": 5},
            {"n_estimators": 200, "learning_rate": 0.05, "num_leaves": 31, "max_depth": 6},
            {"n_estimators": 250, "learning_rate": 0.08, "num_leaves": 31, "max_depth": -1},
            {"n_estimators": 120, "learning_rate": 0.10, "num_leaves": 15, "max_depth": 4},
        ]
        for cand in candidates:
            clf = LGBMClassifier(
                **cand,
                class_weight="balanced",
                subsample=0.8,
                colsample_bytree=0.8,
                random_state=seed,
                n_jobs=-1,
                verbose=-1,
            )
            clf.fit(X_tr, y_tr)
            p_va = clf.predict_proba(X_va)[:, 1]
            ap = float(average_precision_score(y_va, p_va))
            if ap > best_val_ap:
                best_val_ap = ap
                best_model = clf
                best_params = cand
    else:  # pragma: no cover
        clf = RandomForestClassifier(
            n_estimators=200, max_depth=12, class_weight="balanced", random_state=seed, n_jobs=-1
        )
        clf.fit(X_tr, y_tr)
        best_model = clf
        best_val_ap = float(average_precision_score(y_va, clf.predict_proba(X_va)[:, 1]))
        best_params = {"model": "RandomForestClassifier", "n_estimators": 200, "max_depth": 12}

    probs_all = best_model.predict_proba(X_sup)[:, 1].astype(np.float64)
    normal_tr = train_mask & (y_all == 0)
    base_val = float(np.median(probs_all[normal_tr])) if normal_tr.any() else 0.0
    base_arr = np.full(len(ew_df), base_val, dtype=np.float64)

    importances = np.asarray(best_model.feature_importances_, dtype=np.float64)
    total_imp = max(float(importances.sum()), 1e-12)
    top_idx = np.argsort(-importances)[:15]
    top_feats = [
        {"feature": feat_names[int(i)], "importance": round(float(importances[i]), 4), "share": round(float(importances[i] / total_imp), 4)}
        for i in top_idx
    ]

    meta = {
        "supervised": True,
        "model_class": "LGBMClassifier" if HAS_LIGHTGBM else "RandomForestClassifier",
        "class_weight": "balanced",
        "smote_used": False,
        "fit_split": "train_only",
        "fit_n_rows": int(train_mask.sum()),
        "fit_n_pos": int((y_tr == 1).sum()),
        "tuned_on": "val_only_pr_auc",
        "val_pr_auc": round(best_val_ap, 4),
        "best_params": best_params,
        "feature_names": feat_names,
        "top_feature_importances": top_feats,
        "model_obj": best_model,
    }
    return probs_all, base_arr, meta


def run_ml_detectors(
    dataset_name: str,
    ew_df: pd.DataFrame,
    X_counts: csr_matrix,
    fit_mask: np.ndarray,
    cfg: dict[str, Any],
    tid_to_col: dict[int, int] | None = None,
    processed_root: Path = PROCESSED_DIR,
) -> list[dict[str, Any]]:
    """Fit all configured ML detectors strictly on training data (fit_mask) and return raw scores + metadata."""
    seed = int(cfg.get("project", {}).get("random_seed", 42))
    ml_cfg = cfg.get("ml", {})
    max_sub = int(ml_cfg.get("subsample_max_rows", 50_000))
    phash = config_hash({"dataset": dataset_name, "family": "ml", "seed": seed, "v": "2.0", "ml": ml_cfg})

    X_all = build_ml_features(dataset_name, ew_df, X_counts)
    unit_types = ew_df["unit_type"].astype(str).to_numpy()
    n_rows = len(ew_df)

    # Preallocate score arrays
    det_arrays: dict[str, tuple[np.ndarray, np.ndarray]] = {
        "ml_iforest_counts": (np.zeros(n_rows, dtype=np.float64), np.zeros(n_rows, dtype=np.float64)),
        "ml_ecod_counts": (np.zeros(n_rows, dtype=np.float64), np.zeros(n_rows, dtype=np.float64)),
        "ml_hbos_counts": (np.zeros(n_rows, dtype=np.float64), np.zeros(n_rows, dtype=np.float64)),
        "ml_lof_counts": (np.zeros(n_rows, dtype=np.float64), np.zeros(n_rows, dtype=np.float64)),
        "ml_autoencoder_recon": (np.zeros(n_rows, dtype=np.float64), np.zeros(n_rows, dtype=np.float64)),
    }
    run_pca = dataset_name in ("hdfs", "openstack")
    run_mcd = dataset_name in ("apache", "linux")
    run_hw = dataset_name in ("apache", "linux")
    if run_pca:
        det_arrays["ml_pca_recon"] = (np.zeros(n_rows, dtype=np.float64), np.zeros(n_rows, dtype=np.float64))
    if run_mcd:
        det_arrays["ml_mahalanobis_mcd"] = (np.zeros(n_rows, dtype=np.float64), np.zeros(n_rows, dtype=np.float64))

    ae_note = (
        "normal_only_train_units(uses_labels_to_pick_normals)"
        if dataset_name == "hdfs"
        else "all_train_units_unsupervised"
    )
    hw_meta: dict[str, Any] = {}

    for ut in np.unique(unit_types):
        m_ut = unit_types == ut
        m_fit = m_ut & fit_mask
        n_fit = int(m_fit.sum())
        if n_fit < 10:
            continue

        scaler = StandardScaler()
        X_fit_scaled = scaler.fit_transform(X_all[m_fit])
        X_ut_scaled = scaler.transform(X_all[m_ut])
        fit_in_ut = fit_mask[m_ut]

        X_fit_sub = _deterministic_subsample(X_fit_scaled, max_sub, seed)

        # 1. Isolation Forest (existing)
        max_samples = min(2048 if dataset_name == "hdfs" else 512, n_fit)
        iso = IsolationForest(
            n_estimators=150, max_samples=max_samples, contamination="auto", random_state=seed, n_jobs=-1
        )
        iso.fit(X_fit_scaled)
        raw_if = -iso.decision_function(X_ut_scaled)
        det_arrays["ml_iforest_counts"][0][m_ut] = raw_if
        det_arrays["ml_iforest_counts"][1][m_ut] = float(np.median(raw_if[fit_in_ut]))

        # 2. PCA Reconstruction (existing for HDFS/OpenStack)
        if run_pca and X_fit_scaled.shape[1] >= 3:
            pca = PCA(n_components=0.95, svd_solver="full", random_state=seed)
            pca.fit(X_fit_scaled)
            if pca.n_components_ >= X_fit_scaled.shape[1]:
                pca = PCA(n_components=max(1, X_fit_scaled.shape[1] - 2), random_state=seed)
                pca.fit(X_fit_scaled)
            X_proj = pca.inverse_transform(pca.transform(X_ut_scaled))
            err = np.linalg.norm(X_ut_scaled - X_proj, axis=1)
            det_arrays["ml_pca_recon"][0][m_ut] = err
            det_arrays["ml_pca_recon"][1][m_ut] = float(np.median(err[fit_in_ut]))

        # 3. ECOD (pyod)
        ecod = ECOD(n_jobs=-1)
        ecod.fit(X_fit_sub)
        raw_ecod = np.nan_to_num(ecod.decision_function(X_ut_scaled).astype(np.float64), nan=0.0)
        det_arrays["ml_ecod_counts"][0][m_ut] = raw_ecod
        det_arrays["ml_ecod_counts"][1][m_ut] = float(np.median(raw_ecod[fit_in_ut]))

        # 4. HBOS (pyod)
        hbos = HBOS(n_bins=10, tol=0.5)
        hbos.fit(X_fit_sub)
        raw_hbos = np.nan_to_num(hbos.decision_function(X_ut_scaled).astype(np.float64), nan=0.0)
        det_arrays["ml_hbos_counts"][0][m_ut] = raw_hbos
        det_arrays["ml_hbos_counts"][1][m_ut] = float(np.median(raw_hbos[fit_in_ut]))

        # 5. LOF (novelty=True, subsampled <=50k on HDFS)
        k_nn = min(20, max(2, len(X_fit_sub) - 1))
        lof = LocalOutlierFactor(n_neighbors=k_nn, novelty=True, n_jobs=-1)
        lof.fit(X_fit_sub)
        raw_lof = -lof.decision_function(X_ut_scaled).astype(np.float64)
        det_arrays["ml_lof_counts"][0][m_ut] = raw_lof
        det_arrays["ml_lof_counts"][1][m_ut] = float(np.median(raw_lof[fit_in_ut]))

        # 6. Autoencoder (sklearn MLPRegressor with bottleneck)
        d_in = X_fit_sub.shape[1]
        bneck = max(2, min(8, d_in // 4))
        h1 = max(bneck + 2, min(32, d_in // 2))
        mlp = MLPRegressor(
            hidden_layer_sizes=(h1, bneck, h1),
            activation="relu",
            max_iter=80,
            early_stopping=True,
            n_iter_no_change=6,
            random_state=seed,
        )
        mlp.fit(X_fit_sub, X_fit_sub)
        recon_ut = mlp.predict(X_ut_scaled)
        raw_ae = np.mean((X_ut_scaled - recon_ut) ** 2, axis=1)
        det_arrays["ml_autoencoder_recon"][0][m_ut] = raw_ae
        det_arrays["ml_autoencoder_recon"][1][m_ut] = float(np.median(raw_ae[fit_in_ut]))

        # 7. MinCovDet robust Mahalanobis on PCA-reduced counts (Apache & Linux)
        if run_mcd and X_fit_sub.shape[1] >= 3:
            n_pca_mcd = min(8, max(2, X_fit_sub.shape[1] - 1), len(X_fit_sub) - 2)
            pca_mcd = PCA(n_components=n_pca_mcd, random_state=seed)
            Z_fit = pca_mcd.fit_transform(X_fit_sub)
            Z_ut = pca_mcd.transform(X_ut_scaled)
            try:
                mcd = MinCovDet(support_fraction=0.90, random_state=seed)
                mcd.fit(Z_fit)
                dist = mcd.mahalanobis(Z_ut).astype(np.float64)
            except Exception:
                emp = EmpiricalCovariance().fit(Z_fit)
                dist = emp.mahalanobis(Z_ut).astype(np.float64)
            det_arrays["ml_mahalanobis_mcd"][0][m_ut] = dist
            det_arrays["ml_mahalanobis_mcd"][1][m_ut] = float(np.median(dist[fit_in_ut]))

    results: list[dict[str, Any]] = []
    meta_map: dict[str, tuple[str, dict[str, Any]]] = {
        "ml_iforest_counts": ("iforest_v1", {"supervised": False}),
        "ml_pca_recon": ("pca_v1", {"supervised": False}),
        "ml_ecod_counts": ("ecod_v1", {"supervised": False, "subsample_max": max_sub}),
        "ml_hbos_counts": ("hbos_v1", {"supervised": False, "n_bins": 10, "subsample_max": max_sub}),
        "ml_lof_counts": ("lof_v1", {"supervised": False, "n_neighbors": 20, "subsample_max": max_sub}),
        "ml_autoencoder_recon": ("mlp_ae_v1", {"supervised": False, "fit_scope": ae_note, "subsample_max": max_sub}),
        "ml_mahalanobis_mcd": ("mcd_pca_v1", {"supervised": False, "support_fraction": 0.75}),
    }

    for dname, (raw_arr, base_arr) in det_arrays.items():
        mver, params = meta_map[dname]
        results.append(
            {
                "detector_name": dname,
                "detector_family": "ml",
                "raw_score": raw_arr,
                "observed_value": raw_arr,
                "baseline_value": base_arr,
                "model_version": mver,
                "params_hash": phash,
                "params": params,
            }
        )

    # 8. Holt-Winters / EWMA forecast residual detector on volume & error rate (Apache & Linux)
    if run_hw:
        vol = ew_df["n_logs"].to_numpy(dtype=np.float64)
        period_v, reason_v = _select_seasonal_period_from_train(vol[fit_mask])
        res_v, base_v, state_v = _fit_and_score_hw_ewma_series(vol, fit_mask, period_v)

        hw_meta = {"seasonal_period_volume": period_v, "volume_reason": reason_v, "volume_state": state_v}
        if dataset_name == "apache":
            err_rate = (ew_df["n_error"].to_numpy(dtype=np.float64)) / np.maximum(vol, 1.0)
            period_e, reason_e = _select_seasonal_period_from_train(err_rate[fit_mask])
            res_e, _, state_e = _fit_and_score_hw_ewma_series(err_rate, fit_mask, period_e)
            raw_hw = np.maximum(res_v, res_e)
            base_hw = np.full(n_rows, float(np.median(raw_hw[fit_mask])) if fit_mask.any() else 0.0, dtype=np.float64)
            hw_meta.update({"seasonal_period_error_rate": period_e, "error_reason": reason_e, "error_state": state_e})
        else:
            raw_hw = res_v
            base_hw = base_v

        results.append(
            {
                "detector_name": "ml_hw_ewma_residual",
                "detector_family": "ml",
                "raw_score": raw_hw,
                "observed_value": raw_hw,
                "baseline_value": base_hw,
                "model_version": "hw_ewma_v1",
                "params_hash": phash,
                "params": {"supervised": False, **hw_meta},
            }
        )

    # 9. HDFS-only supervised LightGBM
    if dataset_name == "hdfs":
        raw_lgb, base_lgb, lgb_meta = _train_supervised_hdfs_lgbm(
            ew_df, X_counts, tid_to_col=tid_to_col, cfg=cfg, processed_root=processed_root
        )
        results.append(
            {
                "detector_name": "ml_lgbm_supervised",
                "detector_family": "ml",
                "raw_score": raw_lgb,
                "observed_value": raw_lgb,
                "baseline_value": base_lgb,
                "model_version": "lgbm_sup_v1",
                "params_hash": phash,
                "params": lgb_meta,
            }
        )

    return results
