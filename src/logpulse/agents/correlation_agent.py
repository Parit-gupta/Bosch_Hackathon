"""Correlation Agent (Day 2, Milestone 3): incidents, timeline, root-cause candidate, zoom requests."""
from __future__ import annotations

from .. import correlate


def run(state: dict, ctx) -> dict:
    return correlate.run(ctx)
