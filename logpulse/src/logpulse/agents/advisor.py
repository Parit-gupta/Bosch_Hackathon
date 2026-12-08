"""PART 4: Day 2 Incident Advisor Agent (Tool-Calling LLM + Deterministic Fallback).

Guardrails:
  - Answers strictly from tool outputs; cites real evidence_ids / log_ids.
  - Never invents metrics, causes, or cross-dataset relationships.
  - Returns 'No supporting evidence found' when evidence is absent or out of scope.
  - Works offline/without API keys via a deterministic template orchestrator using the exact same tools.
"""

from __future__ import annotations

import json
import os
import re
import urllib.request
from pathlib import Path
from typing import Any

import pandas as pd
import pyarrow.parquet as pq

from logpulse.agents.rca import investigate_anomaly
from logpulse.agents.recommend import recommend_actions
from logpulse.agents.risk import compute_entity_risk_scores, forecast_metric_threshold
from logpulse.common.io import PROCESSED_DIR

DATASETS = ("hdfs", "openstack", "apache", "linux")


class IncidentAdvisorAgent:
    """Tool-augmented Incident Advisor with configurable LLM and deterministic fallback."""

    def __init__(
        self,
        processed_root: Path = PROCESSED_DIR,
        provider: str | None = None,
        model: str | None = None,
    ) -> None:
        self.processed_root = Path(processed_root)
        self.provider = (provider or os.environ.get("LOGPULSE_LLM_PROVIDER", "")).strip().lower()
        self.model = model or os.environ.get("LOGPULSE_LLM_MODEL", "gpt-4o-mini")

    # ------------------------------------------------------------------
    # Tool implementations (deterministic, read-only)
    # ------------------------------------------------------------------
    def list_anomalies(
        self,
        dataset: str,
        risk_level: str | None = None,
        limit: int = 20,
    ) -> dict[str, Any]:
        if dataset not in DATASETS:
            return {"error": f"Unknown dataset '{dataset}'"}
        df = pq.read_table(self.processed_root / dataset / "anomaly_results.parquet").to_pandas()
        if risk_level:
            df = df[df["risk_level"].astype(str).str.lower() == risk_level.lower()]
        df = df.sort_values(["anomaly_score", "rule_override"], ascending=[False, False]).head(limit)
        rows = [
            {
                "anomaly_id": str(r["anomaly_id"]),
                "unit_id": str(r["unit_id"]),
                "entity_id": None if pd.isna(r["entity_id"]) else str(r["entity_id"]),
                "service_or_component": None if pd.isna(r["service_or_component"]) else str(r["service_or_component"]),
                "timestamp": None if pd.isna(r["timestamp"]) else str(r["timestamp"]),
                "anomaly_score": round(float(r["anomaly_score"]), 4),
                "risk_level": str(r["risk_level"]),
                "anomaly_category": str(r["anomaly_category"]),
                "evidence_ids": [str(x) for x in r["evidence_ids"]],
            }
            for _, r in df.iterrows()
        ]
        return {"dataset_name": dataset, "count": len(rows), "anomalies": rows}

    def get_anomaly(self, anomaly_id: str, dataset: str | None = None) -> dict[str, Any]:
        ds = dataset or anomaly_id.split(":", 1)[0].strip().lower()
        if ds not in DATASETS:
            return {"found": False, "error": f"No supporting evidence found for '{anomaly_id}'."}
        df = pq.read_table(self.processed_root / ds / "anomaly_results.parquet").to_pandas()
        sub = df[df["anomaly_id"].astype(str) == anomaly_id]
        if sub.empty:
            return {"found": False, "dataset_name": ds, "error": f"No supporting evidence found for '{anomaly_id}'."}
        r = sub.iloc[0]
        return {
            "found": True,
            "dataset_name": ds,
            "anomaly_id": str(r["anomaly_id"]),
            "unit_id": str(r["unit_id"]),
            "entity_id": None if pd.isna(r["entity_id"]) else str(r["entity_id"]),
            "service_or_component": None if pd.isna(r["service_or_component"]) else str(r["service_or_component"]),
            "timestamp": None if pd.isna(r["timestamp"]) else str(r["timestamp"]),
            "anomaly_score": round(float(r["anomaly_score"]), 4),
            "risk_level": str(r["risk_level"]),
            "anomaly_category": str(r["anomaly_category"]),
            "rule_override": bool(r["rule_override"]),
            "explanation": str(r["explanation"]),
            "evidence_ids": [str(x) for x in r["evidence_ids"]],
        }

    def get_evidence(self, anomaly_id: str, dataset: str | None = None) -> dict[str, Any]:
        ds = dataset or anomaly_id.split(":", 1)[0].strip().lower()
        if ds not in DATASETS:
            return {"found": False, "records": [], "error": f"No supporting evidence found for '{anomaly_id}'."}
        ev = pq.read_table(self.processed_root / ds / "evidence_records.parquet").to_pandas()
        sub = ev[ev["anomaly_id"].astype(str) == anomaly_id].sort_values("rank")
        if sub.empty:
            return {"found": False, "dataset_name": ds, "records": [], "error": f"No supporting evidence found for '{anomaly_id}'."}
        recs = [
            {
                "evidence_id": str(r["evidence_id"]),
                "log_id": str(r["log_id"]),
                "timestamp": None if pd.isna(r["timestamp"]) else str(r["timestamp"]),
                "template_id": int(r["template_id"]),
                "detector_name": str(r["detector_name"]),
                "reason": str(r["reason"]),
                "message": str(r["message"]),
            }
            for _, r in sub.iterrows()
        ]
        return {"found": True, "dataset_name": ds, "anomaly_id": anomaly_id, "records": recs}

    def get_rca(self, anomaly_id: str, dataset: str | None = None) -> dict[str, Any]:
        return investigate_anomaly(anomaly_id, dataset_name=dataset, processed_root=self.processed_root)

    def get_risk(self, dataset: str, unit_id: str | None = None, limit: int = 10) -> dict[str, Any]:
        return compute_entity_risk_scores(dataset, unit_id=unit_id, limit=limit, processed_root=self.processed_root)

    def get_recommendations(self, anomaly_id: str, dataset: str | None = None) -> dict[str, Any]:
        return recommend_actions(anomaly_id, dataset_name=dataset, processed_root=self.processed_root)

    def query_logs(
        self,
        dataset: str,
        template_id: int | None = None,
        entity_id: str | None = None,
        text_contains: str | None = None,
        start_ts: str | None = None,
        end_ts: str | None = None,
        limit: int = 25,
    ) -> dict[str, Any]:
        if dataset not in DATASETS:
            return {"found": False, "rows": [], "error": f"Unknown dataset '{dataset}'."}
        ds_dir = self.processed_root / dataset
        parts_dir = ds_dir / "structured_logs_parts"
        single_p = ds_dir / "structured_logs.parquet"
        cols = ["log_id", "timestamp", "service_or_component", "level_norm", "entity_id", "template_id", "message"]

        if parts_dir.exists():
            paths = sorted(parts_dir.glob("part_*.parquet"))
            source_scope = "structured_logs_parts"
        elif single_p.exists():
            paths = [single_p]
            source_scope = "structured_logs.parquet"
        else:
            # Lightweight clone fallback: search evidence_records.parquet
            ev = pq.read_table(ds_dir / "evidence_records.parquet").to_pandas()
            if template_id is not None:
                ev = ev[ev["template_id"] == int(template_id)]
            if text_contains:
                ev = ev[ev["message"].astype(str).str.contains(text_contains, case=False, na=False)]
            ev = ev.head(limit)
            rows = [
                {
                    "log_id": str(r["log_id"]),
                    "evidence_id": str(r["evidence_id"]),
                    "timestamp": None if pd.isna(r["timestamp"]) else str(r["timestamp"]),
                    "template_id": int(r["template_id"]),
                    "message": str(r["message"]),
                }
                for _, r in ev.iterrows()
            ]
            return {"found": len(rows) > 0, "dataset_name": dataset, "source": "evidence_records.parquet", "rows": rows}

        collected: list[dict[str, Any]] = []
        t0 = pd.Timestamp(start_ts) if start_ts else None
        t1 = pd.Timestamp(end_ts) if end_ts else None

        for p in paths:
            df = pq.read_table(p, columns=cols).to_pandas()
            if template_id is not None:
                df = df[df["template_id"] == int(template_id)]
            if entity_id:
                df = df[df["entity_id"].astype(str) == entity_id]
            if text_contains:
                df = df[df["message"].astype(str).str.contains(text_contains, case=False, na=False)]
            if t0 is not None:
                df = df[pd.to_datetime(df["timestamp"], errors="coerce") >= t0]
            if t1 is not None:
                df = df[pd.to_datetime(df["timestamp"], errors="coerce") <= t1]

            for _, r in df.head(limit - len(collected)).iterrows():
                collected.append(
                    {
                        "log_id": str(r["log_id"]),
                        "timestamp": None if pd.isna(r["timestamp"]) else str(r["timestamp"]),
                        "service_or_component": None if pd.isna(r["service_or_component"]) else str(r["service_or_component"]),
                        "level_norm": None if pd.isna(r["level_norm"]) else str(r["level_norm"]),
                        "entity_id": None if pd.isna(r["entity_id"]) else str(r["entity_id"]),
                        "template_id": int(r["template_id"]),
                        "message": str(r["message"]),
                    }
                )
            if len(collected) >= limit:
                break

        return {"found": len(collected) > 0, "dataset_name": dataset, "source": source_scope, "rows": collected}

    def get_model_comparison(self, dataset: str) -> dict[str, Any]:
        if dataset not in DATASETS:
            return {"error": f"Unknown dataset '{dataset}'"}
        ev = json.loads((self.processed_root / dataset / "evaluation_report.json").read_text(encoding="utf-8"))
        return {
            "dataset_name": dataset,
            "fusion_mode": ev.get("fusion_mode"),
            "operating_threshold": ev.get("operating_threshold"),
            "ml_ablation_and_selection": ev.get("ml_ablation_and_selection"),
            "v1_vs_v2_comparison": ev.get("v1_vs_v2_comparison"),
            "supervised_reference": ev.get("supervised_reference"),
            "ensemble_vs_single_detectors_test_table": ev.get("ensemble_vs_single_detectors_test_table"),
        }

    # ------------------------------------------------------------------
    # LLM + Deterministic Orchestration
    # ------------------------------------------------------------------
    def _extract_nl_query_filters(self, question: str) -> dict[str, Any]:
        """Map natural-language log questions to structured query_logs filters."""
        filters: dict[str, Any] = {}
        m_blk = re.search(r"\b(blk_-?\d+)\b", question)
        m_uuid = re.search(r"\b([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\b", question)
        m_tid = re.search(r"\bT(\d+)\b|template[_\s]*id\s*[:=]?\s*(-?\d+)", question, re.IGNORECASE)
        if m_blk:
            filters["entity_id"] = m_blk.group(1)
        elif m_uuid:
            filters["entity_id"] = m_uuid.group(1)
        if m_tid:
            filters["template_id"] = int(m_tid.group(1) or m_tid.group(2))
        for kw in ("exception", "interrupted", "gethostbyname", "mod_jk", "timeout", "oom", "killed"):
            if kw in question.lower():
                filters["text_contains"] = kw
                break
        return filters

    def _try_llm_synthesis(self, question: str, tool_context: dict[str, Any]) -> str | None:
        """Optional tool-grounded LLM explanation using env vars; returns None on missing key or error."""
        if self.provider == "openai" and os.environ.get("OPENAI_API_KEY"):
            try:
                payload = {
                    "model": self.model,
                    "temperature": 0.0,
                    "messages": [
                        {
                            "role": "system",
                            "content": (
                                "You are the LogPulse Incident Advisor. Answer ONLY from the provided JSON tool results. "
                                "Always cite evidence_ids and log_ids. Never invent metrics, causes, or cross-dataset links. "
                                "If evidence is missing, say 'No supporting evidence found'."
                            ),
                        },
                        {"role": "user", "content": f"Question: {question}\n\nTool Results:\n{json.dumps(tool_context, default=str)[:12000]}"},
                    ],
                }
                req = urllib.request.Request(
                    "https://api.openai.com/v1/chat/completions",
                    data=json.dumps(payload).encode("utf-8"),
                    headers={
                        "Content-Type": "application/json",
                        "Authorization": f"Bearer {os.environ['OPENAI_API_KEY']}",
                    },
                )
                with urllib.request.urlopen(req, timeout=15) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                return data["choices"][0]["message"]["content"]
            except Exception:
                return None
        return None

    def answer_question(
        self,
        question: str,
        dataset: str | None = None,
        anomaly_id: str | None = None,
    ) -> dict[str, Any]:
        """Answer an incident question strictly via tools, with deterministic offline fallback."""
        q_low = question.lower()
        tool_calls: list[dict[str, Any]] = []
        evidence_ids: list[str] = []

        def _record(name: str, args: dict[str, Any], result: Any) -> Any:
            tool_calls.append({"tool": name, "args": args})
            return result

        # Guardrail 1: Refuse cross-dataset correlation requests explicitly
        mentioned_ds = [d for d in DATASETS if d in q_low]
        if len(mentioned_ds) >= 2 and any(w in q_low for w in ("link", "correlate", "cause", "caused", "across")):
            return {
                "answer": (
                    f"No supporting evidence found: datasets ({', '.join(d.upper() for d in mentioned_ds)}) "
                    "are strictly isolated pipelines in LogPulse. Correlating or linking events across unrelated datasets is unsupported."
                ),
                "mode": "deterministic_fallback",
                "tool_calls": tool_calls,
                "evidence_ids": [],
                "refused": True,
            }

        # Guardrail 2: Refuse telemetry not present in logs (e.g., CPU/RAM on HDFS/Apache) or timestamped failure prediction
        if any(w in q_low for w in ("cpu usage", "ram usage", "exact minute it will crash", "predict exact failure time")):
            return {
                "answer": (
                    "No supporting evidence found: LogPulse Day 2 surfaces early-warning indicators and indicative forecasts only; "
                    "exact crash-time predictions and missing hardware CPU/RAM telemetry are not present in the logs."
                ),
                "mode": "deterministic_fallback",
                "tool_calls": tool_calls,
                "evidence_ids": [],
                "refused": True,
            }

        # Detect anomaly_id from question if not explicitly supplied
        if anomaly_id is None:
            m_aid = re.search(r"\b((?:hdfs|openstack|apache|linux):[^\s,;]+)", question)
            if m_aid:
                anomaly_id = m_aid.group(1)

        if len(mentioned_ds) == 1 and anomaly_id is None:
            ds = mentioned_ds[0]
        else:
            ds = dataset or (anomaly_id.split(":", 1)[0].lower() if anomaly_id and ":" in anomaly_id else None)
            if ds is None and mentioned_ds:
                ds = mentioned_ds[0]
            if ds is None:
                ds = "hdfs"

        # If asking about model comparison / ablation (and not investigating a specific anomaly_id)
        if anomaly_id is None and any(
            w in q_low for w in ("model comparison", "ablation", "v1 vs v2", "lightgbm", "ecod", "hbos", "lof")
        ):
            mc = _record("get_model_comparison", {"dataset": ds}, self.get_model_comparison(ds))
            v1v2 = mc.get("v1_vs_v2_comparison") or {}
            kept = (mc.get("ml_ablation_and_selection") or {}).get("kept_ml_detectors", [])
            dropped = (mc.get("ml_ablation_and_selection") or {}).get("dropped_ml_detectors", [])
            answer = (
                f"**{ds.upper()} Model Comparison** (`fusion_mode={mc.get('fusion_mode')}`, threshold=`{mc.get('operating_threshold')}`):\n"
                f"- **Kept ML detectors:** {kept}\n"
                f"- **Dropped ML detectors:** {dropped}\n"
                f"- **v1 vs v2 summary:** `{json.dumps(v1v2)}`"
            )
            return {
                "answer": answer,
                "mode": "deterministic_fallback",
                "tool_calls": tool_calls,
                "evidence_ids": [],
                "refused": False,
                "tool_payload": mc,
            }

        # If no anomaly_id supplied, try NL log query or pick top anomaly in dataset
        nl_filters = self._extract_nl_query_filters(question)
        if anomaly_id is None and nl_filters and any(w in q_low for w in ("find", "search", "query", "show logs", "logs with")):
            qres = _record("query_logs", {"dataset": ds, **nl_filters}, self.query_logs(ds, **nl_filters, limit=10))
            if not qres.get("found"):
                return {
                    "answer": f"No supporting evidence found in {ds.upper()} matching filters {nl_filters}.",
                    "mode": "deterministic_fallback",
                    "tool_calls": tool_calls,
                    "evidence_ids": [],
                    "refused": True,
                }
            lines_txt = "\n".join(
                f"- `{r['log_id']}` ({r['timestamp']} | T{r['template_id']}): `{r['message'][:120]}`"
                for r in qres["rows"][:5]
            )
            return {
                "answer": f"Found **{len(qres['rows'])}** matching log line(s) in **{ds.upper()}** (`{qres['source']}`):\n{lines_txt}",
                "mode": "deterministic_fallback",
                "tool_calls": tool_calls,
                "evidence_ids": [r["evidence_id"] for r in qres["rows"] if "evidence_id" in r],
                "refused": False,
            }

        if anomaly_id is None:
            top_list = _record("list_anomalies", {"dataset": ds, "limit": 5}, self.list_anomalies(ds, limit=5))
            if not top_list.get("anomalies"):
                return {
                    "answer": f"No supporting evidence found: no flagged anomalies in {ds.upper()}.",
                    "mode": "deterministic_fallback",
                    "tool_calls": tool_calls,
                    "evidence_ids": [],
                    "refused": True,
                }
            anomaly_id = top_list["anomalies"][0]["anomaly_id"]

        # Full single-anomaly investigation
        anom = _record("get_anomaly", {"anomaly_id": anomaly_id, "dataset": ds}, self.get_anomaly(anomaly_id, ds))
        if not anom.get("found"):
            return {
                "answer": f"No supporting evidence found for `{anomaly_id}` in `{ds.upper()}`.",
                "mode": "deterministic_fallback",
                "tool_calls": tool_calls,
                "evidence_ids": [],
                "refused": True,
            }

        ev = _record("get_evidence", {"anomaly_id": anomaly_id, "dataset": ds}, self.get_evidence(anomaly_id, ds))
        rca = _record("get_rca", {"anomaly_id": anomaly_id, "dataset": ds}, self.get_rca(anomaly_id, ds))
        risk = _record("get_risk", {"dataset": ds, "unit_id": anom["unit_id"]}, self.get_risk(ds, unit_id=anom["unit_id"]))
        rec = _record("get_recommendations", {"anomaly_id": anomaly_id, "dataset": ds}, self.get_recommendations(anomaly_id, ds))

        evidence_ids = [r["evidence_id"] for r in ev.get("records", [])]
        tool_ctx = {"anomaly": anom, "evidence": ev, "rca": rca, "risk": risk, "recommendations": rec}

        llm_txt = self._try_llm_synthesis(question, tool_ctx)
        if llm_txt:
            return {
                "answer": llm_txt,
                "mode": f"llm:{self.provider}:{self.model}",
                "tool_calls": tool_calls,
                "evidence_ids": evidence_ids,
                "refused": False,
                "tool_payload": tool_ctx,
            }

        # Deterministic template synthesis strictly from tool outputs
        risk_item = risk["items"][0] if risk.get("items") else {}
        risk_0_100 = risk_item.get("risk_score_0_100", "N/A")
        contrib = rca.get("ranked_contributing_events", [])[:3]
        ver_acts = rec.get("verified_actions", [])[:2]
        gen_sugs = rec.get("general_suggestions", [])[:1]

        parts = [
            f"### Incident Summary — `{anomaly_id}` ({ds.upper()})",
            f"- **Severity & Score:** `{anom['risk_level'].upper()}` | Day 1 Score `{anom['anomaly_score']:.4f}` | Day 2 Risk Score **`{risk_0_100}/100`** | Category: `{anom['anomaly_category']}`",
            f"- **Explanation:** {anom['explanation']}",
            f"- **Supporting Evidence (`evidence_ids`):** {', '.join(f'`{eid}`' for eid in evidence_ids)}",
            "",
            "**Likely Contributing Events (Single-Dataset RCA):**",
        ]
        for c in contrib:
            parts.append(
                f"- `{c['anomaly_id']}` ({c['label']}, confidence `{c['confidence']:.2f}`, evidence `{', '.join(c['evidence_ids'])}`)"
            )
        if ev.get("records"):
            parts.append("")
            parts.append("**Raw Evidence Snippets:**")
            for er in ev["records"][:3]:
                parts.append(f"- `{er['evidence_id']}` / `{er['log_id']}`: `{er['message'][:140]}`")
        if ver_acts:
            parts.append("")
            parts.append("**Verified Actions (Runbook-Backed):**")
            for a in ver_acts:
                parts.append(f"- {a['action']} *(Basis: {a['basis']}; Risk: {a['risk_of_action']})*")
        if gen_sugs:
            parts.append("")
            parts.append("**General Suggestions (Unverified Hints):**")
            for g in gen_sugs:
                parts.append(f"- {g['action']} *(Risk: {g['risk_of_action']})*")

        return {
            "answer": "\n".join(parts),
            "mode": "deterministic_fallback",
            "tool_calls": tool_calls,
            "evidence_ids": evidence_ids,
            "refused": False,
            "tool_payload": tool_ctx,
        }
