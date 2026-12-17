"""Fusion, S5 spike classifier, episodes and evidence -> the `anomalies` table (CLAUDE.md §4).

- A window is anomalous when >= 2 detectors vote, or D1 alone has |z| >= 6.
- S5: a volume spike is *normal* when nothing else moves (rates, templates, latency, resources) and it lasts
  one window; otherwise S5 votes "anomalous spike". Normal spikes are stored too, with the reason.
- Consecutive anomalous windows of one service become one anomaly (an episode).
- Every anomaly gets 3-10 evidence lines; the Verifier's evidence gate sets needs_review.
"""
from __future__ import annotations

import json

import numpy as np
import pandas as pd

from .. import store, verifier
from . import evidence

DETECTORS = ["D1", "D2", "D3", "D4", "S5"]
RESOURCE_METRICS = {"ram_pct", "disk_pct", "vcpu_pct"}


def _spike_flags(rows: pd.DataFrame, thr: float) -> pd.DataFrame:
    vol_up = rows["signals"].apply(lambda s: any(x["metric"] == "log_volume" and x["z"] >= thr for x in s))
    other = rows["signals"].apply(lambda s: any(x["metric"] != "log_volume" for x in s))
    run_len = pd.Series(0, index=rows.index)
    for _, part in rows.groupby("service", sort=False):
        count, prev = 0, None
        idx = list(part.index)
        flags = vol_up[idx].tolist()
        lengths = [0] * len(idx)
        start = 0
        for i in range(len(idx) + 1):
            if i == len(idx) or not flags[i]:
                for j in range(start, i):
                    lengths[j] = i - start
                start = i + 1
        run_len[idx] = lengths
    normal = vol_up & ~other & ~rows["D2_fired"] & (run_len == 1)
    s5 = vol_up & ~normal
    reason = []
    for ix in rows.index:
        if not vol_up[ix]:
            reason.append("")
            continue
        sig = next(x for x in rows.at[ix, "signals"] if x["metric"] == "log_volume")
        head = f"volume {sig['observed']:.0f} lines vs baseline {sig['baseline']:.1f} (z {sig['z']:.1f})"
        if normal[ix]:
            reason.append(f"normal spike: {head}, but error/warn rates, templates, latency and resources stayed "
                          "within baseline and it lasted one window")
        else:
            moved = []
            if other[ix]:
                moved.append("other metrics moved with it")
            if rows.at[ix, "D2_fired"]:
                moved.append("new templates appeared")
            if run_len[ix] >= 2:
                moved.append(f"it persisted {int(run_len[ix])} windows")
            reason.append(f"anomalous spike: {head}; " + ", ".join(moved))
    return pd.DataFrame({"vol_up": vol_up, "is_normal_spike": normal, "S5_fired": s5, "S5_reason": reason,
                         "S5_score": np.where(s5, run_len, 0)}, index=rows.index)


def _episodes(rows: pd.DataFrame) -> list[list]:
    out = []
    for _, part in rows[rows["is_anom"]].groupby("service", sort=False):
        cur, prev = [], None
        for ix, b in zip(part.index, part["bucket"]):
            if prev is not None and b - prev > 1:
                out.append(cur)
                cur = []
            cur.append(ix)
            prev = b
        if cur:
            out.append(cur)
    return out


def _vote_json(rows: pd.DataFrame, idx: list) -> tuple[dict, list[str]]:
    votes, fired = {}, []
    for d in DETECTORS:
        f = bool(rows.loc[idx, f"{d}_fired"].any()) if f"{d}_fired" in rows else False
        scores = rows.loc[idx, f"{d}_score"] if f"{d}_score" in rows else pd.Series([0.0])
        best = scores.astype(float).idxmax() if len(scores) else idx[0]
        reasons = [r for r in rows.loc[idx, f"{d}_reason"].tolist() if r] if f"{d}_reason" in rows else []
        if d == "D1" and f and not rows.loc[idx, "d1_effective"].any():
            f = False  # only a normal-looking volume move: explained by S5
        votes[d] = {"fired": f, "score": round(float(scores.max()) if len(scores) else 0.0, 3),
                    "reason": (rows.at[best, f"{d}_reason"] if f and rows.at[best, f"{d}_reason"] else
                               (reasons[0] if reasons else ""))}
        if f:
            fired.append(d)
    return votes, fired


