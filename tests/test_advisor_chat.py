"""The chatbot's routes for the dashboard's suggested questions, greetings and incident explanations."""
from pathlib import Path

from logpulse.agents.advisor_agent import answer
from logpulse.agents.graph import run_pipeline

ROOT = Path(__file__).resolve().parents[1]


def test_suggested_questions_route_and_cite():
    run_pipeline(ROOT / "data" / "sample" / "BGL_2k.log")
    r = answer("What changed before the spike?")
    assert r["intent"] == "what_changed" and r["citations"] and r["citations"][0].startswith("A-")
    assert "before" in r["answer"]
    assert answer("What's with your logs?")["intent"] == "overview"
    assert answer("What should I do now?")["intent"] == "what_to_do"
    h = answer("hello")
    assert h["intent"] == "help" and "What's wrong?" in h["answer"]
    r = answer("Explain I-001")
    assert r["intent"] == "explain_id" and r["citations"][0] == "I-001" and len(r["answer"]) > 60
    r = answer("summary abt the trends")
    assert r["intent"] == "trends" and "normal" in r["answer"]


def test_greeting_before_a_question_does_not_route_to_help():
    from logpulse.agents.advisor_agent import INTENTS
    route = lambda q: next((n for n, rx in INTENTS if rx.search(q)), "open")
    assert route("hi") == "help" and route("thanks!") == "help" and route("what can you do?") == "help"
    for q in ("hey give me a summary of the open stack data", "hi can u give the summary of the entire open stack",
              "hello, what's wrong?"):
        assert route(q) == "overview", q
