"""PART 1: Day 2 RCA Investigator Agent.

Correlates anomalies strictly within ONE dataset using real shared evidence
(entity_id, service_or_component, +-N minutes window), builds a NetworkX
evidence graph exported as JSON nodes/edges, identifies the earliest deviating
event per entity, and outputs likely contributing events with confidence,
evidence_ids, dependency context (explicitly labelled assumed), and explicit
'what we cannot conclude' boundaries.
"""

from __future__ import annotations

import json
import re
from datetime import timedelta
from pathlib import Path
from typing import Any

import networkx as nx
import pandas as pd
import pyarrow.parquet as pq
import yaml

from logpulse.common.io import CONFIGS_DIR, PROCESSED_DIR

DATASETS = ("hdfs", "openstack", "apache", "linux")
DAY2_DIR = PROCESSED_DIR / "day2"


def _load_yaml(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def _safe_ts(val: Any) -> pd.Timestamp | None:
    if val is None or pd.isna(val):
        return None
    return pd.Timestamp(val)


def _sanitize_filename(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", name)


def _infer_dataset_from_anomaly_id(anomaly_id: str) -> str | None:
    prefix = anomaly_id.split(":", 1)[0].strip().lower()
    if prefix in DATASETS:
        return prefix
    for ds in DATASETS:
        if anomaly_id.startswith(f"{ds}_"):
            return ds
    return None


def investigate_anomaly(
    anomaly_id: str,
    dataset_name: str | None = None,
    window_minutes: int | None = None,
    processed_root: Path = PROCESSED_DIR,
    save_output: bool = False,
) -> dict[str, Any]:
    """Run single-dataset RCA investigation for a flagged anomaly_id."""
    ds = dataset_name or _infer_dataset_from_anomaly_id(anomaly_id)
    if ds not in DATASETS:
        raise ValueError(f"Cannot infer valid dataset for anomaly_id='{anomaly_id}'. Specify dataset_name in {DATASETS}.")

    ds_dir = processed_root / ds
    anom_df = pq.read_table(ds_dir / "anomaly_results.parquet").to_pandas()
    ev_df = pq.read_table(ds_dir / "evidence_records.parquet").to_pandas()

    target_rows = anom_df[anom_df["anomaly_id"].astype(str) == anomaly_id]
    if target_rows.empty:
        return {
            "found": False,
            "dataset_name": ds,
            "anomaly_id": anomaly_id,
            "error": f"No supporting evidence found: anomaly_id '{anomaly_id}' does not exist in {ds}.",
        }

    target = target_rows.iloc[0]
    risk_cfg = _load_yaml(CONFIGS_DIR / "risk.yaml")
    dep_cfg = _load_yaml(CONFIGS_DIR / "dependencies.yaml")

    n_min = int(window_minutes or risk_cfg["rca"]["default_window_minutes"].get(ds, 15))
    max_cand = int(risk_cfg["rca"].get("max_candidates", 40))

    target_ts = _safe_ts(target["timestamp"])
    target_ent = None if pd.isna(target["entity_id"]) else str(target["entity_id"])
    target_comp = None if pd.isna(target["service_or_component"]) else str(target["service_or_component"])

    # Strictly filter within THIS dataset only
    cand_df = anom_df.copy()
    cand_df["_ts"] = pd.to_datetime(cand_df["timestamp"], errors="coerce")

    same_ent = (
        (cand_df["entity_id"].astype(str) == target_ent)
        if target_ent is not None
        else pd.Series(False, index=cand_df.index)
    )
    same_comp = (
        (cand_df["service_or_component"].astype(str) == target_comp)
        if target_comp is not None
        else pd.Series(False, index=cand_df.index)
    )
    if target_ts is not None:
        in_win = (cand_df["_ts"] >= target_ts - timedelta(minutes=n_min)) & (
            cand_df["_ts"] <= target_ts + timedelta(minutes=n_min)
        )
    else:
        in_win = pd.Series(False, index=cand_df.index)

    # Require same entity OR in time window (same_comp also bounded to +-6*N min when timestamps exist)
    if target_ts is not None:
        comp_win = same_comp & (cand_df["_ts"] >= target_ts - timedelta(minutes=n_min * 4)) & (
            cand_df["_ts"] <= target_ts + timedelta(minutes=n_min * 4)
        )
        matched = cand_df[(cand_df["anomaly_id"].astype(str) == anomaly_id) | same_ent | in_win | comp_win].copy()
    else:
        matched = cand_df[(cand_df["anomaly_id"].astype(str) == anomaly_id) | same_ent | same_comp].copy()

    # Keep target always included + top candidates sorted by proximity & score
    matched["_is_target"] = matched["anomaly_id"].astype(str) == anomaly_id
    matched["_tdiff"] = (
        (matched["_ts"] - target_ts).abs().dt.total_seconds().fillna(1e9) if target_ts is not None else 0.0
    )
    matched = matched.sort_values(["_is_target", "_tdiff", "anomaly_score"], ascending=[False, True, False]).head(max_cand)

    rel_aids = set(matched["anomaly_id"].astype(str).tolist())
    ev_sub = ev_df[ev_df["anomaly_id"].astype(str).isin(rel_aids)].copy()
    ev_by_aid = {aid: grp.sort_values("rank") for aid, grp in ev_sub.groupby("anomaly_id")}

    # Build NetworkX evidence graph (strictly single-dataset)
    G = nx.DiGraph(dataset_name=ds, target_anomaly_id=anomaly_id)
    for _, row in matched.iterrows():
        aid = str(row["anomaly_id"])
        ent = None if pd.isna(row["entity_id"]) else str(row["entity_id"])
        comp = None if pd.isna(row["service_or_component"]) else str(row["service_or_component"])
        ts_val = _safe_ts(row["timestamp"])

        G.add_node(
            f"anomaly:{aid}",
            node_type="anomaly",
            dataset_name=ds,
            anomaly_id=aid,
            score=round(float(row["anomaly_score"]), 4),
            risk_level=str(row["risk_level"]),
            category=str(row["anomaly_category"]),
            timestamp=ts_val.isoformat() if ts_val is not None else None,
            is_target=(aid == anomaly_id),
        )

        if comp:
            comp_node = f"component:{ds}:{comp}"
            G.add_node(comp_node, node_type="component", dataset_name=ds, label=comp)
            G.add_edge(f"anomaly:{aid}", comp_node, edge_type="same-component", weight=0.7)

        if ent:
            ent_node = f"entity:{ds}:{ent}"
            G.add_node(ent_node, node_type="entity", dataset_name=ds, label=ent)
            G.add_edge(f"anomaly:{aid}", ent_node, edge_type="same-entity", weight=0.95)

        ev_rows = ev_by_aid.get(aid)
        if ev_rows is not None:
            for _, er in ev_rows.iterrows():
                tid = int(er["template_id"])
                t_node = f"template:{ds}:T{tid}"
                G.add_node(
                    t_node,
                    node_type="template",
                    dataset_name=ds,
                    template_id=tid,
                    label=f"T{tid}" if tid >= 0 else "UNSEEN(-1)",
                )
                G.add_edge(
                    f"anomaly:{aid}",
                    t_node,
                    edge_type="observed-template",
                    weight=0.8,
                    evidence_id=str(er["evidence_id"]),
                    log_id=str(er["log_id"]),
                )

    # Add same-entity, same-component, and temporal-precedes edges between anomaly nodes
    matched_list = matched.sort_values("_ts", na_position="last").to_dict("records")
    for i in range(len(matched_list)):
        a_i = matched_list[i]
        aid_i = str(a_i["anomaly_id"])
        ts_i = _safe_ts(a_i["timestamp"])
        ent_i = None if pd.isna(a_i["entity_id"]) else str(a_i["entity_id"])
        comp_i = None if pd.isna(a_i["service_or_component"]) else str(a_i["service_or_component"])
        for j in range(i + 1, len(matched_list)):
            a_j = matched_list[j]
            aid_j = str(a_j["anomaly_id"])
            ts_j = _safe_ts(a_j["timestamp"])
            ent_j = None if pd.isna(a_j["entity_id"]) else str(a_j["entity_id"])
            comp_j = None if pd.isna(a_j["service_or_component"]) else str(a_j["service_or_component"])

            shared_ent = ent_i is not None and ent_i == ent_j
            shared_comp = comp_i is not None and comp_i == comp_j
            if shared_ent:
                G.add_edge(f"anomaly:{aid_i}", f"anomaly:{aid_j}", edge_type="same-entity", weight=0.95)
            if shared_comp:
                G.add_edge(f"anomaly:{aid_i}", f"anomaly:{aid_j}", edge_type="same-component", weight=0.65)
            if ts_i is not None and ts_j is not None and ts_i < ts_j and (shared_ent or shared_comp):
                dt_s = max((ts_j - ts_i).total_seconds(), 1.0)
                w = round(min(1.0, 0.5 + 0.5 * (1.0 / (1.0 + dt_s / 300.0))), 4)
                G.add_edge(
                    f"anomaly:{aid_i}",
                    f"anomaly:{aid_j}",
                    edge_type="temporal-precedes",
                    weight=w,
                    delta_seconds=round(dt_s, 1),
                )

    # Timeline & Earliest deviating event per entity/unit
    timeline: list[dict[str, Any]] = []
    for _, er in ev_sub.sort_values(["timestamp", "rank"], na_position="last").iterrows():
        ts_e = _safe_ts(er["timestamp"])
        timeline.append(
            {
                "timestamp": ts_e.isoformat() if ts_e is not None else None,
                "anomaly_id": str(er["anomaly_id"]),
                "evidence_id": str(er["evidence_id"]),
                "log_id": str(er["log_id"]),
                "template_id": int(er["template_id"]),
                "detector_name": str(er["detector_name"]),
                "reason": str(er["reason"]),
                "message": str(er["message"])[:200],
            }
        )

    earliest_deviations: list[dict[str, Any]] = []
    for aid_k, grp in ev_sub.groupby("anomaly_id"):
        g_sorted = grp.sort_values(["timestamp", "rank"], na_position="last")
        unseen_rows = g_sorted[g_sorted["template_id"] == -1]
        first_row = unseen_rows.iloc[0] if not unseen_rows.empty else g_sorted.iloc[0]
        ts_f = _safe_ts(first_row["timestamp"])
        ent_match = matched[matched["anomaly_id"].astype(str) == str(aid_k)]
        ent_val = (
            None
            if ent_match.empty or pd.isna(ent_match.iloc[0]["entity_id"])
            else str(ent_match.iloc[0]["entity_id"])
        )
        earliest_deviations.append(
            {
                "anomaly_id": str(aid_k),
                "entity_id": ent_val,
                "timestamp": ts_f.isoformat() if ts_f is not None else None,
                "evidence_id": str(first_row["evidence_id"]),
                "log_id": str(first_row["log_id"]),
                "template_id": int(first_row["template_id"]),
                "detector_name": str(first_row["detector_name"]),
                "message": str(first_row["message"])[:200],
            }
        )
    earliest_deviations.sort(key=lambda x: (x["timestamp"] is None, x["timestamp"] or "", x["anomaly_id"]))

    # Ranked likely contributing events with explicit confidence & evidence_ids
    contributing_events: list[dict[str, Any]] = []
    for _, row in matched.iterrows():
        aid = str(row["anomaly_id"])
        ev_rows = ev_by_aid.get(aid)
        ev_ids = ev_rows["evidence_id"].astype(str).tolist() if ev_rows is not None else []
        log_ids = ev_rows["log_id"].astype(str).tolist() if ev_rows is not None else []
        if not ev_ids:
            continue
        ent_r = None if pd.isna(row["entity_id"]) else str(row["entity_id"])
        comp_r = None if pd.isna(row["service_or_component"]) else str(row["service_or_component"])
        ts_r = _safe_ts(row["timestamp"])

        rel_tags: list[str] = []
        conf = float(row["anomaly_score"]) * 0.6
        if aid == anomaly_id:
            rel_tags.append("target_anomaly_evidence")
            conf = min(1.0, 0.5 + 0.5 * float(row["anomaly_score"]))
        if target_ent and ent_r == target_ent and aid != anomaly_id:
            rel_tags.append("same_entity")
            conf += 0.25
        if target_comp and comp_r == target_comp and aid != anomaly_id:
            rel_tags.append("same_component")
            conf += 0.15
        if ts_r is not None and target_ts is not None and ts_r < target_ts:
            rel_tags.append("temporal_precedes")
            conf += 0.10

        is_causal_seq = (
            ("same_entity" in rel_tags and "temporal_precedes" in rel_tags)
            or (aid == anomaly_id and len(ev_ids) >= 1)
        )
        finding_label = (
            "likely contributing event (temporal + shared entity sequence)"
            if (is_causal_seq and aid != anomaly_id)
            else ("primary anomaly event" if aid == anomaly_id else "likely contributing event (co-occurring in window/component)")
        )

        contributing_events.append(
            {
                "anomaly_id": aid,
                "label": finding_label,
                "entity_id": ent_r,
                "service_or_component": comp_r,
                "timestamp": ts_r.isoformat() if ts_r is not None else None,
                "confidence": round(min(max(conf, 0.0), 1.0), 4),
                "relationships": rel_tags,
                "evidence_ids": ev_ids,
                "log_ids": log_ids,
                "summary": str(row["explanation"]),
            }
        )
    contributing_events.sort(key=lambda x: (-x["confidence"], x["timestamp"] or ""))

    affected_components = sorted(
        {str(c) for c in matched["service_or_component"].dropna().unique().tolist()}
    )

    dep_entry = dep_cfg.get("dependencies", {}).get(ds, {})
    graph_json = {
        "nodes": [{"id": str(n), **attrs} for n, attrs in G.nodes(data=True)],
        "edges": [{"source": str(u), "target": str(v), **attrs} for u, v, attrs in G.edges(data=True)],
    }

    cannot_conclude = [
        "Log co-occurrence or temporal precedence alone does not prove root-cause causation without external telemetry (CPU, disk I/O, network packet drops).",
        "Domain dependency edges from configs/dependencies.yaml are labelled assumed architectural context and were not discovered from raw logs.",
    ]
    if ds in ("apache", "linux"):
        cannot_conclude.append(
            f"{ds.upper()} has no ground-truth incident labels; contributing events reflect unusual behavioral co-occurrence only."
        )

    out = {
        "found": True,
        "dataset_name": ds,
        "target_anomaly": {
            "anomaly_id": anomaly_id,
            "unit_id": str(target["unit_id"]),
            "entity_id": target_ent,
            "service_or_component": target_comp,
            "timestamp": target_ts.isoformat() if target_ts is not None else None,
            "anomaly_score": round(float(target["anomaly_score"]), 4),
            "risk_level": str(target["risk_level"]),
            "anomaly_category": str(target["anomaly_category"]),
            "rule_override": bool(target["rule_override"]),
            "evidence_ids": [str(x) for x in target["evidence_ids"]],
        },
        "correlation_window_minutes": n_min,
        "timeline": timeline,
        "earliest_deviating_events": earliest_deviations[:10],
        "ranked_contributing_events": contributing_events[:15],
        "affected_components": affected_components,
        "dependency_context": {
            "note": "Architectural domain knowledge from configs/dependencies.yaml (NOT derived from logs).",
            "edges": dep_entry.get("edges", []),
        },
        "evidence_graph": graph_json,
        "what_we_cannot_conclude": cannot_conclude,
    }

    if save_output:
        DAY2_DIR.mkdir(parents=True, exist_ok=True)
        out_p = DAY2_DIR / f"rca_{_sanitize_filename(anomaly_id)}.json"
        out_p.write_text(json.dumps(out, indent=2, default=str), encoding="utf-8")

    return out
