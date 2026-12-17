"""Every dashboard page renders without an exception on a real run (Streamlit's headless app tester)."""
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from logpulse.agents.graph import run_pipeline

ROOT = Path(__file__).resolve().parents[1]
APP = str(ROOT / "app" / "dashboard.py")
PAGES = {"pages/overview.py": "Overview", "pages/explore.py": "Explore", "pages/anomalies.py": "Anomalies",
         "pages/incidents.py": "Incidents", "pages/predictions.py": "Predictions", "pages/ask.py": "Ask LogPulse",
         "pages/agents.py": "Agents", "pages/validation.py": "Validation", "pages/live.py": "Live stream"}


@pytest.fixture(scope="module")
def bgl_env(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("dash")
    env = {"LOGPULSE_DB": str(tmp / "d.duckdb"), "LOGPULSE_ARTIFACTS": str(tmp / "artifacts"),
           "LLM_PROVIDER": "none", "LOGPULSE_API_URL": "http://127.0.0.1:9"}  # no live API on port 9
    mp = pytest.MonkeyPatch()
    for k, v in env.items():
        mp.setenv(k, v)
    assert run_pipeline(ROOT / "data" / "sample" / "BGL_2k.log")["status"] == "ok"
    mp.undo()
    return env


def _app(env: dict, monkeypatch, page: str) -> AppTest:
    for k, v in env.items():  # the autouse fixture points every test at an empty database; use the module's run
        monkeypatch.setenv(k, v)
    at = AppTest.from_file(APP, default_timeout=90)
    at.run()
    if page != "pages/overview.py":
        at.switch_page(page).run()
    return at


@pytest.mark.parametrize("page", list(PAGES))
def test_page_renders(bgl_env, monkeypatch, page):
    at = _app(bgl_env, monkeypatch, page)
    assert not at.exception, [e.value for e in at.exception]
    assert at.title, "page has no title"


def test_ask_page_answers(bgl_env, monkeypatch):
    at = _app(bgl_env, monkeypatch, "pages/ask.py")
    at.chat_input[0].set_value("What should I do?").run()
    assert not at.exception, [e.value for e in at.exception]
    assert any("recommend" in m.value.lower() for m in at.markdown)
