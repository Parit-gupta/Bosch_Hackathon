"""The Verifier rejects ungrounded numbers and IDs; the LLM wrapper falls back to rules text."""
from logpulse import llm, verifier

FACTS = {"service": "nova-compute", "error_rate": 0.3125, "baseline": 0.0, "z": 7.24, "anomaly_id": "A-0003",
         "window_start": "2017-05-16 00:05:00", "evidence": [{"file": "x.log", "line": 101},
                                                             {"file": "x.log", "line": 140}], "lines": 2000}


def test_grounded_text_passes():
    text = ("A-0003: nova-compute error rate 31.2% vs 0 baseline (z 7.2) at 2017-05-16 00:05, "
            "lines 101 and 140 of 2,000.")
    assert verifier.check(text, FACTS).ok


def test_fake_number_rejected():
    v = verifier.check("The error rate reached 97.3%.", FACTS)
    assert not v.ok and "97.3" in v.rejected


def test_fake_id_and_time_rejected():
    assert not verifier.check("See A-9999.", FACTS).ok
    assert not verifier.check("It started at 03:15.", FACTS).ok


def test_fake_provider_faults_fall_back(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "fake")
    rules = "nova-compute error rate 31.2% (A-0003)."
    for fault in ("none_key", "timeout", "429", "bad_json", "fake_numbers", "fake_id"):
        monkeypatch.setenv("LOGPULSE_LLM_FAULT", fault)
        exp = llm.explain("findings_summary", FACTS, rules)
        assert exp.source == "rules" and exp.text == rules, fault
    monkeypatch.setenv("LOGPULSE_LLM_FAULT", "")
    exp = llm.explain("findings_summary", FACTS, rules)
    assert exp.source == "llm" and exp.verdict == "approved"


def test_evidence_gate():
    cfg = {"evidence": {"min_lines": 3}, "fusion": {"min_votes": 2}, "detectors": {"z_extreme": 6.0}}
    assert verifier.evidence_gate(2, 3, 9.0, cfg)[0]
    assert verifier.evidence_gate(5, 1, 4.0, cfg)[0]
    assert not verifier.evidence_gate(5, 2, 4.0, cfg)[0]
