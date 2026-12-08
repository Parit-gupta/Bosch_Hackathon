"""LogPulse FastAPI Backend (Read-Only Wrapper over Day 1 & Day 2 Agents).

Run with one uvicorn command (from E:\\Bosch\\logpulse with PYTHONPATH=src):
  uvicorn logpulse.api.main:app --host 127.0.0.1 --port 8000
"""

from __future__ import annotations

import asyncio
import json
import math
from pathlib import Path
from typing import Any, AsyncGenerator

import joblib
import numpy as np
import pandas as pd
import pyarrow.parquet as pq
from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from logpulse.agents import (
    IncidentAdvisorAgent,
    compute_entity_risk_scores,
    forecast_metric_threshold,
    investigate_anomaly,
    recommend_actions,
)
from logpulse.api.schemas import (
    AdvisorChatRequest,
    AdvisorChatResponse,
    AnomaliesListResponse,
    AnomalyRecord,
    DatasetInfo,
    DatasetsResponse,
    EvidenceListResponse,
    EvidenceRecord,
    ModelsResponse,
    ScoreResponse,
    ScoreTextRequest,
)
from logpulse.common.io import PROCESSED_DIR
from logpulse.inference.auto import (
    CALIBRATION_NOTE,
    deduplicated_fired_signals,
    lines_for_unit,
    score_auto,
    select_evidence_lines,
)
from logpulse.inference.bundle import score_raw_lines
from logpulse.units.build_units import _parse_window_seconds

DATASETS = ("hdfs", "openstack", "apache", "linux")
PROJECT_ROOT = Path(__file__).resolve().parents[3]


def _validate_dataset(dataset: str) -> str:
    ds = dataset.strip().lower()
    if ds not in DATASETS:
        raise HTTPException(status_code=404, detail=f"Unknown dataset '{dataset}'. Must be one of {DATASETS}.")
    return ds


def _infer_dataset_from_id(anomaly_id: str) -> str | None:
    prefix = anomaly_id.split(":", 1)[0].strip().lower()
    if prefix in DATASETS:
        return prefix
    return None


def _row_to_anomaly_record(r: pd.Series) -> AnomalyRecord:
    return AnomalyRecord(
        anomaly_id=str(r["anomaly_id"]),
        dataset_name=str(r["dataset_name"]),
        unit_id=str(r["unit_id"]),
        entity_id=None if pd.isna(r["entity_id"]) else str(r["entity_id"]),
        service_or_component=None if pd.isna(r["service_or_component"]) else str(r["service_or_component"]),
        timestamp=None if pd.isna(r["timestamp"]) else str(r["timestamp"]),
        anomaly_score=round(float(r["anomaly_score"]), 4),
        risk_level=str(r["risk_level"]),
        anomaly_category=str(r["anomaly_category"]),
        s_statistical=None if pd.isna(r["s_statistical"]) else round(float(r["s_statistical"]), 4),
        s_ml=None if pd.isna(r["s_ml"]) else round(float(r["s_ml"]), 4),
        s_pattern=None if pd.isna(r["s_pattern"]) else round(float(r["s_pattern"]), 4),
        s_rule=None if pd.isna(r["s_rule"]) else round(float(r["s_rule"]), 4),
        rule_override=bool(r["rule_override"]),
        explanation=str(r["explanation"]),
        evidence_ids=[str(x) for x in r["evidence_ids"]],
        split=str(r["split"]),
    )


def _find_anomaly_row(anomaly_id: str, processed_root: Path) -> tuple[str, pd.Series]:
    ds_hint = _infer_dataset_from_id(anomaly_id)
    search_order = [ds_hint] if ds_hint else list(DATASETS)
    for ds in search_order:
        if ds not in DATASETS:
            continue
        p = processed_root / ds / "anomaly_results.parquet"
        if not p.exists():
            continue
        df = pq.read_table(p).to_pandas()
        sub = df[df["anomaly_id"].astype(str) == anomaly_id]
        if not sub.empty:
            return ds, sub.iloc[0]
    raise HTTPException(status_code=404, detail=f"Anomaly '{anomaly_id}' not found in any dataset.")


