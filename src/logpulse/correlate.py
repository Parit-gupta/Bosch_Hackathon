"""Correlation Agent tools (CLAUDE.md §4): link anomalies into incidents, build a timeline, pick a root cause.

- Two anomalies are linked when they are close in time (within `window_slack` windows) AND share a service, a key
  in their evidence lines (request / instance / block id), or a dependency between their services.
- Dependency order is learned from shared request ids: if a request appears first in service A and later in B
  more often than the reverse, A is upstream of B. No service names are hard-coded.
- Root-cause candidate = the earliest anomalous component; ties go to the upstream service.
- Confidence comes from the amount of supporting evidence (see _confidence); < 0.6 -> needs human review.
- Zoom handoff: for an incident with low confidence (< 0.7) or an unclear order of services, Correlation asks the
  Log Analysis Agent to look again at finer windows (at most `max_zooms` per run, once per incident). On the second
  pass the refined start times decide the root cause and add confidence.
- Each incident is enriched with context found in its evidence lines (components, hosts, VM instances, versions,
  environment, learned dependencies), and its timeline carries each anomaly's most telling log line.
"""
from __future__ import annotations

import json
import re

import pandas as pd

from . import llm, store

PHRASE = {"max_latency_ms": "slow operations", "p95_latency_ms": "latency rise", "error_rate": "error spike",
          "rate_5xx": "5xx responses", "ram_pct": "memory pressure", "disk_pct": "disk pressure",
          "vcpu_pct": "CPU pressure", "log_volume": "volume change"}
DET_PHRASE = {"D2": "new message types", "D3": "unusual message mix", "D4": "outlier behaviour",
              "D5": "unusual event order"}


def dependencies(ctx) -> dict[tuple[str, str], int]:
    """(upstream, downstream) -> number of requests seen first upstream, from shared request ids."""
    df = ctx.q("""
        WITH r AS (SELECT request_id, service, min(ts) AS t FROM events WHERE request_id IS NOT NULL GROUP BY 1, 2)
        SELECT a.service AS up, b.service AS down, count(*) AS n
        FROM r a JOIN r b ON a.request_id = b.request_id AND a.service <> b.service AND a.t < b.t
        GROUP BY 1, 2""")
    pairs = {(r.up, r.down): int(r.n) for r in df.itertuples()}
    return {(u, d): n for (u, d), n in pairs.items() if n >= 3 and n > pairs.get((d, u), 0)}


def _keys(ctx, a: dict) -> set[str]:
    refs = a["evidence_line_nos"]
    keys = {f"session:{a['session_id']}"} if a.get("session_id") else set()
    if refs:
        cond = " OR ".join("(source_file = ? AND line_no = ?)" for _ in refs)
        params = [v for r in refs for v in (r["file"], int(r["line"]))]
        for req, inst, sess in ctx.q(f"SELECT request_id, instance_id, session_id FROM events WHERE {cond}",
                                     params).itertuples(index=False):
            keys |= {f"request:{req}"} if req else set()
            keys |= {f"session:{inst}"} if inst else set()
            keys |= {f"session:{sess}"} if sess else set()
    return keys


def _signal(a: dict) -> dict | None:
    sig = [s for s in a["signals"] if s.get("z") is not None]
    return max(sig, key=lambda s: abs(s["z"])) if sig else None


def _sig_text(a: dict) -> str:
    s = _signal(a)
    if s:
        return f"{s['metric']} {s['observed']:.4g} vs baseline {s['baseline']:.4g} (z {s['z']:.1f})"
    return ", ".join(DET_PHRASE.get(d, d) for d in a["detectors"])


def _phrase(a: dict) -> str:
    s = _signal(a)
    return PHRASE.get(s["metric"], s["metric"]) if s else DET_PHRASE.get(a["detectors"][0], "anomaly")


