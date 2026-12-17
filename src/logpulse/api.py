"""HTTP API (python -m logpulse serve): logs come in over HTTP, results go out as JSON.

Ingest (what a log shipper calls):
  POST /api/logs                {"source": "nova-api.log", "lines": ["...", ...]}  or  {"source": ..., "events": [{...}]}
  POST /api/logs/{source}       raw text body, one log line per line (curl --data-binary @file)
  POST /api/analyze             run all four agents now on everything received (otherwise every live.interval_s)
Read (what the dashboard / a web app calls):
  GET  /api/health  /api/status  /api/run  /api/profile  /api/windows?service=  /api/templates?limit=
  GET  /api/anomalies?limit=  /api/anomalies/{id}  /api/incidents  /api/incidents/{id}  /api/predictions  /api/trace
  POST /api/ask                 {"question": "..."}
If LOGPULSE_API_TOKEN is set, every POST needs the header X-API-Key: <token>.
"""
from __future__ import annotations

import json
import os
import secrets
import subprocess
import sys
import tempfile
import time
from collections import defaultdict
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd
from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import llm, store, trace
from .agents import tools
from .analysis.detectors import D1_METRICS, MAD_K
from .live import LiveSpool, SourceError, jsonable
from .settings import ROOT, artifacts_dir, load_settings


class LogBatch(BaseModel):
    source: str = Field(..., description="log file / stream name, e.g. nova-api.log (decides the service name)")
    lines: list[str] | None = Field(None, description="raw log lines")
    events: list[dict[str, Any]] | None = Field(None, description="structured events: ts, level, service, message")


class Question(BaseModel):
    question: str


class PipelineRunRequest(BaseModel):
    path: str
    workers: int | None = Field(None, ge=1, le=32)


class LineRef(BaseModel):
    file: str
    line: int


class LineBatchRequest(BaseModel):
    refs: list[LineRef]
    limit: int = 12


class ApprovalRequest(BaseModel):
    run_id: str
    prediction_id: str
    action: str
    decision: str = Field(..., pattern="^(approved|dismissed)$")


_PIPELINE_JOBS: dict[str, dict[str, Any]] = {}


class NoCacheStatic(StaticFiles):
    """Static files the browser must revalidate (ETag) on every load, so a redeploy never shows a stale UI."""

    async def get_response(self, path: str, scope):
        resp = await super().get_response(path, scope)
        resp.headers["Cache-Control"] = "no-cache"
        return resp


def _list_datasets() -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    raw = ROOT / "data" / "raw"
    hosted = bool(os.environ.get("LOGPULSE_HOSTED"))
    for name, label in (("OpenStack", "OpenStack full (known failure)"), ("HDFS_100k", "HDFS 100k (block labels)")):
        if (raw / name).exists() and not hosted:
            out.append({"label": label, "path": str(raw / name)})
    for f in sorted((ROOT / "data" / "sample").glob("*.log")):
        out.append({"label": f"{f.stem.replace('_2k', '')} 2k sample", "path": str(f)})
    for f in sorted((ROOT / "data" / "unseen").glob("*.log")):
        out.append({"label": f"{f.stem.replace('_2k', '')} 2k (unseen)", "path": str(f)})
    return out


def _start_pipeline_job(path: str, workers: int | None = None) -> str:
    allowed = {str(Path(d["path"]).resolve()) for d in _list_datasets()}
    resolved = str(Path(path).resolve())
    if resolved not in allowed or not Path(resolved).exists():
        raise HTTPException(400, "Dataset path is not in the configured dataset list")
    rid = trace.new_run_id()
    log = Path(tempfile.gettempdir()) / f"logpulse-run-{rid}.log"
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src") + os.pathsep + os.environ.get("PYTHONPATH", "")}
    fh = open(log, "w", encoding="utf-8")
    cmd = [sys.executable, "-m", "logpulse", "run", resolved, "--run-id", rid]
    if workers is not None:
        cmd.extend(["--workers", str(int(workers))])
    proc = subprocess.Popen(cmd, cwd=str(ROOT), env=env, stdout=fh, stderr=subprocess.STDOUT)
    _PIPELINE_JOBS[rid] = {"run_id": rid, "status": "running", "path": resolved, "workers": workers,
                           "started": time.time(), "error": None, "seconds": None, "proc": proc,
                           "log": log, "fh": fh}
    return rid


