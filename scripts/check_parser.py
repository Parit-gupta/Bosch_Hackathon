"""Parser check: compare our parse of a LogHub 2k sample with LogHub's ground truth (`*_structured.csv`).

  python scripts/check_parser.py                         # all samples in data/sample/
  python scripts/check_parser.py data/sample/BGL_2k.log  # one sample

Reports parse rate, timestamp rate, template counts and grouping accuracy (the LogPAI benchmark metric:
a line counts as correct only if its template groups exactly the same lines as the ground truth does).
Runs in a temp folder, so the demo database is never touched.
"""
from __future__ import annotations

import csv
import os
import sys
import tempfile
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def grouping_accuracy(truth: dict[int, str], pred: dict[int, str]) -> float:
    lines = sorted(set(truth) & set(pred))
    if not lines:
        return 0.0
    t_groups, p_groups = defaultdict(set), defaultdict(set)
    for i in lines:
        t_groups[truth[i]].add(i)
        p_groups[pred[i]].add(i)
    correct = 0
    for members in p_groups.values():
        ids = {truth[i] for i in members}
        if len(ids) == 1 and t_groups[next(iter(ids))] == members:
            correct += len(members)
    return correct / len(lines)


def check(sample: Path) -> dict:
    truth_csv = sample.with_name(sample.name + "_structured.csv")
    with tempfile.TemporaryDirectory(prefix="logpulse-parser-") as tmp:
        os.environ["LOGPULSE_DB"] = str(Path(tmp) / "p.duckdb")
        os.environ["LOGPULSE_ARTIFACTS"] = str(Path(tmp) / "artifacts")
        from logpulse import store
        from logpulse.agents.graph import run_pipeline

        res = run_pipeline(sample)
        ev = store.read_df("SELECT line_no, template_id FROM events")
        n_tpl = int(store.read_df("SELECT count(*) AS n FROM templates").iloc[0]["n"])
    pred = dict(zip(ev["line_no"].astype(int), ev["template_id"]))
    out = {"sample": sample.name, "parse_rate": res["profile"]["parse_rate"], "ts_rate": res["profile"]["ts_rate"],
           "our_templates": n_tpl}
    if truth_csv.exists():
        with open(truth_csv, encoding="utf-8", newline="") as f:
            truth = {int(r["LineId"]): r["EventId"] for r in csv.DictReader(f)}
        out["truth_templates"] = len(set(truth.values()))
        out["grouping_accuracy"] = round(grouping_accuracy(truth, pred), 3)
    return out


def main() -> int:
    samples = [Path(a) for a in sys.argv[1:]] or sorted((ROOT / "data" / "sample").glob("*_2k.log"))
    for s in samples:
        r = check(s)
        print(f"{r['sample']:20s} parse={r['parse_rate']:.3f} ts={r['ts_rate']:.3f} templates ours={r['our_templates']}"
              f" truth={r.get('truth_templates', '-')} grouping_accuracy={r.get('grouping_accuracy', '-')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
