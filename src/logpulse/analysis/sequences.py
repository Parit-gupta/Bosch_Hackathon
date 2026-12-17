"""Session-level detection (ARCHITECTURE.md §5): one session = all events sharing a key (OpenStack instance,
HDFS block). Fitted on sessions that start inside the baseline, never on labels.

D1s robust z on the session's slowest operation (max latency) and its error count, beyond the baseline 99.5th pct.
D2s templates never seen in baseline sessions (weighted by level).
D3s PCA reconstruction error on the session's counts of known templates.
D5  n-gram next-event model with backoff (history 10, top-9) and begin/end-of-session tokens: an event the model
    did not expect, or a session that ends where normal sessions don't.
A session is anomalous with >= 2 votes, or D1s alone with |z| >= 6 (the same rule as windows).
"""
from __future__ import annotations

import json
from collections import Counter, defaultdict

import numpy as np
import pandas as pd

from .. import verifier
from . import detectors

BOS, EOS = "<start>", "<end>"
MIN_BASE_SESSIONS = 10
MAD_K = 1.4826


class NGramModel:
    """Next-event model: counts of what follows each context of 1..h previous events."""

    def __init__(self, history: int = 10, topk: int = 9):
        self.h, self.k = history, topk
        self.next: dict[tuple, Counter] = defaultdict(Counter)

    def fit(self, seqs: list[list[str]]) -> "NGramModel":
        for s in seqs:
            s2 = [BOS] + s + [EOS]
            for i in range(1, len(s2)):
                for length in range(1, min(self.h, i) + 1):
                    self.next[tuple(s2[i - length:i])][s2[i]] += 1
        return self

    def expected(self, hist: list[str]) -> list[str]:
        for length in range(min(self.h, len(hist)), 0, -1):
            c = self.next.get(tuple(hist[-length:]))
            if c:
                return [e for e, _ in c.most_common(self.k)]
        return []

    def misses(self, seq: list[str], check_start: bool = True, check_end: bool = True) -> list[tuple]:
        """Return [(position, actual, top-3 expected)] for every event outside the model's top-k."""
        s2 = ([BOS] if check_start else []) + seq + ([EOS] if check_end else [])
        out = []
        for i in range(1, len(s2)):
            exp = self.expected(s2[:i])
            if s2[i] not in exp:
                pos = i - 1 if check_start else i
                out.append((pos, s2[i], exp[:3]))
        return out


def _session_d1(s: pd.DataFrame, base: np.ndarray, cfg: dict) -> tuple[list[list], list[float]]:
    thr = float(cfg["detectors"]["z_threshold"])
    signals: list[list] = [[] for _ in range(len(s))]
    maxz = [0.0] * len(s)
    # errors counted from levels the program wrote (guessed levels never vote)
    err_col = "n_error_explicit" if "n_error_explicit" in s else "n_error"
    for metric, col, floor, min_value in (("max_latency_ms", "max_latency_ms", None, None),
                                          ("n_error", err_col, 1.0, 2)):
        b = s.loc[base, col].dropna()
        if len(b) < MIN_BASE_SESSIONS:
            continue
        med = float(b.median())
        scale = max(MAD_K * float((b - med).abs().median()), floor if floor is not None else max(1.0, 0.05 * med))
        hi = float(b.quantile(0.995))
        z = (s[col] - med) / scale
        hit = (z >= thr) & (s[col] > hi)
        if min_value is not None:
            hit &= s[col] >= min_value
        for i in np.flatnonzero(hit.fillna(False).to_numpy()):
            zi = float(z.iloc[i])
            signals[i].append({"metric": metric, "observed": round(float(s[col].iloc[i]), 4),
                               "baseline": round(med, 4), "z": round(zi, 2)})
            maxz[i] = max(maxz[i], abs(zi))
    return signals, maxz


def _miss_text(m: tuple, texts: dict) -> str:
    pos, actual, exp = m
    exp_s = ", ".join(exp) if exp else "nothing (context never seen in normal sessions)"
    if actual == EOS:
        return f"session ended after event {pos} where normal sessions continue (expected {exp_s})"
    return f"unexpected {actual} '{(texts.get(actual) or '')[:50]}' at event {pos + 1} (expected {exp_s})"