def _merge_signals(rows: pd.DataFrame, idx: list) -> list[dict]:
    best: dict[str, dict] = {}
    for sig in rows.loc[idx, "signals"]:
        for s in sig:
            if s["metric"] not in best or abs(s["z"]) > abs(best[s["metric"]]["z"]):
                best[s["metric"]] = s
    return sorted(best.values(), key=lambda s: -abs(s["z"]))


def _top_templates(rows: pd.DataFrame, idx: list, texts: dict, extra: list[str], k: int = 3) -> list[dict]:
    counts: dict[str, int] = {}
    for tc in rows.loc[idx, "template_counts"]:
        for t, c in json.loads(tc).items():
            counts[t] = counts.get(t, 0) + c
    order = list(dict.fromkeys(extra + sorted(counts, key=lambda t: -counts[t])))
    return [{"template_id": t, "count": counts.get(t, 0), "template": (texts.get(t) or "")[:200]} for t in order[:k]]


def fuse_and_store(ctx, det: dict, extra_records: list[dict] | None = None) -> int:
    """Write window anomalies (+ session anomalies passed in extra_records); return confirmed count."""
    if det.get("empty"):
        return _store(ctx, list(extra_records or []))
    cfg = ctx.settings
    thr = float(cfg["detectors"]["z_threshold"])
    zext = float(cfg["detectors"]["z_extreme"])
    min_votes = int(cfg["fusion"]["min_votes"])
    rows = det["windows"].join(det["votes"])
    rows = rows.join(_spike_flags(rows, thr))
    rows["d1_effective"] = rows["signals"].apply(lambda s: any(x["metric"] != "log_volume" for x in s)) | \
        (rows["vol_up"] & rows["S5_fired"])
    n_votes = (rows["d1_effective"].astype(int) + rows["D2_fired"].astype(int) + rows["D3_fired"].astype(int)
               + rows["D4_fired"].astype(int) + rows["S5_fired"].astype(int))
    rows["n_votes"] = n_votes
    strong = rows["D2_strong"].fillna(False).astype(bool) if "D2_strong" in rows else False
    rows["is_anom"] = (n_votes >= min_votes) | (rows["d1_effective"] & (rows["D1_score"] >= zext)) | strong

    ws = pd.DataFrame({"service": rows["service"], "window_start": rows["window_start"],
                       "window_end": rows["window_end"], "n_votes": n_votes.astype(int),
                       "is_anomaly": rows["is_anom"].astype(bool)})
    for d in ("D1", "D2", "D3", "D4"):
        ws[f"{d.lower()}_score"] = rows[f"{d}_score"].astype(float) if f"{d}_score" in rows else 0.0
        ws[f"{d.lower()}_fired"] = (rows["d1_effective"] & rows["D1_fired"]) if d == "D1" else             (rows[f"{d}_fired"].astype(bool) if f"{d}_fired" in rows else False)
    ctx.con.execute("DELETE FROM window_scores")
    store.insert_df(ctx.con, "window_scores", ws.reset_index(drop=True))

    window_s = float(det["window_s"])
    texts = det["texts"]
    records = []
    for idx in _episodes(rows):
        votes, fired = _vote_json(rows, idx)
        signals = _merge_signals(rows, idx)
        max_z = max([abs(s["z"]) for s in signals], default=0.0)
        new_t = list(dict.fromkeys(t for lst in rows.loc[idx, "new_templates"] for t in lst))
        resid_t = list(dict.fromkeys(t for lst in rows.loc[idx, "residual_templates"] for t in (lst or [])))
        t0 = rows.at[idx[0], "window_start"].to_pydatetime()
        t1 = rows.at[idx[-1], "window_end"].to_pydatetime()
        svc = rows.at[idx[0], "service"]
        ev = evidence.collect(ctx.con, svc, t0, t1, new_t + resid_t, signals, window_s,
                              int(cfg["evidence"]["min_lines"]), int(cfg["evidence"]["max_lines"]))
        is_strong = bool(rows.loc[idx, "D2_strong"].any()) if "D2_strong" in rows else False
        if is_strong:
            votes["D2"]["strong"] = True  # never-seen FATAL message type (the Prediction Agent's critical part)
        review, why = verifier.evidence_gate(len(ev), len(fired), max_z, cfg, strong=is_strong)
        n_det = len(fired)
        severity = "high" if n_det >= 3 or max_z >= 10 else ("medium" if n_det == 2 or max_z >= zext or is_strong
                                                             else "low")
        lasted = f" Lasted {len(idx)} window(s)." if len(idx) > 1 else ""
        reason = " | ".join(f"{d}: {votes[d]['reason']}" for d in fired if votes[d]["reason"]) + lasted
        if review:
            reason += f" Needs human review: {why}."
        records.append({
            "service": svc, "window_start": t0, "window_end": t1, "scope": "window", "session_id": None,
            "detectors": json.dumps(fired), "votes": json.dumps(votes),
            "score": round(n_det + min(max_z, 30.0) / 10.0, 3), "severity": severity,
            "signals": json.dumps(signals), "is_normal_spike": False, "reason": reason, "needs_review": review,
            "evidence_line_nos": json.dumps(ev),
            "top_templates": json.dumps(_top_templates(rows, idx, texts, new_t[:2] + resid_t[:1])),
        })
    for ix in rows.index[rows["is_normal_spike"] & ~rows["is_anom"]]:
        idx = [ix]
        votes, _ = _vote_json(rows, idx)
        votes["S5"] = {"fired": False, "score": 0.0, "reason": rows.at[ix, "S5_reason"]}
        t0, t1 = rows.at[ix, "window_start"].to_pydatetime(), rows.at[ix, "window_end"].to_pydatetime()
        ev = evidence.collect(ctx.con, rows.at[ix, "service"], t0, t1, [], [], window_s,
                              int(cfg["evidence"]["min_lines"]), int(cfg["evidence"]["max_lines"]))
        records.append({
            "service": rows.at[ix, "service"], "window_start": t0, "window_end": t1, "scope": "window",
            "session_id": None, "detectors": json.dumps(["D1"]), "votes": json.dumps(votes), "score": 0.5,
            "severity": "info", "signals": json.dumps(rows.at[ix, "signals"]), "is_normal_spike": True,
            "reason": rows.at[ix, "S5_reason"], "needs_review": False, "evidence_line_nos": json.dumps(ev),
            "top_templates": json.dumps(_top_templates(rows, idx, texts, [])),
        })
    return _store(ctx, records + list(extra_records or []))


