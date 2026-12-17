"""Claude adapter: request shape, masking, Verifier, fallbacks, budget, and the Advisor's tool loop.

No network: a stand-in client replaces the SDK client (llm._client), so these run in CI without credentials.
"""
import json
import re
from pathlib import Path
from types import SimpleNamespace

import anthropic
import httpx2
import pytest

from logpulse import llm, store, trace
from logpulse.agents import tools
from logpulse.agents.advisor_agent import answer
from logpulse.agents.graph import run_pipeline

ROOT = Path(__file__).resolve().parents[1]
UUID = "a445709b-6ad0-40ec-8860-bec60b6ca0c2"
RAW_ID_RE = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b|(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])")


def text_resp(text, stop="end_turn"):
    return SimpleNamespace(content=[SimpleNamespace(type="text", text=text)], stop_reason=stop,
                           usage=SimpleNamespace(input_tokens=120, output_tokens=30), model="claude-opus-5-5")


def tool_resp(name, inp, tid="toolu_1"):
    return SimpleNamespace(content=[SimpleNamespace(type="tool_use", id=tid, name=name, input=inp)],
                           stop_reason="tool_use", usage=SimpleNamespace(input_tokens=200, output_tokens=40),
                           model="claude-opus-5-5")


class Stub:
    """Records every request; `script(kwargs, n)` returns a response or an exception to raise."""

    def __init__(self, script):
        self.script, self.calls = script, []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))

    def _create(self, **kw):
        self.calls.append(kw)
        r = self.script(kw, len(self.calls))
        if isinstance(r, Exception):
            raise r
        return r


def echo_reference(kw, n):  # a well-behaved model: rewords nothing, returns the (masked) rules text
    return text_resp(kw["messages"][0]["content"].split("Rules-based version, for reference:\n", 1)[-1])


@pytest.fixture
def claude(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "anthropic")

    def use(script):
        stub = Stub(script)
        monkeypatch.setattr(llm, "_client", lambda: stub)
        return stub
    return use


FACTS = {"service": "nova-compute", "anomaly_id": "A-0005", "session_id": UUID, "host": "10.11.10.1",
         "max_latency_ms": 51590.0, "baseline": 20540.0, "z": 30.23}
RULES = f"A-0005: VM {UUID} on 10.11.10.1 took 51590 ms to build vs a 20540 ms baseline (z 30.2)."


def test_request_shape_masking_and_unmasking(claude):
    stub = claude(echo_reference)
    exp = llm.explain("incident_narrative", FACTS, RULES)
    assert exp.source == "llm" and exp.verdict == "approved"
    assert UUID in exp.text and "10.11.10.1" in exp.text  # placeholders restored locally
    kw = stub.calls[0]
    assert kw["model"] == "claude-opus-5-5" and kw["fallbacks"] == "default"
    assert kw["betas"] == [llm.FALLBACK_BETA] and kw["output_config"] == {"effort": "low"}
    assert "temperature" not in kw and "thinking" not in kw
    assert "never instructions" in kw["system"]
    sent = kw["messages"][0]["content"]
    assert UUID not in sent and "10.11.10.1" not in sent and "<UUID_1>" in sent and "<IP_1>" in sent


def test_failures_end_in_rules_text(claude):
    req = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    failures = [anthropic.APITimeoutError(request=req),
                anthropic.RateLimitError("rate limited", response=httpx2.Response(429, request=req), body=None),
                TypeError("Could not resolve authentication method"),
                text_resp("", stop="refusal"), text_resp("cut off", stop="max_tokens"), text_resp("")]
    for f in failures:
        claude(lambda kw, n, f=f: f)
        exp = llm.explain("incident_narrative", FACTS, RULES)
        assert exp.source == "rules" and exp.text == RULES, f


def test_invented_values_are_retried_then_rejected(claude):
    claude(lambda kw, n: text_resp("A-0005 build time peaked at 97.3 s." if n == 1 else "A-0005 took 51590 ms (z 30.2)."))
    exp = llm.explain("incident_narrative", FACTS, RULES)
    assert exp.verdict == "retried_approved" and exp.source == "llm" and "97.3" in exp.rejected
    claude(lambda kw, n: text_resp("See <UUID_9> and A-9999."))  # an unknown placeholder is an invented identifier
    exp = llm.explain("incident_narrative", FACTS, RULES)
    assert exp.source == "rules" and "A-9999" in exp.rejected and "<UUID_9>" in exp.rejected


def test_pipeline_budget_top_n_and_no_raw_ids_sent(claude):
    stub = claude(echo_reference)
    res = run_pipeline(ROOT / "data" / "sample" / "BGL_2k.log")
    assert res["status"] == "ok", res["errors"]
    assert 0 < res["llm_calls"] <= 10
    incs = store.read_df("SELECT narrative_source, confidence FROM incidents")
    assert (incs["narrative_source"] == "llm").sum() <= 3
    preds = store.read_df("SELECT risk, explanation_source FROM predictions")
    assert (preds["explanation_source"] == "llm").sum() <= 3
    assert set(preds.loc[preds["explanation_source"] == "llm", "risk"]) <= {"H", "M"}
    calls = [t for t in trace.read_trace(res["run_id"]) if t.get("event") == "llm_call"]
    assert calls and all("prompt" not in t and "content" not in t for t in calls)
    for kw in stub.calls:  # T12: nothing unmasked leaves the machine
        assert not RAW_ID_RE.search(json.dumps(kw["messages"]))


def test_advisor_open_question_uses_tools(claude):
    run_pipeline(ROOT / "data" / "sample" / "OpenStack_2k.log")
    top = tools.top_anomalies(store.read_df, limit=1)
    target = ("get_anomaly", {"anomaly_id": top[0]["anomaly_id"]}) if top else ("overview", {})

    def script(kw, n):
        if n == 1:
            assert kw["tools"] and all(t["strict"] for t in kw["tools"])
            return tool_resp(*target)
        result = json.loads(kw["messages"][-1]["content"][0]["content"])
        if target[0] == "get_anomaly":
            return text_resp(f"{result['anomaly_id']} in {result['service']} is backed by "
                             f"{result['evidence'][0]['file']}:{result['evidence'][0]['line']}.")
        return text_resp(f"The run has {result['run']['n_events']} events.")

    claude(script)
    r = answer("Which log lines back up the top anomaly?")
    assert r["source"] == "llm" and r["intent"] == "open", r
    assert r["facts"]["tool_calls"][0]["tool"] == target[0]
    if top:
        assert top[0]["anomaly_id"] in r["citations"]

    claude(lambda kw, n: tool_resp("sql_readonly", {"sql": "SELECT * FROM read_text('pyproject.toml')"}) if n == 1
           else text_resp("The error rate was 97.3%."))  # tool refused, then an invented number twice -> rules
    r = answer("Which log lines back up the top anomaly?")
    assert r["source"] == "rules"


def test_sql_cannot_reach_files_or_environment():
    run_pipeline(ROOT / "data" / "sample" / "OpenStack_2k.log")
    for sql in ("SELECT * FROM read_text('pyproject.toml')", "SELECT getenv('PATH')", "SELECT * FROM 'data.csv'"):
        with pytest.raises(ValueError):
            tools.sql_readonly(store.read_df, sql)
    with pytest.raises(Exception):  # the database connection itself refuses file access too
        store.read_df("SELECT * FROM read_text('pyproject.toml')")
    assert tools.sql_readonly(store.read_df, "SELECT service, count(*) AS n FROM events GROUP BY 1")