def _evidence(con, session_id: str, miss_pos: list[int], k_max: int) -> list[dict]:
    ev = con.execute("""SELECT source_file, line_no, level, latency_ms FROM events WHERE session_id = ?
                        ORDER BY ts, line_no""", [session_id]).fetchall()
    if not ev:
        return []
    picks: list[int] = []
    for p in miss_pos:
        picks.append(min(max(p, 0), len(ev) - 1))
    lat = sorted((i for i, r in enumerate(ev) if r[3] is not None), key=lambda i: -ev[i][3])[:2]
    errs = [i for i, r in enumerate(ev) if r[2] in ("ERROR", "FATAL")][:3]
    picks += lat + errs + [0, len(ev) - 1] + list(range(len(ev)))
    order = list(dict.fromkeys(picks))[:k_max]
    return [{"file": ev[i][0], "line": int(ev[i][1])} for i in order]  # priority order: most telling first


def detect(ctx, feats: dict) -> tuple[list[dict], dict]:
    """Return (anomaly records without ids, summary)."""
    s = feats.get("sessions")
    if feats.get("empty") or s is None or s.empty:
        return [], {"n_sessions": 0, "note": "no session key (block / instance id) in these logs"}
    cfg = ctx.settings
    s = s.reset_index(drop=True)
    base = s["in_baseline"].fillna(False).astype(bool).to_numpy()
    summary = {"n_sessions": int(len(s)), "baseline_sessions": int(base.sum())}
    if base.sum() < MIN_BASE_SESSIONS:
        summary["note"] = f"abstained: only {int(base.sum())} sessions start inside the baseline"
        return [], summary

    meta = ctx.q("""SELECT session_id, max(latency_ms) AS max_latency_ms, mode(source_file) AS source_file,
                           count(*) FILTER (WHERE level IN ('ERROR', 'FATAL') AND NOT coalesce(level_inferred, false))
                               AS n_error_explicit
                    FROM events WHERE session_id IS NOT NULL GROUP BY 1""")
    bounds = ctx.q("SELECT source_file, min(ts) AS f0, max(ts) AS f1 FROM events GROUP BY 1")
    s = s.merge(meta, on="session_id", how="left").merge(bounds, on="source_file", how="left")
    pad = pd.Timedelta(seconds=float(feats["window_s"]))
    trunc_start = ((s["start_ts"] - s["f0"]) < pad).to_numpy()  # may have started before the file did
    trunc_end = ((s["f1"] - s["end_ts"]) < pad).to_numpy()  # may continue after the file ends
    # a session that spans a time when the whole system logged nothing (a collection gap) is incomplete:
    # its middle is missing, so its sequence and template mix are not judged
    wms = int(float(feats["window_s"]) * 1000)
    active = np.unique(ctx.q(f"SELECT DISTINCT CAST(floor(epoch_ms(ts) / {wms}) AS BIGINT) AS b FROM events")["b"])
    epoch, ms = pd.Timestamp(0), pd.Timedelta(milliseconds=1)
    b0 = (((s["start_ts"] - epoch) // ms) // wms).to_numpy(dtype=np.int64)
    b1 = (((s["end_ts"] - epoch) // ms) // wms).to_numpy(dtype=np.int64)
    n_active = np.searchsorted(active, b1, side="right") - np.searchsorted(active, b0, side="left")
    gapped = n_active < (b1 - b0 + 1)
    summary["gapped_sessions"] = int(gapped.sum())
    seqs = [json.loads(x) for x in s["event_seq"]]

    levels, texts = detectors.explicit_levels(ctx)  # guessed levels never make a template severe

    # D5 sequences
    d = cfg["detectors"]
    model = NGramModel(int(d["ngram_history"]), int(d["ngram_topk"])).fit([seqs[i] for i in np.flatnonzero(base)])
    misses = [model.misses(seq, not trunc_start[i], not trunc_end[i]) for i, seq in enumerate(seqs)]

    # D1s, D2s, D3s on a session x template matrix
    sig, maxz = _session_d1(s, base, cfg)
    mat = pd.DataFrame([Counter(x) for x in seqs]).fillna(0).astype(int)
    frame = pd.DataFrame({"in_baseline": base, "n_logs": s["n_events"].to_numpy()})
    base_counts = mat[base].sum(axis=0)
    d2 = detectors._d2(frame, mat, base_counts, levels, texts, cfg)
    known = base_counts[base_counts > 0].index
    try:
        d3 = detectors._d3(frame, mat[known], cfg)
    except Exception as e:
        d3 = pd.DataFrame({"D3_fired": False, "D3_score": 0.0, "D3_reason": f"abstained: {type(e).__name__}"},
                          index=frame.index)

    min_votes = int(cfg["fusion"]["min_votes"])
    zext = float(d["z_extreme"])
    fired_count = {"D1": 0, "D2": 0, "D3": 0, "D5": 0}
    records = []
    for i in range(len(s)):
        f1 = bool(sig[i])
        f2, f3, f5 = (False, False, False) if gapped[i] else (
            bool(d2.at[i, "D2_fired"]), bool(d3.at[i, "D3_fired"]), bool(misses[i]))
        for name, f in (("D1", f1), ("D2", f2), ("D3", f3), ("D5", f5)):
            fired_count[name] += int(f)
        n = f1 + f2 + f3 + f5
        strong = f2 and bool(d2.at[i, "D2_strong"])  # a never-seen FATAL message type in this session
        if not (n >= min_votes or (f1 and maxz[i] >= zext) or strong):
            continue
        votes = {
            "D1": {"fired": f1, "score": round(maxz[i], 3), "reason": "; ".join(
                f"{x['metric']} {x['observed']:.4g} vs baseline {x['baseline']:.4g} (z {x['z']:.1f})" for x in sig[i])},
            "D2": {"fired": f2, "score": float(d2.at[i, "D2_score"]), "reason": d2.at[i, "D2_reason"]},
            "D3": {"fired": f3, "score": float(d3.at[i, "D3_score"]), "reason": d3.at[i, "D3_reason"]},
            "D5": {"fired": f5, "score": float(len(misses[i])),
                   "reason": (_miss_text(misses[i][0], texts) + (f" (+{len(misses[i]) - 1} more)"
                                                                if len(misses[i]) > 1 else "")) if f5 else ""},
        }
        fired = [k for k, v in votes.items() if v["fired"]]
        ev = _evidence(ctx.con, s.at[i, "session_id"], [m[0] for m in misses[i]][:3], int(cfg["evidence"]["max_lines"]))
        review, why = verifier.evidence_gate(len(ev), len(fired), maxz[i], cfg, strong=strong)
        severity = "high" if len(fired) >= 3 or maxz[i] >= 10 else (
            "medium" if len(fired) == 2 or maxz[i] >= zext or strong else "low")
        reason = f"session {s.at[i, 'session_id']} ({int(s.at[i, 'n_events'])} events): " + " | ".join(
            f"{k}: {votes[k]['reason']}" for k in fired if votes[k]["reason"])
        if review:
            reason += f" Needs human review: {why}."
        counts = Counter(seqs[i])
        records.append({
            "service": s.at[i, "service"], "window_start": s.at[i, "start_ts"].to_pydatetime(),
            "window_end": s.at[i, "end_ts"].to_pydatetime(), "scope": "session", "session_id": s.at[i, "session_id"],
            "detectors": json.dumps(fired), "votes": json.dumps(votes),
            "score": round(len(fired) + min(maxz[i], 30.0) / 10.0, 3), "severity": severity,
            "signals": json.dumps(sig[i]), "is_normal_spike": False, "reason": reason, "needs_review": review,
            "evidence_line_nos": json.dumps(ev),
            "top_templates": json.dumps([{"template_id": t, "count": c, "template": (texts.get(t) or "")[:200]}
                                         for t, c in counts.most_common(3)]),
        })
    summary.update({"fired": fired_count, "anomalies": len(records)})
    return records, summary