def _poll_pipeline_job(rid: str) -> dict[str, Any] | None:
    j = _PIPELINE_JOBS.get(rid)
    if not j:
        return None
    if j["status"] == "running":
        code = j["proc"].poll()
        if code is not None:
            try:
                j["fh"].close()
            except Exception:
                pass
            text = j["log"].read_text(encoding="utf-8", errors="replace") if j["log"].exists() else ""
            j["seconds"] = round(time.time() - j["started"], 1)
            if code == 0:
                j["status"] = "partial" if "status=partial" in text else "done"
            else:
                j["status"] = "failed"
                j["error"] = (text.strip().splitlines() or [f"exit code {code}"])[-1][:300]
    return {
        "run_id": j["run_id"],
        "status": j["status"],
        "path": j["path"],
        "seconds": j["seconds"] if j["seconds"] is not None else round(time.time() - j["started"], 1),
        "error": j["error"],
        "trace": jsonable(trace.read_trace(rid)),
    }


def _approvals_path() -> Path:
    return artifacts_dir() / "approvals.jsonl"


def _read_approvals(run_id: str | None) -> list[dict[str, Any]]:
    p = _approvals_path()
    latest: dict[tuple[str, str], dict[str, Any]] = {}
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if not run_id or r.get("run_id") == run_id:
                latest[(r.get("prediction_id", ""), r.get("action", ""))] = r
    return list(latest.values())


