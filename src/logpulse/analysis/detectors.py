"""Detectors D1-D4 on service x window rows (ARCHITECTURE.md §5). Each returns a vote, a score and a reason.

D1 robust z-score on rates, volume, latency, 5xx and resources (median/MAD of the baseline).
D2 template novelty/rarity vs the baseline, weighted by level.
D3 PCA reconstruction error (SPE) on standardised log-scaled template counts, fitted on the baseline.
D4 IsolationForest on the same features plus rates, fitted on the baseline; top features reported.
D5 (sessions) is a later step. A detector with too little baseline data abstains and says why.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

MAD_K = 1.4826
LEVEL_WEIGHT = {"FATAL": 4.0, "ERROR": 3.0, "WARN": 2.0, "INFO": 1.0, "DEBUG": 0.5}
# metric -> (direction, floor for the robust scale, needs enough lines in the window)
# warn_rate is charted but does not vote (CLAUDE.md §4: D1 = error rate, latency, resources, volume).
D1_METRICS = {
    "error_rate": ("up", 0.01, True), "log_volume": ("both", 0.1, False),
    "p95_latency_ms": ("up", None, False), "rate_5xx": ("up", 0.01, True),
    "ram_pct": ("up", 1.0, False), "disk_pct": ("up", 1.0, False), "vcpu_pct": ("up", 1.0, False),
}
MIN_ERRORS_FOR_RATE = 2  # one stray error line never makes a rate anomaly on its own
MIN_BASE_ROWS = 10


def _d1(w: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    thr = float(cfg["detectors"]["z_threshold"])
    min_logs = int(cfg["detectors"]["min_logs_for_rate"])
    w = w.assign(log_volume=np.log1p(w["n_logs"]))
    vote = pd.Series(False, index=w.index)
    maxz = pd.Series(0.0, index=w.index)
    signals: list[list] = [[] for _ in range(len(w))]
    pos = {ix: i for i, ix in enumerate(w.index)}
    for svc, part in w.groupby("service"):
        base = part[part["in_baseline"]]
        if base.empty:
            continue
        for metric, (direction, floor, needs_lines) in D1_METRICS.items():
            # the error rate that votes counts only levels the program wrote (guessed levels never vote)
            col = "error_rate_explicit" if metric == "error_rate" and "error_rate_explicit" in part else metric
            n_err = "n_error_explicit" if "n_error_explicit" in part else "n_error"
            vals = part[col]
            bvals = base[col]
            if needs_lines:
                bvals = bvals.where(base["n_logs"] >= min_logs)
                vals = vals.where(part["n_logs"] >= min_logs)
                if metric == "error_rate":
                    vals = vals.where(part[n_err] >= MIN_ERRORS_FOR_RATE)
            if metric == "p95_latency_ms":  # a p95 from a handful of requests is noise
                bvals = bvals.where(base["n_latency"] >= min_logs)
                vals = vals.where(part["n_latency"] >= min_logs)
            if metric == "log_volume":  # partial first/last windows always look like a drop
                bvals = bvals.where(~base["partial"])
                vals = vals.where(~part["partial"])
            bvals = bvals.dropna()
            if len(bvals) < 3 or vals.notna().sum() == 0:
                continue
            if metric == "log_volume" and base["n_logs"].median() < 3:
                continue  # too sparse for volume statistics
            med = float(bvals.median())
            scale = MAD_K * float((bvals - med).abs().median())
            fl = floor if floor is not None else max(1.0, 0.05 * abs(med))
            scale = max(scale, fl)
            z = (vals - med) / scale
            # also beyond what the normal period itself showed, so recurring patterns (a periodic error
            # burst that also happens in the baseline) don't alarm
            hi, lo = float(bvals.quantile(0.995)), float(bvals.quantile(0.005))
            if direction == "up":
                hit = (z >= thr) & (vals > hi)
            else:
                hit = (z.abs() >= thr) & ((vals > hi) | (vals < lo))
            for ix in z[hit.fillna(False)].index:
                zi = float(z[ix])
                observed = float(part.at[ix, "n_logs"]) if metric == "log_volume" else float(vals[ix])
                baseline = float(np.expm1(med)) if metric == "log_volume" else med
                signals[pos[ix]].append({"metric": "log_volume" if metric == "log_volume" else metric,
                                         "observed": round(observed, 4), "baseline": round(baseline, 4),
                                         "z": round(zi, 2)})
                vote[ix] = True
                maxz[ix] = max(maxz[ix], abs(zi))
    reasons = ["; ".join(f"{s['metric']} {s['observed']:.4g} vs baseline {s['baseline']:.4g} (z {s['z']:.1f})"
                         for s in sig) for sig in signals]
    return pd.DataFrame({"D1_fired": vote, "D1_score": maxz, "D1_reason": reasons, "signals": signals},
                        index=w.index)


def _d2(w: pd.DataFrame, mat: pd.DataFrame, base_counts: pd.Series, levels: dict, texts: dict,
        cfg: dict) -> pd.DataFrame:
    rare_max = int(cfg["detectors"]["rare_max_count"])
    cols = np.array(mat.columns)
    bc = base_counts.reindex(cols).fillna(0).to_numpy()
    weight = np.array([LEVEL_WEIGHT.get(levels.get(c, "INFO"), 1.0) for c in cols])
    severe = np.array([levels.get(c) in ("WARN", "ERROR", "FATAL") for c in cols])
    is_new, is_rare = bc == 0, (bc > 0) & (bc <= rare_max)
    eligible = (~w["in_baseline"].to_numpy()) & (w["n_logs"].to_numpy() > 0)
    present = (mat.to_numpy() > 0) & eligible[:, None]
    new_p, rare_p = present & is_new, present & is_rare
    n_new, n_rare = new_p.sum(axis=1), rare_p.sum(axis=1)
    score = new_p @ weight + 0.5 * (rare_p @ weight)
    fired = (new_p & severe).any(axis=1) | (n_new >= 3)
    # strong: a message type the program itself marked FATAL that never occurred in the normal period.
    # Strong evidence on its own, like D1 with |z| >= 6 (works in sparse windows where rates can't be computed)
    fatal = np.array([levels.get(c) == "FATAL" for c in cols])
    strong = (new_p & fatal).any(axis=1)
    reason = [""] * len(w)
    new_lists: list[list] = [[] for _ in range(len(w))]
    for i in np.flatnonzero(n_new > 0):
        new = cols[new_p[i]].tolist()
        sev = [c for c in new if levels.get(c) in ("WARN", "ERROR", "FATAL")]
        sev.sort(key=lambda c: levels.get(c) != "FATAL")
        new_lists[i] = new
        parts = [("a FATAL message type never seen in the normal period; " if strong[i] else "")
                 + f"{len(new)} new template(s): " + ", ".join(
            f"{c} [{levels.get(c, '?')}] '{(texts.get(c) or '')[:60]}'" for c in (sev + new)[:3])]
        if n_rare[i]:
            parts.append(f"{int(n_rare[i])} rare template(s)")
        reason[i] = "; ".join(parts)
    return pd.DataFrame({"D2_fired": fired, "D2_strong": strong, "D2_score": np.round(score, 2),
                         "D2_reason": reason, "new_templates": new_lists}, index=w.index)


def _standardise(x: np.ndarray, base: np.ndarray) -> np.ndarray:
    mu = base.mean(axis=0)
    sd = base.std(axis=0)
    sd[sd < 1e-9] = 1.0
    return (x - mu) / sd


def _d3(w: pd.DataFrame, mat: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    from sklearn.decomposition import PCA

    out = pd.DataFrame({"D3_fired": False, "D3_score": 0.0, "D3_reason": "", "residual_templates": [[]] * len(w)},
                       index=w.index)
    active = (w["n_logs"] > 0).to_numpy()
    base_mask = active & w["in_baseline"].to_numpy()
    if base_mask.sum() < MIN_BASE_ROWS or mat.shape[1] < 2:
        out["D3_reason"] = f"abstained: only {int(base_mask.sum())} baseline windows"
        return out
    x = np.log1p(mat.to_numpy(dtype=float))
    z = _standardise(x, x[base_mask])
    n_comp = min(float(cfg["detectors"]["pca_variance"]), 0.999999)
    pca = PCA(n_components=n_comp, svd_solver="full").fit(z[base_mask])
    recon = pca.inverse_transform(pca.transform(z))
    resid = (z - recon) ** 2
    spe = resid.sum(axis=1)
    bspe = spe[base_mask]
    q = float(np.quantile(bspe, float(cfg["detectors"]["pca_quantile"])))
    med = float(np.median(bspe))
    mad = MAD_K * float(np.median(np.abs(bspe - med)))
    # floor: about two template counts off; very regular baselines (identical sessions) otherwise give thr ~ 0
    thr = max(q, med + 6 * mad, 1.0)
    cols = np.array(mat.columns)
    for i, ix in enumerate(w.index):
        if not active[i]:
            continue
        sc = spe[i] / thr
        out.at[ix, "D3_score"] = round(float(sc), 3)
        if spe[i] > thr:
            top = cols[np.argsort(resid[i])[::-1][:3]].tolist()
            out.at[ix, "D3_fired"] = True
            out.at[ix, "D3_reason"] = f"unusual template mix (SPE {spe[i]:.1f} > {thr:.1f}); top: {', '.join(top)}"
            out.at[ix, "residual_templates"] = top
    return out


def _d4(w: pd.DataFrame, mat: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    from sklearn.ensemble import IsolationForest

    out = pd.DataFrame({"D4_fired": False, "D4_score": 0.0, "D4_reason": ""}, index=w.index)
    active = (w["n_logs"] > 0).to_numpy()
    base_mask = active & w["in_baseline"].to_numpy()
    if base_mask.sum() < MIN_BASE_ROWS:
        out["D4_reason"] = f"abstained: only {int(base_mask.sum())} baseline windows"
        return out
    rate_cols = (["error_rate_explicit", "warn_rate_explicit"] if "error_rate_explicit" in w
                 else ["error_rate", "warn_rate"])  # guessed levels never vote
    rates = w[rate_cols].fillna(0.0).to_numpy(dtype=float)
    vol = np.log1p(w["n_logs"].to_numpy(dtype=float))[:, None]
    x = np.hstack([np.log1p(mat.to_numpy(dtype=float)), rates, vol])
    names = list(mat.columns) + ["error_rate", "warn_rate", "log_volume"]
    z = _standardise(x, x[base_mask])
    iso = IsolationForest(n_estimators=200, contamination=float(cfg["detectors"]["iforest_contamination"]),
                          random_state=int(cfg["detectors"]["random_state"])).fit(z[base_mask])
    pred = iso.predict(z) == -1
    score = -iso.score_samples(z)
    for i, ix in enumerate(w.index):
        if not active[i]:
            continue
        out.at[ix, "D4_score"] = round(float(score[i]), 3)
        if pred[i]:
            top = [names[j] for j in np.argsort(np.abs(z[i]))[::-1][:3]]
            out.at[ix, "D4_fired"] = True
            out.at[ix, "D4_reason"] = "isolation-forest outlier; top features: " + ", ".join(top)
    return out


def explicit_levels(ctx) -> tuple[dict, dict]:
    """(template -> highest level the program itself wrote, template -> text). A template seen only with guessed
    levels counts as INFO here, so a word like 'unable' can never make a message type 'severe'."""
    df = ctx.q("""
        SELECT t.template_id, any_value(t.template) AS template,
               max(CASE e.level WHEN 'FATAL' THEN 4 WHEN 'ERROR' THEN 3 WHEN 'WARN' THEN 2 WHEN 'DEBUG' THEN 0
                   ELSE 1 END) FILTER (WHERE NOT coalesce(e.level_inferred, false)) AS r
        FROM templates t LEFT JOIN events e ON e.template_id = t.template_id GROUP BY 1""")
    rank = {4: "FATAL", 3: "ERROR", 2: "WARN", 1: "INFO", 0: "DEBUG"}
    levels = {t: "INFO" if pd.isna(r) else rank.get(int(r), "INFO")  # NA = only guessed levels
              for t, r in zip(df["template_id"], df["r"])}
    return levels, dict(zip(df["template_id"], df["template"]))


def run_all(ctx, feats: dict) -> dict:
    if feats.get("empty"):
        return {"empty": True}
    w, mat = feats["windows"], feats["matrix"]
    known = feats["base_counts"][feats["base_counts"] > 0].index
    known_mat = mat[known]  # D3/D4 see only templates the baseline knows; novelty is D2's job
    levels, texts = explicit_levels(ctx)
    cfg = ctx.settings
    parts = [_d1(w, cfg), _d2(w, mat, feats["base_counts"], levels, texts, cfg)]
    for name, fn in (("D3", _d3), ("D4", _d4)):
        try:
            parts.append(fn(w, known_mat, cfg))
        except Exception as e:  # a detector that cannot run abstains; it never stops the run
            parts.append(pd.DataFrame({f"{name}_fired": False, f"{name}_score": 0.0,
                                       f"{name}_reason": f"abstained: {type(e).__name__}"}, index=w.index))
            ctx.notes.append(f"{name} abstained: {type(e).__name__}: {e}")
    votes = pd.concat(parts, axis=1)
    if "residual_templates" not in votes:
        votes["residual_templates"] = [[] for _ in range(len(votes))]
    return {"empty": False, "votes": votes, "windows": w, "texts": texts, "levels": levels,
            "window_s": feats["window_s"]}
