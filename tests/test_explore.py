"""Milestone 1: explore writes Parquet tables, PROFILE.md and charts from code."""
from pathlib import Path

import pandas as pd

from logpulse import explore

ROOT = Path(__file__).resolve().parents[1]


def test_explore_openstack_sample(isolated_paths):
    out = isolated_paths / "out"
    res = explore.run(ROOT / "data" / "sample" / "OpenStack_2k.log", out_dir=out)
    ev = pd.read_parquet(out / "events.parquet")
    assert len(ev) == 2000
    for col in ("ts", "service", "host", "level", "message", "template", "request_id", "instance_id", "block_id",
                "latency_ms", "status_code", "ram_pct", "cpu_pct"):
        assert col in ev.columns
    assert ev["template"].notna().all()
    assert ev["latency_ms"].notna().any() and ev["ram_pct"].notna().any()
    assert len(pd.read_parquet(out / "windows.parquet")) > 0
    md = (out / "PROFILE.md").read_text(encoding="utf-8")
    for heading in ("## Services", "## Levels", "## Top 15 templates", "## Top ERROR/WARN templates",
                    "## Key events", "## Baselines per service", "## Early signals"):
        assert heading in md
    assert {"volume_per_service.png", "error_rate.png", "levels.png", "top_templates.png"} <= set(res["charts"])
    assert all((out / "charts" / c).stat().st_size > 1000 for c in res["charts"])
