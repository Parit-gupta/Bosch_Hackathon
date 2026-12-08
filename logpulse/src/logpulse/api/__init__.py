"""LogPulse FastAPI read-only backend wrapping Day 1 outputs and Day 2 agents."""

from logpulse.api.main import app, create_app

__all__ = ["app", "create_app"]
