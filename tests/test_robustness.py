"""Robustness: broken input never crashes a run; invented LLM numbers never reach the output."""
from logpulse import checks, store
from logpulse.agents.graph import run_pipeline
from logpulse.ingest.formats import find_timestamp


def test_chaos_folder(isolated_paths):
    d = checks.make_chaos(isolated_paths)
    res = run_pipeline(d)
    assert res["status"] == "ok", res["errors"]
    notes = {f["file"]: f["note"] for f in res["profile"]["files"]}
    assert notes["empty.log"] == "empty file" and notes["garbage.bin"] == "binary file"
    files = {f["file"]: f for f in res["profile"]["files"]}
    assert files["stacktrace.log"]["continuation"] > 0  # "at ..." lines attach to the error line
    assert files["long_line.log"]["truncated"] == 1
    assert files["events.jsonl"]["format"] == "jsonl"
    assert store.read_df("SELECT count(*) AS n FROM events").iloc[0]["n"] > 1000


def test_grounding_rejects_invented_numbers():
    res = checks.grounding()
    assert res["ok"], res


def test_year_less_time_borrows_full_date():
    ts, _ = find_timestamp("- 1131566461 2005.11.09 dn228 Nov 9 12:01:01 dn228/dn228 crond[2915]: ok")
    assert (ts.year, ts.month, ts.day, ts.hour) == (2005, 11, 9, 12)
