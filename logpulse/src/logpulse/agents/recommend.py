"""PART 3: Day 2 Playbook Recommendation Engine.

Maps anomaly_category and evidence message/template patterns via configs/playbooks.yaml
into strictly separated:
  - verified_actions (verified=true, documented runbook/CVE/official guide basis)
  - general_suggestions (verified=false, operational best-practice hints)
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pandas as pd
import pyarrow.parquet as pq
import yaml

from logpulse.common.io import CONFIGS_DIR, PROCESSED_DIR

DATASETS = ("hdfs", "openstack", "apache", "linux")
DAY2_DIR = PROCESSED_DIR / "day2"


def _load_playbooks() -> list[dict[str, Any]]:
    with (CONFIGS_DIR / "playbooks.yaml").open("r", encoding="utf-8") as f:
        return yaml.safe_load(f).get("playbooks", [])


def recommend_actions(
    anomaly_id: str,
    dataset_name: str | None = None,
    processed_root: Path = PROCESSED_DIR,
    save_output: bool = False,
) -> dict[str, Any]:
    """Return verified playbook actions and general suggestions grounded in anomaly evidence."""
    ds = dataset_name or anomaly_id.split(":", 1)[0].strip().lower()
    if ds not in DATASETS:
        raise ValueError(f"Invalid dataset '{ds}' for anomaly_id='{anomaly_id}'.")

    ds_dir = processed_root / ds
    anom_df = pq.read_table(ds_dir / "anomaly_results.parquet").to_pandas()
    ev_df = pq.read_table(ds_dir / "evidence_records.parquet").to_pandas()

    target_rows = anom_df[anom_df["anomaly_id"].astype(str) == anomaly_id]
    if target_rows.empty:
        return {
            "found": False,
            "dataset_name": ds,
            "anomaly_id": anomaly_id,
            "error": f"No supporting evidence found for anomaly_id '{anomaly_id}'.",
            "verified_actions": [],
            "general_suggestions": [],
            "evidence_ids": [],
        }

    row = target_rows.iloc[0]
    cat = str(row["anomaly_category"])
    ev_sub = ev_df[ev_df["anomaly_id"].astype(str) == anomaly_id].sort_values("rank")
    ev_ids = ev_sub["evidence_id"].astype(str).tolist()
    evidence_text = " ".join(ev_sub["message"].astype(str).tolist() + [str(row["explanation"])])

    playbooks = _load_playbooks()
    matched_pbs: list[str] = []
    verified_actions: list[dict[str, Any]] = []
    general_suggestions: list[dict[str, Any]] = []
    seen_actions: set[str] = set()

    for pb in playbooks:
        if ds not in pb.get("datasets", []):
            continue
        cat_match = cat in pb.get("match_categories", [])
        pat = pb.get("match_pattern", "")
        pat_match = bool(pat and re.search(pat, evidence_text, re.IGNORECASE))
        if not (cat_match or pat_match):
            continue

        matched_pbs.append(str(pb["id"]))
        for act in pb.get("actions", []):
            text = str(act["action"])
            if text in seen_actions:
                continue
            seen_actions.add(text)
            entry = {
                "playbook_id": str(pb["id"]),
                "action": text,
                "basis": str(act["basis"]),
                "verified": bool(act["verified"]),
                "risk_of_action": str(act["risk_of_action"]),
                "evidence_ids": ev_ids,
            }
            if entry["verified"]:
                verified_actions.append(entry)
            else:
                general_suggestions.append(entry)

    out = {
        "found": True,
        "dataset_name": ds,
        "anomaly_id": anomaly_id,
        "anomaly_category": cat,
        "risk_level": str(row["risk_level"]),
        "matched_playbooks": matched_pbs,
        "evidence_ids": ev_ids,
        "verified_actions": verified_actions,
        "general_suggestions": general_suggestions,
    }

    if save_output:
        DAY2_DIR.mkdir(parents=True, exist_ok=True)
        safe_id = re.sub(r"[^A-Za-z0-9_.-]+", "_", anomaly_id)
        (DAY2_DIR / f"recommend_{safe_id}.json").write_text(json.dumps(out, indent=2), encoding="utf-8")

    return out
