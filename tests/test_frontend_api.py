"""Verify the HTML/CSS/JS frontend assets and FastAPI endpoints."""
import re
from pathlib import Path

from fastapi.testclient import TestClient

from logpulse.api import create_app

ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend"
SAMPLE = ROOT / "data" / "sample" / "OpenStack_2k.log"

STATIC_ASSETS = [
    "/ui/",
    "/ui/assets/logo.svg",
    "/ui/css/theme.css",
    "/ui/css/global.css",
    "/ui/css/layout.css",
    "/ui/css/components.css",
    "/ui/css/pages.css",
    "/ui/js/app.js",
    "/ui/js/router.js",
    "/ui/js/api.js",
    "/ui/js/components.js",
    "/ui/js/charts.js",
    "/ui/js/evidence.js",
    "/ui/pages/overview.html",
    "/ui/pages/explore.html",
    "/ui/pages/anomalies.html",
    "/ui/pages/incidents.html",
    "/ui/pages/predictions.html",
    "/ui/pages/ask.html",
    "/ui/pages/agents.html",
    "/ui/pages/validation.html",
    "/ui/pages/live.html",
    "/ui/js/pages/overview.js",
    "/ui/js/pages/explore.js",
    "/ui/js/pages/anomalies.js",
    "/ui/js/pages/incidents.js",
    "/ui/js/pages/predictions.js",
    "/ui/js/pages/ask.js",
    "/ui/js/pages/agents.js",
    "/ui/js/pages/validation.js",
    "/ui/js/pages/live.js",
]


def test_frontend_static_assets_and_api_endpoints():
    lines = SAMPLE.read_text(encoding="utf-8").splitlines()
    with TestClient(create_app(interval_s=0)) as c:
        for asset in STATIC_ASSETS:
            res = c.get(asset)
            assert res.status_code == 200, f"{asset} returned {res.status_code}"

        assert c.get("/dashboard", follow_redirects=False).headers["location"] == "/ui/"

        # Ingest and analyse real sample data in the isolated test store
        assert c.post("/api/logs", json={"source": "OpenStack_2k.log", "lines": lines}).status_code == 202
        assert c.post("/api/analyze").json()["analyzed"] is True

        meta = c.get("/api/meta").json()
        rid = meta["run"]["run_id"]
        assert rid
        assert len(meta["services"]) >= 1
        assert len(meta["datasets"]) >= 1
        assert meta["time_bounds"][0] and meta["time_bounds"][1]
        assert "risk_weights" in meta and "risk_thresholds" in meta

        ws = c.get("/api/window-scores").json()
        assert len(ws) > 0 and "d1_score" in ws[0] and "n_votes" in ws[0]

        tpl_res = c.get("/api/templates", params={"limit": 100, "offset": 0})
        assert tpl_res.status_code == 200
        assert int(tpl_res.headers["X-Total-Count"]) >= 1
        t0_id = tpl_res.json()[0]["template_id"]

        assert len(c.get("/api/explore/level-volume").json()) > 0
        ts = c.get("/api/explore/template-series").json()
        assert len(ts["starts"]) > 0 and len(ts["series"]) > 0
        assert len(c.get("/api/lines", params={"template_id": t0_id, "limit": 5}).json()) > 0

        anom_res = c.get("/api/anomalies", params={"include_normal": "true", "limit": 50})
        assert anom_res.status_code == 200
        assert "X-Total-Count" in anom_res.headers
        anoms = anom_res.json()
        if anoms:
            a0 = anoms[0]
            adet = c.get(f"/api/anomalies/{a0['anomaly_id']}").json()
            assert adet["evidence"] and "level" in adet["evidence"][0]
            ref = a0["evidence_line_nos"][0]
            ctx_lines = c.get("/api/lines", params={"file": ref["file"], "line": ref["line"], "around": 5}).json()
            assert len(ctx_lines) > 0
            batch_lines = c.post("/api/lines/batch", json={"refs": [ref], "limit": 5}).json()
            assert len(batch_lines) == 1
            diff = c.get("/api/evidence/diff", params={
                "t0": a0["window_start"], "t1": a0["window_end"], "service": a0["service"],
            }).json()
            assert "has_baseline" in diff

        # Approvals human-in-the-loop persistence (never executed)
        saved = c.post("/api/approvals", json={
            "run_id": rid, "prediction_id": "P-001", "action": "Inspect node", "decision": "approved",
        }).json()
        assert saved["executed"] is False and saved["decision"] == "approved"
        approvals = c.get("/api/approvals", params={"run_id": rid}).json()
        assert any(x["prediction_id"] == "P-001" and x["decision"] == "approved" for x in approvals)

        val = c.get("/api/validation").json()
        assert "evals" in val and "stress" in val