def _confidence(members: list[dict], key_links: int, dep_used: bool, lead: bool) -> tuple[float, list[str]]:
    why = [f"{len(members)} anomal{'y' if len(members) == 1 else 'ies'}"]
    c = 0.5 + min(0.1 * (len(members) - 1), 0.3)
    if key_links:
        c += 0.1
        why.append(f"{key_links} link(s) by shared request/instance/block ids")
    if dep_used:
        c += 0.05
        why.append("dependency order learned from shared request ids")
    if lead:
        c += 0.05
        why.append("root component was anomalous at least one window before the others")
    return round(min(c, 0.95), 2), why


def _j(v, default):
    if isinstance(v, str):
        try:
            return json.loads(v)
        except ValueError:
            return default
    return v if v is not None else default


def _short_key(k: str) -> str:
    kind, _, val = k.partition(":")
    name = {"request": "request", "session": "VM/block"}.get(kind, kind)
    return f"same {name} {val[:8]}{'…' if len(val) > 8 else ''}"


def candidates(members: list[dict], mkeys: list[set], window: pd.Timedelta) -> list[dict]:
    """Ranked root-cause candidates (idea from Parit's repo): 0.6 x score / best score in the incident
    + 0.25 if it shares a VM / block / request id with another member + 0.15 if it is in the earliest anomaly's
    service + up to 0.10 for being early (earliest = 0.10, latest = 0) + 0.10 if it has a never-seen message type
    (D2). The incident's headline root cause stays the earliest-component rule; this list shows the runners-up."""
    best = max(float(m["score"] or 0) for m in members) or 1.0
    order = sorted(range(len(members)), key=lambda k: members[k]["window_start"])
    rank = {k: r for r, k in enumerate(order)}
    first_svc = members[order[0]]["service"]
    n = len(members)
    out = []
    for k, m in enumerate(members):
        parts, why = {}, []
        parts["score"] = 0.6 * float(m["score"] or 0) / best
        why.append(f"anomaly score {float(m['score'] or 0):.2f} of best {best:.2f}")
        shared = set().union(*(mkeys[j] for j in range(n) if j != k)) & mkeys[k] if n > 1 else set()
        if shared:
            parts["shared_id"] = 0.25
            why.append(_short_key(sorted(shared)[0]) + " as another anomaly")
        if m["service"] == first_svc:
            parts["service"] = 0.15
            why.append(f"in {first_svc}, where the first anomaly appeared")
        parts["early"] = 0.10 * (1 - rank[k] / (n - 1)) if n > 1 else 0.10
        if rank[k] == 0:
            why.append("earliest anomaly")
        if (_j(m.get("votes"), {}).get("D2") or {}).get("fired"):
            parts["novel"] = 0.10
            why.append("contains a message type never seen in the normal period")
        out.append({"anomaly_id": m["anomaly_id"], "service": m["service"], "ts": str(m["window_start"]),
                    "score": round(sum(parts.values()), 3), "parts": {p: round(v, 3) for p, v in parts.items()},
                    "reasons": why})
    out.sort(key=lambda c: (-c["score"], c["ts"]))
    return out[:5]


def evidence_graph(members: list[dict], mkeys: list[set], max_back: int = 3) -> dict:
    """Labelled, weighted links between the incident's anomalies (idea from Parit's repo): same id 0.95, same message
    type 0.8, same service 0.65, otherwise time order 0.5 + 0.5 / (1 + gap / 300 s). Each anomaly links to at most
    the 3 before it, keeping the strongest reason per pair."""
    order = sorted(range(len(members)), key=lambda k: members[k]["window_start"])
    nodes = [{"id": members[k]["anomaly_id"], "service": members[k]["service"], "ts": str(members[k]["window_start"]),
              "severity": members[k]["severity"]} for k in order]
    tpl = {k: {t.get("template_id") for t in _j(members[k].get("top_templates"), []) if isinstance(t, dict)}
           for k in order}
    edges = []
    for pos, j in enumerate(order):
        for i in order[max(0, pos - max_back):pos]:
            a, b = members[i], members[j]
            gap = max(0.0, (b["window_start"] - a["window_start"]).total_seconds())
            when = f"{gap / 60:.0f} min before" if gap >= 60 else f"{gap:.0f} s before"
            shared = mkeys[i] & mkeys[j]
            common_t = sorted((tpl[i] & tpl[j]) - {None})
            if shared:
                kind, w, label = "same id", 0.95, _short_key(sorted(shared)[0])
            elif common_t:
                kind, w, label = "same message type", 0.8, f"same message type {common_t[0]}"
            elif a["service"] == b["service"]:
                kind, w, label = "same service", 0.65, f"same service, {when}"
            else:
                kind, w, label = "time order", round(0.5 + 0.5 / (1 + gap / 300), 3), when
            edges.append({"from": a["anomaly_id"], "to": b["anomaly_id"], "kind": kind, "weight": w, "label": label})
    return {"nodes": nodes, "edges": edges}


