"""Deterministic Verifier (ARCHITECTURE.md §3).

check(): every number, date, time and ID in generated text must exist in the facts it was written from.
evidence_gate(): weak evidence -> "needs human review" instead of a guess.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Iterator

ID_RE = re.compile(
    r"\b(?:A-\d{4}|I-\d{3}|P-\d{3}|T\d+|blk_-?\d+"
    r"|req-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\b"
)
UUID_RE = re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b")
DATE_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
TIME_RE = re.compile(r"\b\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?\b")
NUM_RE = re.compile(r"(?<![\w.])-?\d+(?:,\d{3})*(?:\.\d+)?(?!\w)")
LIST_MARKER_RE = re.compile(r"(?m)^\s*(?:\d+[.)]|[-*•])\s+")
PLACEHOLDER_RE = re.compile(r"<[A-Z]+_\d+>")


@dataclass
class Verdict:
    ok: bool
    rejected: list[str] = field(default_factory=list)


def _walk(obj: Any) -> Iterator[Any]:
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield str(k)
            yield from _walk(v)
    elif isinstance(obj, (list, tuple, set)):
        for v in obj:
            yield from _walk(v)
    else:
        yield obj


def _to_float(token: str) -> float | None:
    try:
        return float(token.replace(",", ""))
    except ValueError:
        return None


def _fact_numbers(facts: Any) -> list[float]:
    numbers: list[float] = []
    for item in _walk(facts):
        if isinstance(item, bool) or item is None:
            continue
        if isinstance(item, (int, float)):
            numbers.append(float(item))
        else:
            for m in NUM_RE.finditer(str(item)):
                value = _to_float(m.group(0))
                if value is not None:
                    numbers.append(value)
    return numbers


def _number_ok(token: str, numbers: list[float]) -> bool:
    x = _to_float(token)
    if x is None:
        return True
    decimals = len(token.split(".")[1]) if "." in token else 0
    tol = 0.5 * 10 ** (-decimals) + 1e-9  # the text may round a fact to the precision it is written with
    for n in numbers:
        for candidate in (n, n * 100.0):  # fractions may be written as percentages
            if abs(x - candidate) <= tol:
                return True
    return False


def check(text: str, facts: Any) -> Verdict:
    """Reject the text if it mentions any number, date, time or ID that the facts do not contain."""
    corpus = json.dumps(facts, default=str)
    numbers = _fact_numbers(facts)
    body = PLACEHOLDER_RE.sub(" ", LIST_MARKER_RE.sub("", text or ""))
    rejected: list[str] = []

    for pattern in (ID_RE, UUID_RE, DATE_RE, TIME_RE):
        for m in pattern.finditer(body):
            if m.group(0) not in corpus:
                rejected.append(m.group(0))
        body = pattern.sub(" ", body)

    for m in NUM_RE.finditer(body):
        if not _number_ok(m.group(0), numbers):
            rejected.append(m.group(0))

    return Verdict(ok=not rejected, rejected=rejected)


def evidence_gate(n_evidence_lines: int, n_votes: int, max_abs_z: float, cfg: dict,
                  strong: bool = False) -> tuple[bool, str]:
    """Return (needs_review, reason). `strong` = a never-seen FATAL message type, strong on its own."""
    min_lines = cfg["evidence"]["min_lines"]
    if n_evidence_lines < min_lines:
        return True, f"only {n_evidence_lines} evidence line(s), fewer than {min_lines}"
    if n_votes < cfg["fusion"]["min_votes"] and max_abs_z < cfg["detectors"]["z_extreme"] and not strong:
        return True, "supported by a single weak detector"
    return False, ""