def test_frontend_js_imports_dom_ids_and_xss_safety():
    js_files = sorted(FRONTEND.rglob("*.js"))
    assert len(js_files) == 15

    exports = {}
    for f in js_files:
        txt = f.read_text(encoding="utf-8")
        assert "innerHTML" not in txt, f"{f} must not use unsafe innerHTML"
        names = set(re.findall(r"export\s+(?:async\s+)?(?:function|const|let|var|class)\s+([A-Za-z_$][\w$]*)", txt))
        exports[f.resolve()] = names

    for f in js_files:
        txt = f.read_text(encoding="utf-8")
        for m in re.finditer(r'import\s+\{([^}]+)\}\s+from\s+["\']([^"\']+)["\']', txt):
            syms = [s.strip().split(" as ")[0].strip() for s in m.group(1).split(",") if s.strip()]
            target = (f.parent / m.group(2)).resolve()
            assert target.exists(), f"{f}: missing import {m.group(2)}"
            for s in syms:
                assert s in exports[target], f"{f}: {s} not exported from {m.group(2)}"

    # Verify every page querySelector('#id') matches an ID in its HTML template
    for pjs in (FRONTEND / "js" / "pages").glob("*.js"):
        phtml = FRONTEND / "pages" / f"{pjs.stem}.html"
        assert phtml.exists(), f"missing {phtml}"
        html_ids = set(re.findall(r'id=["\']([^"\']+)["\']', phtml.read_text(encoding="utf-8")))
        for qid in set(re.findall(r'querySelector\(["\']#([A-Za-z0-9_-]+)["\']\)', pjs.read_text(encoding="utf-8"))):
            assert qid in html_ids, f"{pjs.name}: #{qid} not found in {phtml.name}"

    # Verify index.html IDs referenced by app.js and evidence.js
    index_ids = set(re.findall(r'id=["\']([^"\']+)["\']', (FRONTEND / "index.html").read_text(encoding="utf-8")))
    for core in (FRONTEND / "js" / "app.js", FRONTEND / "js" / "evidence.js"):
        for qid in set(re.findall(r'getElementById\(["\']([A-Za-z0-9_-]+)["\']\)', core.read_text(encoding="utf-8"))):
            assert qid in index_ids, f"{core.name}: #{qid} not found in index.html"



def test_hosted_demo_blocks_ingest_and_opens_on_ui(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from logpulse.api import create_app
    monkeypatch.setenv("LOGPULSE_HOSTED", "1")
    monkeypatch.setenv("LOGPULSE_ROOT", "ui")
    with TestClient(create_app(live_root=tmp_path / "live", db=tmp_path / "x.duckdb", fresh=True)) as c:
        assert c.post("/api/logs", json={"source": "a.log", "lines": ["x"]}).status_code == 403
        assert c.post("/api/analyze").status_code == 403
        r = c.get("/", follow_redirects=False)
        assert r.status_code in (302, 307) and r.headers["location"] == "/ui/"
        assert c.get("/api/health").json() == {"ok": True}