def run(ctx) -> dict:
    ctx.con.execute("DELETE FROM incidents")
    a = ctx.q("SELECT * FROM anomalies WHERE NOT coalesce(is_normal_spike, false) ORDER BY window_start")
    if a.empty:
        return {"n_incidents": 0, "zoom_requests": [], "note": "no confirmed anomalies to correlate"}
    rows = []
    for r in a.to_dict("records"):
        for col in ("detectors", "signals", "evidence_line_nos"):
            r[col] = json.loads(r[col]) if isinstance(r[col], str) else (r[col] or [])
        rows.append(r)
    window = pd.Timedelta(seconds=float(ctx.window_info.get("window_s") or 600))
    slack = window * int(ctx.settings["correlation"]["window_slack"])
    deps = dependencies(ctx)
    keys = [_keys(ctx, r) for r in rows]

    parent = list(range(len(rows)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    link_kind: dict[int, set] = {}
    for i in range(len(rows)):
        for j in range(i + 1, len(rows)):
            if rows[j]["window_start"] > rows[i]["window_end"] + slack:
                break  # sorted by start: nothing later can be near i
            si, sj = rows[i]["service"], rows[j]["service"]
            shared = keys[i] & keys[j]
            dep = (si, sj) in deps or (sj, si) in deps
            if si == sj or shared or dep:
                parent[find(j)] = find(i)
                kind = "shared ids" if shared else ("dependency" if dep else "same service")
                link_kind.setdefault(i, set()).add(kind)
                link_kind.setdefault(j, set()).add(kind)

    groups: dict[int, list[int]] = {}
    for i in range(len(rows)):
        groups.setdefault(find(i), []).append(i)

    zoomed: dict = ctx.zoom_results  # filled by the Log Analysis Agent's zoom step (second pass only)
    zoom_budget = int(ctx.settings["correlation"]["max_zooms"]) - len(zoomed)
    zoom_requests: list[dict] = []
    records = []
    wording: list[tuple[dict, str]] = []  # (facts, rules text) per incident, worded after the loop
    for n, idx in enumerate(sorted(groups.values(), key=lambda g: rows[g[0]]["window_start"]), start=1):
        members = [rows[i] for i in idx]
        services = list(dict.fromkeys(m["service"] for m in members))
        first_start = min(m["window_start"] for m in members)
        early = [m for m in members if m["window_start"] <= first_start]
        root, dep_used = early[0]["service"], False
        if len({m["service"] for m in early}) > 1:  # several services at once: prefer the upstream one
            for m in early:
                if any((m["service"], o["service"]) in deps for o in early if o is not m):
                    root, dep_used = m["service"], True
                    break
        key = members[0]["anomaly_id"]
        zoom = zoomed.get(key)
        onsets = {s: pd.Timestamp(v["onset"]) for s, v in (zoom or {}).get("services", {}).items() if v.get("onset")}
        if len(onsets) > 1:  # the zoom found who went wrong first, at a finer resolution
            root = min(onsets, key=onsets.get)
        others = [m for m in members if m["service"] != root]
        lead = bool(others) and min(o["window_start"] for o in others) - first_start >= window
        key_links = sum(1 for i in idx if "shared ids" in link_kind.get(i, set())) // 2
        conf, why = _confidence(members, key_links, dep_used, lead)
        if onsets:
            conf = round(min(conf + 0.05, 0.95), 2)
            why.append(f"start times refined by zoom ({zoom['fine_window_s']:g} s windows)")
        first = min(members, key=lambda m: m["window_start"])
        title = f"{_phrase(first)} in {', '.join(services)}"
        lines = _first_lines(ctx, members)
        timeline = [{"ts": str(m["window_start"]), "anomaly_id": m["anomaly_id"], "service": m["service"],
                     "scope": m["scope"], "session_id": m["session_id"], "severity": m["severity"],
                     "detectors": m["detectors"], "signal": _sig_text(m), "first_line": lines.get(m["anomaly_id"])}
                    for m in members]
        end = max(m["window_end"] for m in members)
        context = _context(ctx, members, services, deps)
        context["candidates"] = candidates(members, [keys[i] for i in idx], window)
        context["graph"] = evidence_graph(members, [keys[i] for i in idx])
        ambiguous = len({m["service"] for m in early}) > 1
        if zoom is None and zoom_budget > 0 and (conf < 0.7 or ambiguous):
            zoom_requests.append({"key": key, "incident": f"I-{n:03d}", "services": services,
                                  "start": str(first_start - window), "end": str(end + window),
                                  "reason": "order of services unclear" if ambiguous else
                                  f"low confidence ({conf:.2f})"})
            zoom_budget -= 1
        facts = {"incident": f"I-{n:03d}", "title": title, "start": str(first_start), "end": str(end),
                 "services": services, "root_cause_candidate": root, "confidence": conf,
                 "confidence_reasons": why, "timeline": timeline, "context": context, "zoom": zoom}
        dep_note = ""
        ups = [f"{u} → {d}" for (u, d) in deps if u in services or d in services]
        if ups:
            dep_note = f" Learned dependency order: {', '.join(ups)}."
        zoom_note = ""
        if onsets:
            z = zoom["services"].get(root) or {}
            if z.get("onset"):
                zoom_note = (f" Zoom ({zoom['fine_window_s']:g} s windows): {root}'s first abnormal line at "
                             f"{z['onset']} ({z['file']}:{z['line']}, {z['why']}).")
            else:  # the zoom found a first abnormal line for another service, not for the root candidate
                zoom_note = (f" Zoom ({zoom['fine_window_s']:g} s windows): no abnormal line for {root} at the finer "
                             f"resolution; first abnormal lines: "
                             + ", ".join(f"{s} at {t}" for s, t in sorted(onsets.items(), key=lambda kv: kv[1])) + ".")
        rules = (f"I-{n:03d} {title}. It started at {first_start} in {root} with {first['anomaly_id']} "
                 f"({_sig_text(first)}). {len(members)} anomal{'y' if len(members) == 1 else 'ies'} until {end} "
                 f"across {', '.join(services)}. Root-cause candidate: {root}, the earliest anomalous component; "
                 f"confidence {conf:.2f} ({'; '.join(why)}).{zoom_note}{dep_note}")
        review = conf < 0.6
        if review:
            rules += " Needs human review: little supporting evidence."
        wording.append((facts, rules))
        records.append({"incident_id": f"I-{n:03d}", "start_ts": first_start, "end_ts": end,
                        "services": json.dumps(services), "anomaly_ids": json.dumps([m["anomaly_id"] for m in members]),
                        "root_cause_candidate": root, "confidence": conf, "timeline": json.dumps(timeline, default=str),
                        "title": title, "narrative": rules, "narrative_source": "rules", "needs_review": review,
                        "context": json.dumps(context, default=str)})
    # only the most confident incidents get LLM narratives, worded side by side; the rest keep the rules text
    top = sorted(range(len(records)), key=lambda k: -records[k]["confidence"])[:int(ctx.settings["llm"]["top_incidents"])]
    exps = llm.explain_many([("incident_narrative", f, r, k in top) for k, (f, r) in enumerate(wording)],
                            ctx=ctx, agent="correlation")
    for rec, exp in zip(records, exps):
        rec["narrative"], rec["narrative_source"] = exp.text, exp.source
    store.insert_df(ctx.con, "incidents", pd.DataFrame(records))
    return {"n_incidents": len(records), "zoom_requests": zoom_requests,
            "zoomed_incidents": len(zoomed),
            "dependencies": [f"{u}->{d} ({c})" for (u, d), c in deps.items()],
            "incidents": [{"id": r["incident_id"], "title": r["title"], "root": r["root_cause_candidate"],
                           "confidence": r["confidence"]} for r in records]}


VERSION_RE = re.compile(r"\b(?:version|ver|release|build)[\s=:]+v?(\d+(?:\.\d+){1,3})\b|\bv(\d+\.\d+\.\d+)\b", re.I)
ENV_RE = re.compile(r"\b(prod|production|staging|stage|preprod|uat|qa|dev|development|test)\b", re.I)
ENV_KV_RE = re.compile(r"\benv(?:ironment)?\s*[=:]\s*([A-Za-z][\w-]*)", re.I)


def _evidence_rows(ctx, refs: list[dict]) -> pd.DataFrame:
    refs = [r for r in refs if r.get("file") is not None][:80]
    if not refs:
        return pd.DataFrame()
    cond = " OR ".join("(source_file = ? AND line_no = ?)" for _ in refs)
    params = [v for r in refs for v in (r["file"], int(r["line"]))]
    return ctx.q(f"""SELECT source_file, line_no, ts, service, host, component, instance_id, request_id, message
                     FROM events WHERE {cond}""", params)


def _first_lines(ctx, members: list[dict]) -> dict[str, dict]:
    """The most telling evidence line of each anomaly (evidence is stored most-telling first)."""
    out = {}
    for m in members:
        ev = _evidence_rows(ctx, m["evidence_line_nos"][:1])
        if not ev.empty:
            r = ev.iloc[0]
            out[m["anomaly_id"]] = {"file": r["source_file"], "line": int(r["line_no"]), "ts": str(r["ts"]),
                                    "text": str(r["message"]).split("\n")[0][:220]}
    return out


def _context(ctx, members: list[dict], services: list[str], deps: dict) -> dict:
    """Enrichment from the incident's evidence lines: components, hosts, instances, versions, environment,
    dependencies. Only what the logs contain; anything absent is reported as not found."""
    ev = _evidence_rows(ctx, [r for m in members for r in m["evidence_line_nos"][:10]])
    nf = "not found in the evidence lines"
    if ev.empty:
        return {"services": services, "note": nf}
    msgs = [str(x) for x in ev["message"]]
    versions = sorted({g for msg in msgs for mm in VERSION_RE.finditer(msg) for g in mm.groups() if g})
    envs = {mm.group(1).lower() for s in list(ev["source_file"]) + [str(h) for h in ev["host"].dropna()]
            for mm in ENV_RE.finditer(str(s))}
    envs |= {mm.group(1).lower() for msg in msgs for mm in ENV_KV_RE.finditer(msg)}
    inst = sorted(set(ev["instance_id"].dropna()))
    comps = ev["component"].dropna().value_counts().head(5)
    dep_list = [f"{u} → {d} ({c} shared requests)" for (u, d), c in deps.items() if u in services or d in services]
    return {"services": services,
            "components": [f"{k} ({int(v)})" for k, v in comps.items()] or nf,
            "hosts": sorted(set(ev["host"].dropna()))[:10] or nf,
            "instances": {"count": len(inst), "examples": inst[:5]} if inst else nf,
            "requests": int(ev["request_id"].dropna().nunique()),
            "versions": versions or nf, "environment": sorted(envs) or nf,
            "dependencies": dep_list or "none learned for these services"}