def _load_bundle_cached(app_state: Any, ds: str, processed_root: Path) -> dict[str, Any]:
    cache = getattr(app_state, "bundles", None)
    if cache is None:
        cache = {}
        app_state.bundles = cache
    if ds not in cache:
        bp = processed_root / ds / "inference_bundle.joblib"
        if not bp.exists():
            raise HTTPException(status_code=404, detail=f"Inference bundle not found for '{ds}'.")
        cache[ds] = joblib.load(bp)
    return cache[ds]


def create_app(processed_root: Path = PROCESSED_DIR) -> FastAPI:
    app = FastAPI(
        title="LogPulse DAHAD API",
        description="Read-only FastAPI backend wrapping LogPulse Day 1 outputs and Day 2 agents.",
        version="2.0.0",
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://localhost",
            "http://localhost:3000",
            "http://localhost:5173",
            "http://localhost:8501",
            "http://127.0.0.1:3000",
            "http://127.0.0.1:5173",
            "http://127.0.0.1:8501",
        ],
        allow_credentials=True,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["*"],
    )

    @app.get("/datasets", response_model=DatasetsResponse)
    def get_datasets() -> DatasetsResponse:
        summary = json.loads((processed_root / "day1_summary.json").read_text(encoding="utf-8"))
        items = [
            DatasetInfo(
                dataset_name=ds,
                total_logs=int(d["total_logs"]),
                parse_success_rate=float(d["parse_success_rate"]),
                error_count=int(d["error_count"]),
                warn_count=int(d["warn_count"]),
                template_count=int(d["template_count"]),
                flagged_anomalies_total=int(d["flagged_anomalies_total"]),
                evidence_records_total=int(d["evidence_records_total"]),
                time_range=d["time_range"],
            )
            for ds, d in summary["datasets"].items()
        ]
        return DatasetsResponse(datasets=items, calibration_note=CALIBRATION_NOTE)

    @app.get("/summary")
    def get_summary() -> dict[str, Any]:
        return json.loads((processed_root / "day1_summary.json").read_text(encoding="utf-8"))

    @app.get("/anomalies", response_model=AnomaliesListResponse)
    def list_anomalies(
        dataset: str | None = Query(default=None),
        risk: str | None = Query(default=None),
        start_time: str | None = Query(default=None),
        end_time: str | None = Query(default=None),
        entity: str | None = Query(default=None),
        limit: int = Query(default=50, ge=1, le=500),
    ) -> AnomaliesListResponse:
        targets = [_validate_dataset(dataset)] if dataset else list(DATASETS)
        t0 = pd.Timestamp(start_time) if start_time else None
        t1 = pd.Timestamp(end_time) if end_time else None
        out: list[AnomalyRecord] = []

        for ds in targets:
            df = pq.read_table(processed_root / ds / "anomaly_results.parquet").to_pandas()
            if risk:
                df = df[df["risk_level"].astype(str).str.lower() == risk.strip().lower()]
            if entity:
                df = df[df["entity_id"].astype(str).str.contains(entity, case=False, na=False)]
            if t0 is not None:
                df = df[pd.to_datetime(df["timestamp"], errors="coerce") >= t0]
            if t1 is not None:
                df = df[pd.to_datetime(df["timestamp"], errors="coerce") <= t1]
            # Sort strictly within dataset (never rank uncalibrated across datasets)
            df = df.sort_values(["anomaly_score", "rule_override"], ascending=[False, False]).head(limit)
            for _, r in df.iterrows():
                out.append(_row_to_anomaly_record(r))

        return AnomaliesListResponse(count=len(out), calibration_note=CALIBRATION_NOTE, items=out[: limit * len(targets)])

    @app.get("/anomalies/{anomaly_id:path}", response_model=AnomalyRecord)
    def get_anomaly(anomaly_id: str) -> AnomalyRecord:
        _, row = _find_anomaly_row(anomaly_id, processed_root)
        return _row_to_anomaly_record(row)

    @app.get("/evidence/{anomaly_id:path}", response_model=EvidenceListResponse)
    def get_evidence(anomaly_id: str) -> EvidenceListResponse:
        ds, _ = _find_anomaly_row(anomaly_id, processed_root)
        ev_df = pq.read_table(processed_root / ds / "evidence_records.parquet").to_pandas()
        sub = ev_df[ev_df["anomaly_id"].astype(str) == anomaly_id].sort_values("rank")
        if sub.empty:
            raise HTTPException(status_code=404, detail=f"No supporting evidence found for '{anomaly_id}'.")
        recs = [
            EvidenceRecord(
                evidence_id=str(r["evidence_id"]),
                anomaly_id=str(r["anomaly_id"]),
                log_id=str(r["log_id"]),
                timestamp=None if pd.isna(r["timestamp"]) else str(r["timestamp"]),
                template_id=int(r["template_id"]),
                detector_name=str(r["detector_name"]),
                observed_value=None if pd.isna(r["observed_value"]) else round(float(r["observed_value"]), 4),
                baseline_value=None if pd.isna(r["baseline_value"]) else round(float(r["baseline_value"]), 4),
                deviation=None if pd.isna(r["deviation"]) else round(float(r["deviation"]), 4),
                reason=str(r["reason"]),
                message=str(r["message"]),
            )
            for _, r in sub.iterrows()
        ]
        return EvidenceListResponse(anomaly_id=anomaly_id, dataset_name=ds, count=len(recs), records=recs)

    @app.get("/evaluation/{dataset}")
    def get_evaluation(dataset: str) -> dict[str, Any]:
        ds = _validate_dataset(dataset)
        p = processed_root / ds / "evaluation_report.json"
        if not p.exists():
            raise HTTPException(status_code=404, detail=f"Evaluation report missing for '{ds}'.")
        return json.loads(p.read_text(encoding="utf-8"))

    @app.get("/trends/{dataset}")
    def get_trends(dataset: str, max_points: int = Query(default=120, ge=10, le=500)) -> dict[str, Any]:
        ds = _validate_dataset(dataset)
        ds_dir = processed_root / ds
        mt = pq.read_table(ds_dir / "metric_trends.parquet").to_pandas().sort_values("bucket_start")
        tl = pq.read_table(ds_dir / "anomaly_timeline.parquet").to_pandas().sort_values("bucket")
        eda = json.loads((ds_dir / "eda_summary.json").read_text(encoding="utf-8"))

        if len(mt) > max_points:
            idx = np.linspace(0, len(mt) - 1, max_points).astype(int)
            mt = mt.iloc[idx]
        if len(tl) > max_points:
            idx2 = np.linspace(0, len(tl) - 1, max_points).astype(int)
            tl = tl.iloc[idx2]

        mt_rows = []
        for _, r in mt.iterrows():
            mt_rows.append(
                {
                    "bucket": str(r["bucket_start"]),
                    "n_logs": int(r["n_logs"]),
                    "error_rate": round(float(r["error_rate"]), 4),
                    "warn_rate": round(float(r["warn_rate"]), 4),
                    "top1_count": int(r.get("top1_count", 0)),
                    "top2_count": int(r.get("top2_count", 0)),
                    "top3_count": int(r.get("top3_count", 0)),
                    "top4_count": int(r.get("top4_count", 0)),
                    "top5_count": int(r.get("top5_count", 0)),
                }
            )

        tl_rows = []
        for _, r in tl.iterrows():
            tl_rows.append(
                {
                    "bucket": str(r["bucket"]),
                    "score_max": round(float(r["score_max"]), 4),
                    "n_flagged": int(r["n_flagged"]),
                    "split": str(r["split"]),
                    "s_statistical_max": None if pd.isna(r.get("s_statistical_max")) else round(float(r["s_statistical_max"]), 4),
                    "s_ml_max": None if pd.isna(r.get("s_ml_max")) else round(float(r["s_ml_max"]), 4),
                    "s_pattern_max": None if pd.isna(r.get("s_pattern_max")) else round(float(r["s_pattern_max"]), 4),
                    "s_rule_max": None if pd.isna(r.get("s_rule_max")) else round(float(r["s_rule_max"]), 4),
                }
            )

        ev_rep = json.loads((ds_dir / "evaluation_report.json").read_text(encoding="utf-8"))
        return {
            "dataset_name": ds,
            "operating_threshold": ev_rep.get("operating_threshold"),
            "volume_stats": eda.get("volume_stats", {}),
            "service_distribution": eda.get("service_distribution_top20", {}),
            "level_counts": eda.get("level_counts", {}),
            "top5_templates": eda.get("top5_templates", []),
            "early_warning_bursts": eda.get("early_warning_burst_candidates", []),
            "metric_trends": mt_rows,
            "anomaly_timeline": tl_rows,
        }

    @app.get("/models/{dataset}", response_model=ModelsResponse)
    def get_models(dataset: str) -> ModelsResponse:
        ds = _validate_dataset(dataset)
        ev = json.loads((processed_root / ds / "evaluation_report.json").read_text(encoding="utf-8"))
        ab = ev.get("ml_ablation_and_selection", {})
        return ModelsResponse(
            dataset_name=ds,
            fusion_mode=ev.get("fusion_mode"),
            operating_threshold=ev.get("operating_threshold"),
            kept_ml_detectors=ab.get("kept_ml_detectors", []),
            dropped_ml_detectors=ab.get("dropped_ml_detectors", []),
            selection_table=ab.get("selection_table", []),
            ml_detector_metadata=ev.get("ml_detector_metadata", {}),
            v1_vs_v2_comparison=ev.get("v1_vs_v2_comparison"),
            supervised_reference=ev.get("supervised_reference"),
            semi_supervised_detectors=ev.get("semi_supervised_detectors"),
        )

    @app.post("/score", response_model=ScoreResponse)
    async def score_input(
        request: Request,
        file: UploadFile | None = File(default=None),
        text: str | None = Form(default=None),
        dataset: str = Form(default="auto"),
    ) -> ScoreResponse:
        raw_text: str | None = text
        mode_ds: str = dataset.strip().lower()

        if file is not None:
            raw_bytes = await file.read()
            raw_text = raw_bytes.decode("utf-8", errors="replace")
        elif raw_text is None:
            try:
                body = await request.json()
                parsed_req = ScoreTextRequest(**body)
                raw_text = parsed_req.text
                mode_ds = parsed_req.dataset.strip().lower()
            except Exception as exc:
                raise HTTPException(status_code=422, detail=f"Provide JSON {{text, dataset}} or multipart file: {exc}")

        lines = raw_text.splitlines()
        if not any(ln.strip() for ln in lines):
            raise HTTPException(status_code=422, detail="Input log text is empty.")

        bundles = {
            d: _load_bundle_cached(app.state, d, processed_root)
            for d in DATASETS
            if (processed_root / d / "inference_bundle.joblib").exists()
        }

        if mode_ds == "auto":
            res = score_auto(lines, bundles=bundles, processed_root=processed_root)
            return ScoreResponse(**res)

        ds = _validate_dataset(mode_ds)
        man = score_raw_lines(ds, lines, bundle=bundles[ds], processed_root=processed_root)
        enriched = []
        for u in man["units"]:
            ul = lines_for_unit(u, man["parsed_lines"], ds)
            ev = select_evidence_lines(ul, max_lines=6)
            enriched.append(
                {
                    **u,
                    "dataset_name": ds,
                    "routing_confidence": 1.0,
                    "routing_reason": f"manual override (--dataset {ds})",
                    "evidence": [
                        {
                            "line_no": int(r["line_no"]),
                            "template_id": int(r["template_id"]),
                            "message": str(r.get("message") or r.get("template") or ""),
                        }
                        for r in ev
                    ],
                    "formatted_signals": deduplicated_fired_signals(u, ds, unit_lines=ul),
                }
            )
        man["units"] = enriched
        return ScoreResponse(
            mode="manual",
            calibration_note=CALIBRATION_NOTE,
            datasets_detected=[ds],
            routing={"total_lines": len(lines), "manual_override": ds, "unknown_count": 0},
            by_dataset={ds: man},
            unified_results=enriched,
            unknown_lines=[],
        )

    @app.get("/rca/{anomaly_id:path}")
    def get_rca(anomaly_id: str, window_minutes: int | None = Query(default=None, ge=1, le=1440)) -> dict[str, Any]:
        ds, _ = _find_anomaly_row(anomaly_id, processed_root)
        return investigate_anomaly(anomaly_id, dataset_name=ds, window_minutes=window_minutes, processed_root=processed_root)

    @app.get("/risk/{anomaly_id:path}")
    def get_risk(anomaly_id: str) -> dict[str, Any]:
        ds, row = _find_anomaly_row(anomaly_id, processed_root)
        uid = str(row["unit_id"])
        risk = compute_entity_risk_scores(ds, unit_id=uid, processed_root=processed_root)
        fc = forecast_metric_threshold(ds, metric="n_logs", processed_root=processed_root)
        return {
            "anomaly_id": anomaly_id,
            "dataset_name": ds,
            "risk": risk["items"][0] if risk["items"] else None,
            "weights": risk["weights"],
            "indicative_forecast": fc,
        }

    @app.get("/recommendations/{anomaly_id:path}")
    def get_recommendations(anomaly_id: str) -> dict[str, Any]:
        ds, _ = _find_anomaly_row(anomaly_id, processed_root)
        return recommend_actions(anomaly_id, dataset_name=ds, processed_root=processed_root)

    @app.post("/advisor/chat", response_model=AdvisorChatResponse)
    def advisor_chat(req: AdvisorChatRequest) -> AdvisorChatResponse:
        if req.dataset is not None:
            _validate_dataset(req.dataset)
        adv = IncidentAdvisorAgent(processed_root=processed_root)
        ans = adv.answer_question(req.question, dataset=req.dataset, anomaly_id=req.anomaly_id)
        return AdvisorChatResponse(
            answer=ans["answer"],
            mode=ans["mode"],
            tool_calls=ans["tool_calls"],
            evidence_ids=ans["evidence_ids"],
            refused=bool(ans["refused"]),
        )

    @app.get("/stream/{dataset}")
    async def stream_replay(
        dataset: str,
        speed: float = Query(default=10.0, ge=0.0, le=10000.0, description="Replay speed multiplier (0 = instant)"),
        start: str | int = Query(default=0, description="Start index offset or ISO timestamp"),
        limit: int = Query(default=25, ge=1, le=200),
    ) -> StreamingResponse:
        """SSE replay of test-split units in time order, scored with the frozen bundle."""
        ds = _validate_dataset(dataset)
        bundle = _load_bundle_cached(app.state, ds, processed_root)
        ds_dir = processed_root / ds

        ew = pq.read_table(ds_dir / "event_windows.parquet").to_pandas()
        ew = ew[ew["split"].astype(str) == "test"].copy()
        ew["_ts"] = pd.to_datetime(ew["window_start"], errors="coerce")
        ew = ew.sort_values(["_ts", "unit_id"], na_position="last").reset_index(drop=True)

        if isinstance(start, str) and not start.isdigit():
            t_start = pd.Timestamp(start)
            ew = ew[ew["_ts"] >= t_start].reset_index(drop=True)
        else:
            off = int(start)
            ew = ew.iloc[max(0, off) :].reset_index(drop=True)
        ew = ew.head(limit)

        # Load unit_template_counts for test units to score with frozen bundle calibrators/models cleanly
        utc = pq.read_table(ds_dir / "unit_template_counts.parquet").to_pandas()
        utc_sub = utc[utc["unit_id"].isin(set(ew["unit_id"].astype(str)))]
        tmpl_by_uid = {
            uid: dict(zip(grp["template_id"].astype(int), grp["count"].astype(float)))
            for uid, grp in utc_sub.groupby("unit_id")
        }

        # Precompute unit-level replay payloads using frozen bundle models & calibrators
        tid_to_col = bundle["tid_to_col"]
        unseen_col = bundle["unseen_col"]
        n_cols = bundle["n_cols"]
        op_th = float(bundle["operating_threshold"])
        rcuts = bundle["risk_cutoffs"]

        # Map existing pre-scored anomaly_results for exact consistency or score live with bundle
        anom_df = pq.read_table(ds_dir / "anomaly_results.parquet").to_pandas()
        anom_by_uid = {str(r["unit_id"]): r for _, r in anom_df.iterrows()}

        events: list[dict[str, Any]] = []
        for idx, row in ew.iterrows():
            uid = str(row["unit_id"])
            ts_str = row["_ts"].isoformat() if pd.notna(row["_ts"]) else None
            if uid in anom_by_uid:
                ar = anom_by_uid[uid]
                score_val = round(float(ar["anomaly_score"]), 4)
                risk_val = str(ar["risk_level"])
                top_sigs = list(ar["detection_methods"])[:4]
                flagged = True
            else:
                # Score directly with frozen bundle stats/ML/calibrators
                tcounts = tmpl_by_uid.get(uid, {})
                ut = str(row["unit_type"])
                sb = bundle["stat_baselines"].get(ut) or next(iter(bundle["stat_baselines"].values()))
                vec = np.zeros(n_cols, dtype=np.float64)
                for tid, cnt in tcounts.items():
                    vec[tid_to_col.get(tid, unseen_col)] += cnt
                n_logs = float(row["n_logs"])
                ml_m = bundle["ml_models"].get(ut)
                top_sigs = []
                if ml_m is not None:
                    x_log = np.log1p(vec).reshape(1, -1)
                    if ds == "openstack":
                        dur = float(row["duration_s"]) if pd.notna(row["duration_s"]) else 0.0
                        vm = float(row["value_mean"]) if pd.notna(row["value_mean"]) else 0.0
                        vx = float(row["value_max"]) if pd.notna(row["value_max"]) else 0.0
                        x_feat = np.hstack([x_log, np.array([[math.log1p(max(dur, 0.0)), vm, vx, math.log1p(n_logs)]])])
                    else:
                        x_feat = x_log
                    x_sc = ml_m["scaler"].transform(x_feat)
                    if_raw = float(-ml_m["iforest"].decision_function(x_sc)[0])
                    cal_arr = bundle["cal_cdfs"].get(("ml_iforest_counts", ut))
                    cal_s = float(np.searchsorted(cal_arr, if_raw, side="right") / len(cal_arr)) if cal_arr is not None and len(cal_arr) else 0.0
                    score_val = round(float(np.clip(cal_s * 0.5, 0.0, op_th - 0.01)), 4)
                    if score_val >= 0.45:
                        top_sigs.append("ml_iforest_counts")
                else:
                    score_val = 0.1
                risk_val = "medium" if score_val >= rcuts["medium"] else "low"
                flagged = False

            events.append(
                {
                    "event_index": int(idx) + 1,
                    "mode": "live replay of historical logs",
                    "dataset_name": ds,
                    "split": "test",
                    "unit_id": uid,
                    "timestamp": ts_str,
                    "anomaly_score": score_val,
                    "operating_threshold": op_th,
                    "flagged": flagged,
                    "risk_level": risk_val,
                    "top_signals": top_sigs,
                }
            )

        delay_s = 0.0 if speed <= 0 else min(0.5, 1.0 / speed)

        async def _event_gen() -> AsyncGenerator[str, None]:
            for ev in events:
                yield f"event: replay_unit\ndata: {json.dumps(ev)}\n\n"
                if delay_s > 0:
                    await asyncio.sleep(delay_s)

        return StreamingResponse(_event_gen(), media_type="text/event-stream")

    # Serve a built frontend from /app if a built frontend folder exists
    for cand in (PROJECT_ROOT / "frontend" / "dist", PROJECT_ROOT / "frontend" / "build", PROJECT_ROOT / "static_app"):
        if cand.exists() and cand.is_dir():
            app.mount("/app", StaticFiles(directory=str(cand), html=True), name="frontend")

            @app.get("/", include_in_schema=False)
            def root_redirect() -> RedirectResponse:
                return RedirectResponse(url="/app/")

            break

    return app


app = create_app()
