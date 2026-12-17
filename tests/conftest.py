import pytest


@pytest.fixture(autouse=True)
def isolated_paths(tmp_path, monkeypatch):
    """Every test writes its database and artifacts to a temp folder, never to data/ or artifacts/."""
    monkeypatch.setenv("LOGPULSE_DB", str(tmp_path / "test.duckdb"))
    monkeypatch.setenv("LOGPULSE_ARTIFACTS", str(tmp_path / "artifacts"))
    monkeypatch.setenv("LOGPULSE_LIVE", str(tmp_path / "live"))
    monkeypatch.setenv("LLM_PROVIDER", "none")
    monkeypatch.delenv("LOGPULSE_LLM_FAULT", raising=False)
    return tmp_path