def create_app(live_root: str | Path | None = None, db: str | Path | None = None,
               interval_s: float | None = None, fresh: bool = False) -> FastAPI:
    spool = LiveSpool(live_root, db=db, interval_s=interval_s)
    if fresh:
        spool.reset()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        spool.start()
        yield
        spool.stop()

    app = FastAPI(title="LogPulse API", version="1.0", lifespan=lifespan,
                  description="Send logs over HTTP; four agents analyse them; read anomalies, incidents, "
                              "predictions and Advisor answers back.")
    # No CORS middleware: the UI is served from this same origin (/ui). Allowing every origin would let any web
    # page the user visits post logs or run the pipeline on a local API that has no token set.
    app.state.spool = spool

    def not_hosted() -> None:
        # public demo (LOGPULSE_HOSTED): anyone's posted logs would replace what every visitor sees
        if os.environ.get("LOGPULSE_HOSTED"):
            raise HTTPException(403, "log ingestion is turned off on the public demo; run LogPulse locally to stream logs")

    def require_token(x_api_key: str | None = Header(None)) -> None:
        token = os.environ.get("LOGPULSE_API_TOKEN")
        if token and not (x_api_key and secrets.compare_digest(x_api_key, token)):
            raise HTTPException(401, "missing or wrong X-API-Key")

    def q(sql: str, params: list | None = None):
        return store.read_df(sql, params, db)

    def try_q(sql: str, params: list | None = None):
        return store.try_read_df(sql, params, db)

    def _lines_with_level(refs: list[dict], limit: int = 12) -> list[dict]:
        clean = [r for r in refs if r.get("file") is not None and r.get("line") is not None][:limit]
        if not clean:
            return []
        cond = " OR ".join("(source_file = ? AND line_no = ?)" for _ in clean)
        params = [v for r in clean for v in (r["file"], int(r["line"]))]
        df = try_q(f"SELECT source_file, line_no, level, level_inferred, message FROM events WHERE {cond} "
                   f"ORDER BY source_file, line_no", params)
        if df.empty:
            return []
        return [{"file": r.source_file, "line": int(r.line_no), "level": r.level,
                 "guessed": bool(r.level_inferred), "text": r.message} for r in df.itertuples()]

    def _ordered_services(prof: dict) -> list[str]:
        p_svcs = (prof.get("profile") or {}).get("services") or {}
        order = list(p_svcs) if isinstance(p_svcs, dict) else []
        rest = try_q("SELECT service, count(*) AS n FROM events WHERE service IS NOT NULL GROUP BY 1 ORDER BY n DESC, 1")
        extra = rest["service"].tolist() if not rest.empty else []
        return order + [s for s in extra if s not in order]

    # ------------------------------------------------------------------ ingest
    @app.post("/api/logs", status_code=202, dependencies=[Depends(require_token), Depends(not_hosted)])
    def post_logs(batch: LogBatch) -> dict:
        if not batch.lines and not batch.events:
            raise HTTPException(422, "send 'lines' (raw log lines) or 'events' (JSON objects)")
        try:
            out = spool.append(batch.source, batch.lines) if batch.lines else None
            if batch.events:
                out = spool.append_events(batch.source, batch.events)
        except SourceError as e:
            raise HTTPException(400, str(e))
        return out

    @app.post("/api/logs/{source}", status_code=202, dependencies=[Depends(require_token), Depends(not_hosted)])
    async def post_raw(source: str, request: Request) -> dict:
        body = (await request.body()).decode("utf-8", errors="replace")
        try:
            return spool.append(source, [body])
        except SourceError as e:
            raise HTTPException(400, str(e))

    @app.post("/api/analyze", dependencies=[Depends(require_token), Depends(not_hosted)])
    def analyze() -> dict:
        res = spool.analyze()
        return {"analyzed": res is not None, "run": res, "status": spool.status()}

    # ------------------------------------------------------------------ read
    @app.get("/", include_in_schema=False)
    def root() -> RedirectResponse:
        # the hosted demo opens on the UI; locally / stays the API docs
        return RedirectResponse("/ui/" if os.environ.get("LOGPULSE_ROOT") == "ui" else "/docs")

    @app.get("/dashboard", include_in_schema=False)
    def dashboard_redirect() -> RedirectResponse:
        return RedirectResponse("/ui/")

    @app.get("/api/health")
    def health() -> dict:
        return {"ok": True}

    @app.get("/api/status")
    def status() -> dict:
        return jsonable(spool.status())

    @app.get("/api/run")
    def run() -> dict:
        r = tools.latest_run(q)
        if r and isinstance(r.get("formats"), str):
            r["formats"] = json.loads(r["formats"] or "{}")
        return jsonable(r or {})

    @app.get("/api/profile")
    def profile() -> dict:
        p = artifacts_dir() / "findings.json"
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}

    @app.get("/api/meta")
    def meta() -> dict:
        r = tools.latest_run(q) or {}
        if r and isinstance(r.get("formats"), str):
            r["formats"] = json.loads(r["formats"] or "{}")
        p_file = artifacts_dir() / "findings.json"
        prof = json.loads(p_file.read_text(encoding="utf-8")) if p_file.exists() else {}
        t0, t1 = tools.time_range(q)
        hosts_df = try_q("SELECT DISTINCT host FROM events WHERE host IS NOT NULL ORDER BY 1 LIMIT 200")
        cfg = load_settings()
        rcfg = cfg.get("risk") or {}
        risk_weights = {k.replace("_", " "): float(v.get("weight", 0)) for k, v in (rcfg.get("weights") or {}).items()}
        return jsonable({
            "run": r,
            "services": _ordered_services(prof),
            "hosts": hosts_df["host"].tolist() if not hosts_df.empty else [],
            "time_bounds": [t0, t1],
            "datasets": _list_datasets(),
            "llm_provider": llm.provider(),
            "z_threshold": float(cfg["detectors"]["z_threshold"]),
            "mad_k": MAD_K,
            "d1_floors": {k: v[1] for k, v in D1_METRICS.items()},
            "risk_weights": risk_weights,
            "risk_thresholds": {"medium": float(rcfg.get("medium", 40)), "high": float(rcfg.get("high", 70))},
        })

    @app.get("/api/windows")
    def windows(service: str | None = None, limit: int = 5000) -> list:
        sql = "SELECT * EXCLUDE (template_counts) FROM windows" + (" WHERE service = ?" if service else "")
        df = store.try_read_df(sql + f" ORDER BY service, window_start LIMIT {int(limit)}", [service] if service else [], db)
        return jsonable(tools._rows("windows", df))

    @app.get("/api/window-scores")
    def window_scores(service: str | None = None, limit: int = 5000) -> list:
        sql = "SELECT * FROM window_scores" + (" WHERE service = ?" if service else "")
        df = store.try_read_df(sql + f" ORDER BY service, window_start LIMIT {int(limit)}", [service] if service else [], db)
        return jsonable(tools._rows("window_scores", df))

    @app.get("/api/templates")
    def templates(response: Response, limit: int = 15, offset: int = 0) -> list:
        tot = try_q("SELECT count(*) AS c FROM templates")
        response.headers["X-Total-Count"] = str(int(tot.iloc[0]["c"]) if not tot.empty else 0)
        df = store.try_read_df(
            f"SELECT * FROM templates ORDER BY n DESC, template_id LIMIT {int(limit)} OFFSET {int(offset)}", None, db)
        return jsonable(tools._rows("templates", df))

    @app.get("/api/anomalies")
    def anomalies(response: Response, limit: int = 50, offset: int = 0, service: str | None = None,
                  include_normal: bool = False) -> list:
        where, params = [], []
        if service:
            where.append("service = ?")
            params.append(service)
        if not include_normal:
            where.append("NOT coalesce(is_normal_spike, false)")
        wclause = " WHERE " + " AND ".join(where) if where else ""
        tot = try_q(f"SELECT count(*) AS c FROM anomalies{wclause}", params)
        response.headers["X-Total-Count"] = str(int(tot.iloc[0]["c"]) if not tot.empty else 0)
        sql = f"SELECT * FROM anomalies{wclause} ORDER BY score DESC LIMIT {int(limit)} OFFSET {int(offset)}"
        return jsonable(tools._rows("anomalies", try_q(sql, params)))

    @app.get("/api/anomalies/{anomaly_id}")
    def anomaly(anomaly_id: str) -> dict:
        a = tools.get_anomaly(q, anomaly_id)
        if not a:
            raise HTTPException(404, f"no {anomaly_id} in the latest run")
        ev = _lines_with_level(a.get("evidence_line_nos") or [], limit=10)
        return jsonable({**a, "evidence": ev})

    @app.get("/api/incidents")
    def incidents(limit: int = 20) -> list:
        return jsonable(tools.incidents(q, limit))

    @app.get("/api/incidents/{incident_id}")
    def incident(incident_id: str) -> dict:
        i = tools.get_incident(q, incident_id)
        if not i:
            raise HTTPException(404, f"no {incident_id} in the latest run")
        return jsonable(i)

    @app.get("/api/predictions")
    def predictions(limit: int = 20) -> list:
        return jsonable(tools.predictions(q, limit))

    @app.get("/api/trace")
    def get_trace(run_id: str | None = None) -> list:
        return jsonable(trace.read_trace(run_id))

    # ------------------------------------------------------------------ frontend helpers
    @app.post("/api/pipeline/run", status_code=202, dependencies=[Depends(require_token)])
    def pipeline_run(body: PipelineRunRequest) -> dict:
        rid = _start_pipeline_job(body.path, workers=body.workers)
        return {"run_id": rid, "status": "running", "path": body.path, "workers": body.workers}

    @app.get("/api/pipeline/jobs/{job_id}")
    def pipeline_job(job_id: str) -> dict:
        j = _poll_pipeline_job(job_id)
        if not j:
            raise HTTPException(404, f"no job {job_id}")
        return j

    @app.get("/api/explore/level-volume")
    def explore_level_volume(window_s: float | None = None) -> list:
        r = tools.latest_run(q) or {}
        sec = max(1, int(window_s or r.get("window_s") or 600))
        df = try_q(f"SELECT time_bucket(INTERVAL '{sec} seconds', ts) AS t, coalesce(level, 'NONE') AS level, "
                   f"count(*) AS n FROM events WHERE ts IS NOT NULL GROUP BY 1, 2 ORDER BY 1")
        return jsonable(tools._rows("", df))

    @app.get("/api/explore/template-series")
    def explore_template_series() -> dict:
        w = try_q("SELECT window_start, template_counts FROM windows ORDER BY window_start")
        if w.empty:
            return {"starts": [], "series": {}}
        starts = sorted(set(w["window_start"]))
        pos = {t: i for i, t in enumerate(starts)}
        series: dict[str, list[int]] = defaultdict(lambda: [0] * len(starts))
        for t, tc in zip(w["window_start"], w["template_counts"]):
            for tid, n in (json.loads(tc) if isinstance(tc, str) and tc else {}).items():
                series[tid][pos[t]] += int(n)
        return jsonable({"starts": [str(s) for s in starts], "series": dict(series)})

    @app.get("/api/lines")
    def get_lines(template_id: str | None = None, file: str | None = None, line: int | None = None,
                  around: int = 5, limit: int = 10) -> list:
        if template_id:
            df = try_q("SELECT source_file, line_no, level, level_inferred, message FROM events "
                       "WHERE template_id = ? ORDER BY ts, line_no LIMIT ?", [template_id, int(limit)])
        elif file is not None and line is not None:
            df = try_q("SELECT source_file, line_no, level, level_inferred, message FROM events "
                       "WHERE source_file = ? AND line_no BETWEEN ? AND ? ORDER BY line_no",
                       [file, int(line) - int(around), int(line) + int(around)])
        else:
            return []
        if df.empty:
            return []
        return [{"file": r.source_file, "line": int(r.line_no), "level": r.level,
                 "guessed": bool(r.level_inferred), "text": r.message} for r in df.itertuples()]

    @app.post("/api/lines/batch")
    def post_lines_batch(body: LineBatchRequest) -> list:
        refs = [{"file": r.file, "line": r.line} for r in body.refs]
        return _lines_with_level(refs, limit=min(50, max(1, body.limit)))

    @app.get("/api/evidence/diff")
    def evidence_diff(t0: str, t1: str, service: str | None = None, top: int = 8) -> dict:
        r = tools.latest_run(q) or {}
        b0, b1 = r.get("baseline_start"), r.get("baseline_end")
        if not b0 or not b1:
            return {"has_baseline": False, "fields": {}, "templates": {}}
        svc_sql = "AND service = ?" if service else ""
        params = [service] if service else []
        out: dict[str, list[dict]] = {}
        for field in ("template_id", "level", "host"):
            sel = try_q(f"SELECT {field} AS v, count(*) AS n FROM events WHERE ts >= ? AND ts <= ? {svc_sql} GROUP BY 1",
                        [t0, t1] + params)
            base = try_q(f"SELECT {field} AS v, count(*) AS n FROM events WHERE ts >= ? AND ts <= ? {svc_sql} GROUP BY 1",
                         [b0, b1] + params)
            if sel.empty:
                continue
            df = sel.merge(base, on="v", how="outer", suffixes=("_sel", "_base"))
            df["n_sel"] = df["n_sel"].fillna(0)
            df["n_base"] = df["n_base"].fillna(0)
            df["selection_pct"] = 100 * df["n_sel"] / max(1, df["n_sel"].sum())
            df["baseline_pct"] = 100 * df["n_base"] / max(1, df["n_base"].sum())
            df["diff"] = (df["selection_pct"] - df["baseline_pct"]).abs()
            df["v"] = df["v"].astype(str)
            if field == "host" and set(df["v"]) <= {"None", "nan"}:
                continue
            top_df = df.sort_values("diff", ascending=False).head(int(top))
            out[field] = [{"v": row.v, "selection_pct": round(float(row.selection_pct), 2),
                           "baseline_pct": round(float(row.baseline_pct), 2),
                           "diff": round(float(row.diff), 2)} for row in top_df.itertuples()]
        tpl_map: dict[str, str] = {}
        if out.get("template_id"):
            tdf = try_q("SELECT template_id, template FROM templates")
            if not tdf.empty:
                tpl_map = dict(zip(tdf["template_id"], tdf["template"]))
        return jsonable({"has_baseline": True, "fields": out, "templates": tpl_map})

    @app.get("/api/approvals")
    def get_approvals(run_id: str | None = None) -> list:
        return _read_approvals(run_id)

    @app.post("/api/approvals", dependencies=[Depends(require_token)])
    def post_approval(body: ApprovalRequest) -> dict:
        p = _approvals_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        rec = {
            "ts": datetime.now().isoformat(timespec="seconds"),
            "run_id": body.run_id,
            "prediction_id": body.prediction_id,
            "action": body.action,
            "decision": body.decision,
            "executed": False,
        }
        with open(p, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec) + "\n")
        return rec

    @app.get("/api/validation")
    def get_validation() -> dict:
        eval_dir = artifacts_dir() / "eval"
        evals = []
        if eval_dir.exists():
            for p in sorted(eval_dir.glob("*.json"), key=lambda x: x.stat().st_mtime, reverse=True):
                try:
                    data = json.loads(p.read_text(encoding="utf-8"))
                    evals.append({"stem": p.stem, **data})
                except Exception:
                    continue
        stress_file = artifacts_dir() / "stress" / "latest.json"
        stress = json.loads(stress_file.read_text(encoding="utf-8")) if stress_file.exists() else {}
        return jsonable({"evals": evals, "stress": stress})

    @app.post("/api/validation/eval", dependencies=[Depends(require_token)])
    def post_validation_eval() -> dict:
        from . import evaluate

        return jsonable(evaluate.run())

    @app.post("/api/ask", dependencies=[Depends(require_token)])
    def ask(body: Question) -> dict:
        from .agents.advisor_agent import answer

        return jsonable(answer(body.question, db=db))

    frontend_dir = ROOT / "frontend"
    if frontend_dir.exists():
        app.mount("/ui", NoCacheStatic(directory=str(frontend_dir), html=True), name="frontend")

    return app
