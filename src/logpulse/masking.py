"""Mask identifiers before any external LLM call (CLAUDE.md §8 rule 6); unmask the reply afterwards.

Masker keeps one mapping for a whole conversation (the Advisor's tool loop), so the same value always gets the
same placeholder across turns; mask()/unmask() are the one-shot helpers.
"""
from __future__ import annotations

import re
from typing import Any

PATTERNS: list[tuple[str, re.Pattern]] = [
    ("UUID", re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b")),
    ("TOKEN", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|sk-[A-Za-z0-9_-]{16,}|eyJ[\w-]{10,}\.[\w-]{10,}\.[\w-]{10,})\b")),
    ("IP", re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])")),
    ("HEXID", re.compile(r"\b[0-9a-fA-F]{24,}\b")),  # user / tenant ids in OpenStack lines
    ("EMAIL", re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")),
]
PLACEHOLDER_RE = re.compile(r"<(?:UUID|TOKEN|IP|HEXID|EMAIL)_\d+>")


class Masker:
    def __init__(self) -> None:
        self.mapping: dict[str, str] = {}  # placeholder -> original
        self._reverse: dict[str, str] = {}
        self._counters: dict[str, int] = {}

    def mask_text(self, text: str) -> str:
        for kind, pattern in PATTERNS:
            def repl(m: re.Match, kind=kind) -> str:
                value = m.group(0)
                if value not in self._reverse:
                    self._counters[kind] = self._counters.get(kind, 0) + 1
                    placeholder = f"<{kind}_{self._counters[kind]}>"
                    self._reverse[value] = placeholder
                    self.mapping[placeholder] = value
                return self._reverse[value]
            text = pattern.sub(repl, text)
        return text

    def mask(self, obj: Any) -> Any:
        if isinstance(obj, str):
            return self.mask_text(obj)
        if isinstance(obj, dict):
            return {k: self.mask(v) for k, v in obj.items()}
        if isinstance(obj, (list, tuple)):
            return [self.mask(v) for v in obj]
        return obj

    def unmask(self, text: str) -> str:
        return PLACEHOLDER_RE.sub(lambda m: self.mapping.get(m.group(0), m.group(0)), text or "")

    def unmask_obj(self, obj: Any) -> Any:
        """Tool inputs written by the model may carry placeholders: restore the real values before running a tool."""
        if isinstance(obj, str):
            return self.unmask(obj)
        if isinstance(obj, dict):
            return {k: self.unmask_obj(v) for k, v in obj.items()}
        if isinstance(obj, list):
            return [self.unmask_obj(v) for v in obj]
        return obj


def mask(obj: Any) -> tuple[Any, dict[str, str]]:
    """Return (masked copy, mapping placeholder -> original). Same value -> same placeholder."""
    m = Masker()
    return m.mask(obj), m.mapping


def unmask(text: str, mapping: dict[str, str]) -> str:
    return PLACEHOLDER_RE.sub(lambda m: mapping.get(m.group(0), m.group(0)), text or "")