def _baseline_too_short(ctx) -> str:
    """Too little normal data to be sure of anything: every anomaly then says so (PES rule: 'I am not sure')."""
    b = ctx.settings["baseline"]
    minutes = ctx.window_info.get("baseline_minutes")
    active = ctx.window_info.get("baseline_active_windows")
    if minutes is None:
        return ""
    if minutes < float(b.get("min_minutes", 60)) or active < int(b.get("min_windows", 20)):
        return (f"the normal period covers only {minutes:g} minutes ({active} windows with logs), too little to be "
                "sure what normal looks like")
    return ""


def _store(ctx, records: list[dict]) -> int:
    if not records:
        return 0
    short = _baseline_too_short(ctx)
    if short:
        for r in records:
            if not r["is_normal_spike"]:
                r["needs_review"] = True
                r["reason"] += f" Needs human review: {short}."
        ctx.notes.append(f"baseline too short: {short}")
    df = pd.DataFrame(records).sort_values(["window_start", "service", "scope"]).reset_index(drop=True)
    df["anomaly_id"] = [f"A-{i + 1:04d}" for i in range(len(df))]
    store.insert_df(ctx.con, "anomalies", df)
    ctx.window_info["n_normal_spikes"] = int(df["is_normal_spike"].sum())
    return int((~df["is_normal_spike"]).sum())
