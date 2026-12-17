"""Playbook lookups: pattern -> actions with confidence, impact and recovery time. We recommend; humans act."""
from __future__ import annotations

from functools import lru_cache

import yaml

from .settings import ROOT


@lru_cache(maxsize=1)
def playbook() -> dict:
    p = ROOT / "config" / "playbook.yaml"
    if not p.exists():
        return {"default": {"signals": [], "keywords": [], "actions": []}}
    with open(p, encoding="utf-8") as f:
        return (yaml.safe_load(f) or {}).get("patterns", {})


def match(signals: list[str], text: str = "") -> list[str]:
    """Return the playbook patterns whose signals or keywords match, most specific first."""
    low = text.lower()
    hits: list[str] = []
    pb = {k: v for k, v in playbook().items() if k != "default"}
    for s in signals:  # strongest evidence first: the caller orders signals by importance
        for name, spec in pb.items():
            if s in spec.get("signals", []) and name not in hits:
                hits.append(name)
    for name, spec in pb.items():
        if name not in hits and any(k in low for k in spec.get("keywords", [])):
            hits.append(name)
    return hits or ["default"]


def actions_for(signals: list[str], text: str = "") -> list[dict]:
    out, seen = [], set()
    for name in match(signals, text):
        for a in playbook().get(name, {}).get("actions", []):
            if a["action"] not in seen:
                seen.add(a["action"])
                out.append({**a, "pattern": name})
    return out
