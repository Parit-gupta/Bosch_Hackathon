"""Milestone 2: session detection (D5) and the detect report."""
from pathlib import Path

import pandas as pd

from logpulse import detect
from logpulse.analysis.sequences import EOS, NGramModel

ROOT = Path(__file__).resolve().parents[1]


def test_ngram_flags_unexpected_event_and_early_end():
    normal = [["A", "B", "C", "D"]] * 20
    m = NGramModel(history=3, topk=1).fit(normal)
    assert m.misses(["A", "B", "C", "D"]) == []
    assert m.misses(["A", "B", "X", "D"])[0][1] == "X"
    assert m.misses(["A", "B"])[0][1] == EOS  # session ended where normal ones continue
    assert m.misses(["A", "B"], check_end=False) == []  # truncated by the end of the file: not judged


def test_detect_report(isolated_paths):
    out = isolated_paths / "out"
    res = detect.run(ROOT / "data" / "sample" / "HDFS_2k.log", out_dir=out)
    md = (out / "FINDINGS.md").read_text(encoding="utf-8")
    for heading in ("## How the Log Analysis Agent decides", "## What the agent did", "## Detector activity",
                    "## Early-warning signals", "## Charts"):
        assert heading in md
    assert len(pd.read_parquet(out / "anomalies.parquet")) >= 0
    assert {"anomalies_timeline.png", "signals_with_anomalies.png"} <= set(res["charts"])
    steps = res["run"]["summaries"]["log_analysis"]["sessions"]
    assert steps["n_sessions"] > 1000  # HDFS blocks become sessions
