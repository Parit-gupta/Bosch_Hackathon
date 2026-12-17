"""Incidents (docs/UI-PROMPT.md §3.4, Day 2): problem cards, root cause -> critical failure -> impact, the evidence
graph, a curated timeline (which agent found what) and root cause / evidence / next steps."""
from __future__ import annotations

import html

import pandas as pd
import streamlit as st

from ui import components as ui
from ui import data, theme

ss = st.session_state
DOT_NL = chr(92) + "n"  # a line break inside a Graphviz label
rid = data.run_id()
ui.page_header("Incidents", "Anomalies linked across services and time: what broke first, where it hurt, what it "
               "touched, and what to do next (Day 2 correlation).")
if not rid:
    ui.empty("No analysed run yet. Pick a dataset in the top bar and press Run pipeline.")
    st.stop()

t = theme.tokens()
anoms = {a["anomaly_id"]: a for a in data.anomalies(rid)}
incs = [i for i in data.incidents(rid) if data.keep_incident(i, rid)]
preds = data.predictions(rid)
if not incs:
    ui.empty("No incidents in this range: no anomalies were linked across services and time.")
    st.stop()


def sev_of(i: dict) -> str:
    sevs = [e.get("severity") or "low" for e in (i.get("timeline") or [])]
    return min(sevs, key=lambda s: {"high": 0, "medium": 1, "low": 2}[s]) if sevs else "low"


incs.sort(key=lambda i: ({"high": 0, "medium": 1, "low": 2}[sev_of(i)], -float(i["confidence"] or 0)))
ss.setdefault("incident", incs[0]["incident_id"])
if ss["incident"] not in {i["incident_id"] for i in incs}:
    ss["incident"] = incs[0]["incident_id"]

left, right = st.columns([1, 2.6], gap="large")
with left:
    st.caption(f"{len(incs)} incident{'s' if len(incs) != 1 else ''} in this range, most severe first")
    with st.container(height=760 if len(incs) > 4 else "content", border=False):
        for i in incs:
            sel = i["incident_id"] == ss["incident"]
            with ui.card(f"inc_{i['incident_id']}"):
                n_a = len(i.get("anomaly_ids") or [])
                svcs = i.get("services") or []
                status = (ui.badge("warning", "needs human review") if i.get("needs_review")
                          else ui.chip("confirmed by evidence"))
                ui.md(f"<b>{html.escape(i['incident_id'])}</b> · {html.escape(i.get('title') or '')}<br>"
                      f"{ui.severity_badge(sev_of(i))} {status}"
                      f"<div class='lp-muted'>{ui.ts(i['start_ts'])} · lasted {ui.duration(i['start_ts'], i['end_ts'])}<br>"
                      f"blast radius: {len(svcs)} service{'s' if len(svcs) != 1 else ''}, {n_a} anomal{'y' if n_a == 1 else 'ies'}</div>")
                if st.button("Selected" if sel else "Open", key=f"inc_{i['incident_id']}", disabled=sel,
                             type="secondary" if sel else "tertiary", icon=":material/arrow_forward:"):
                    ss["incident"] = i["incident_id"]
                    st.rerun()

i = next(x for x in incs if x["incident_id"] == ss["incident"])
tl = sorted(i.get("timeline") or [], key=lambda e: pd.Timestamp(e["ts"]))
root = i["root_cause_candidate"]
first = tl[0] if tl else {}
worst = max(tl, key=lambda e: ({"high": 3, "medium": 2, "low": 1}[e.get("severity") or "low"],
                               float((anoms.get(e["anomaly_id"]) or {}).get("score") or 0))) if tl else {}
others = [s for s in (i.get("services") or []) if s != root]
cx = i.get("context") or {}
after = [p for p in preds if (p.get("drivers") or {}).get("label") == f"just after {i['incident_id']}"]

with right:
    ui.md(f"### {html.escape(i['incident_id'])} · {html.escape(i.get('title') or '')}")
    conf_chip = ui.chip(f"confidence {float(i['confidence']):.2f}")
    ui.md(f"{ui.severity_badge(sev_of(i))} {conf_chip} "
          + (ui.badge("warning", "needs human review") if i.get("needs_review") else "")
          + f" <span class='lp-muted'>{ui.ts(i['start_ts'])} → {ui.ts(i['end_ts'])}</span>")

    # ---------------------------------------------------------------- RCA strip
    inst = cx.get("instances") if isinstance(cx.get("instances"), dict) else {}
    impact = (", ".join(others) + " (downstream)") if others else f"contained to {root}"
    if inst.get("count"):
        impact += f" · {inst['count']} VM instance(s) in the evidence"
    if isinstance(cx.get("requests"), int) and cx["requests"]:
        impact += f" · {cx['requests']} request(s)"
    rca_h = 250 if theme.projector() else 206
    rca = st.columns([1, 0.07, 1, 0.07, 1], vertical_alignment="center")
    boxes = [
        (rca[0], "Root cause", f"<b>{html.escape(root)}</b><div class='lp-muted'>first signal "
         f"{html.escape(first.get('anomaly_id', '–'))} at {ui.ts(first.get('ts'))}<br>"
         f"{html.escape(ui.nice_signal(first.get('signal')))}<br>confidence {float(i['confidence']):.2f}</div>",
         ("anomaly", first.get("anomaly_id")), "rca_root"),
        (rca[2], "Critical failure", f"<b>{html.escape(worst.get('service', '–'))}</b> {ui.severity_badge(worst.get('severity'))}"
         f"<div class='lp-muted'>{html.escape(worst.get('anomaly_id', '–'))} at {ui.ts(worst.get('ts'))}<br>"
         f"{html.escape(ui.nice_signal(worst.get('signal')))}</div>", ("anomaly", worst.get("anomaly_id")), "rca_crit"),
        (rca[4], "Impact", f"<b>{len(i.get('services') or [])} service(s), {len(i.get('anomaly_ids') or [])} anomalies</b>"
         f"<div class='lp-muted'>{html.escape(impact)}</div>", ("incident", i["incident_id"]), "rca_inc"),
    ]
    for col, title, body, target, key in boxes:
        with col, ui.card(key, height=rca_h):
            ui.md(f"<div class='lp-rca-title'>{title}</div>{body}")
            if target[1] and st.button("Evidence", key=f"btn_{key}", icon=":material/description:", type="tertiary"):
                ui.open_evidence(*target)
    for col in (rca[1], rca[3]):
        col.markdown("<div class='lp-arrow'>→</div>", unsafe_allow_html=True)

    # ---------------------------------------------------------------- summary: root cause, evidence, next steps
    act = ((after[0].get("actions") if after else None) or [{}])[0]
    fl = first.get("first_line") or {}
    nxt = (f"{html.escape(act['action'])} (confidence {act.get('confidence')}, "
           f"{html.escape(str(act.get('recovery_time')))}). Recommendation, human approval required."
           if act.get("action") else "needs human review: no playbook action matched")
    ui.md(ui.tile_grid([
        f"<div class='lp-card'><div class='lp-rca-title'>Root cause</div>{html.escape(root)} is the earliest anomalous "
        f"component (confidence {float(i['confidence']):.2f}{', needs human review' if i.get('needs_review') else ''}).</div>",
        f"<div class='lp-card'><div class='lp-rca-title'>Evidence</div>{len(tl)} anomalies; first line "
        f"<span class='lp-mono'>{html.escape(str(fl.get('file', '–')))}:{fl.get('line', '–')}</span>; "
        f"{html.escape(ui.nice_signal(first.get('signal')))}</div>",
        f"<div class='lp-card'><div class='lp-rca-title'>Next steps</div>{nxt}</div>"]))
    with st.expander("Narrative", expanded=not theme.projector()):
        st.write(i.get("narrative") or "")
        ui.md(ui.source_badge(i.get("narrative_source")))

    # ---------------------------------------------------------------- limits: what the evidence cannot tell us
    unknown = []
    names = {"components": "which components were involved", "hosts": "which hosts were involved",
             "instances": "which VM instances were involved", "versions": "which software versions were running",
             "environment": "which environment this was (prod / staging)"}
    for k, label in names.items():
        if isinstance(cx.get(k), str) and cx[k].startswith("not found"):
            unknown.append(f"{label.capitalize()}: not in the evidence lines.")
    if str(cx.get("dependencies", "")).startswith("none learned"):
        unknown.append("Which service depends on which: no request ids were shared between services.")
    if float(i["confidence"]) < 0.7:
        unknown.append(f"The root cause for certain: confidence is {float(i['confidence']):.2f}, so treat "
                       f"{root} as a lead, not a verdict.")
    cands_l = cx.get("candidates") or []
    if cands_l and cands_l[0]["service"] != root:
        unknown.append(f"Which service started it: the candidate ranking prefers {cands_l[0]['service']}, the "
                       f"earliest-component rule picked {root}.")
    if i.get("needs_review"):
        unknown.append("Whether this is a real problem: the evidence is thin, so a human must review it.")
    if len(i.get("services") or []) == 1:
        unknown.append("Whether other services were affected: only one service logged anomalies, and services that "
                       "do not log the failure stay invisible.")
    unknown.append("Why it happened in human terms (a deploy, a config change, a traffic surge): logs record what "
                   "the software did, not who changed what.")
    with ui.card("unknowns"):
        ui.md("<div class='lp-rca-title'>What the evidence can't tell us</div>"
              + "".join(f"<div class='lp-muted' style='margin:3px 0'>• {html.escape(u)}</div>" for u in unknown))

# ---------------------------------------------------------------- evidence graph + timeline
g, tlcol = st.columns([3, 2], gap="large")
with g:
    st.subheader("Evidence graph")
    st.caption("Services → anomalies → log lines. Links between anomalies say why they belong together and how "
               "strongly (same VM/request id 0.95, same message type 0.8, same service 0.65, otherwise time order). "
               "The root cause has the thick ring.")
    edge, font = t["axis"], t["ink"]
    gedges = ((cx.get("graph") or {}).get("edges") or []) if isinstance(cx.get("graph"), dict) else []
    dot = ['digraph G {', f'rankdir={"TB" if gedges else "LR"}; bgcolor="transparent"; nodesep=0.3; ranksep=0.5; newrank=true;',
           f'node [fontname="Segoe UI", fontsize=10, color="{edge}", fontcolor="{font}"]; '
           f'edge [color="{edge}", fontcolor="{t["ink2"]}", fontsize=9, arrowsize=0.6];']
    for ge in gedges:  # labelled, weighted links: thicker = stronger reason to belong together
        lab = str(ge.get("label") or "").replace('"', "'")
        style = "solid" if ge.get("kind") in ("same id", "same message type") else "dashed"
        dot.append(f'"a:{ge["from"]}" -> "a:{ge["to"]}" [label="{lab} ({float(ge["weight"]):.2f})", style={style}, '
                   f'penwidth={0.8 + 2.4 * float(ge["weight"]):.2f}, color="{t["accent"] if style == "solid" else edge}"];')
    for svc in dict.fromkeys([root] + [e["service"] for e in tl]):
        isroot = svc == root
        label = svc + (DOT_NL + "root cause" if isroot else "")
        dot.append(f'"s:{svc}" [label="{label}", shape=box, style="rounded", '
                   f'color="{data.color_of(svc, rid)}", penwidth={3 if isroot else 1.4}];')
    for k, e in enumerate(tl):
        role = theme.SEVERITY[e.get("severity") or "low"][0]
        dot.append(f'"a:{e["anomaly_id"]}" [label="{e["anomaly_id"]}", shape=circle, fixedsize=true, width=0.75, '
                   f'color="{theme.STATUS[role][0]}", penwidth=2];')
        first_of_svc = all(x["service"] != e["service"] for x in tl[:k])
        dot.append(f'"s:{e["service"]}" -> "a:{e["anomaly_id"]}"'
                   + ('' if first_of_svc or not gedges else ' [constraint=false, style=dotted]') + ';')
        if k and not gedges:  # incidents from runs before the labelled graph existed
            gap = int((pd.Timestamp(e["ts"]) - pd.Timestamp(tl[k - 1]["ts"])).total_seconds())
            dot.append(f'"a:{tl[k - 1]["anomaly_id"]}" -> "a:{e["anomaly_id"]}" [style=dashed, label="then +{gap // 60} min"];')
        fl = e.get("first_line")
        if fl:
            dot.append(f'"l:{e["anomaly_id"]}" [label="{str(fl["file"])[:28]}:{fl["line"]}", shape=note, fontcolor="{t["ink2"]}"];')
            dot.append(f'"a:{e["anomaly_id"]}" -> "l:{e["anomaly_id"]}" [label="first line"];')
            if gedges:
                dot.append(f'{{rank=same; "a:{e["anomaly_id"]}"; "l:{e["anomaly_id"]}";}}')
    for dep in cx.get("dependencies") or []:
        if "→" in str(dep):
            u, rest = str(dep).split("→", 1)
            d_ = rest.split("(")[0].strip()
            if f'"s:{u.strip()}"' in "".join(dot) and f'"s:{d_}"' in "".join(dot):
                dot.append(f'"s:{u.strip()}" -> "s:{d_}" [label="shared request ids", color="{t["accent"]}"];')
    dot.append("}")
    with ui.card("graph"):
        st.graphviz_chart("\n".join(dot), width="stretch")
    cands = cx.get("candidates") or []
    if len(cands) > 1:
        with ui.card("cands"):
            ui.md("<div class='lp-rca-title'>Root-cause candidates, ranked</div>")
            st.dataframe(pd.DataFrame([{"rank": n + 1, "anomaly": c["anomaly_id"], "service": c["service"],
                                        "time": ui.ts(c["ts"]), "score": c["score"], "why": "; ".join(c["reasons"])}
                                       for n, c in enumerate(cands)]),
                         hide_index=True, width="stretch", row_height=ui.row_height(),
                         column_config={"score": st.column_config.NumberColumn(format="%.2f"),
                                        "why": st.column_config.TextColumn(width="large")})
            top = cands[0]
            same = top["service"] == root
            ui.note((f"The highest-ranked anomaly, {top['anomaly_id']}, is in {top['service']}, the same service as "
                     f"the root-cause rule picked, so both methods agree." if same else
                     f"The ranking prefers {top['anomaly_id']} in {top['service']}, while the earliest-component rule "
                     f"picked {root}: treat the root cause as uncertain and check both.")
                    + " Score = 0.6 × relative anomaly score + 0.25 shared id + 0.15 same service as the first "
                      "anomaly + up to 0.10 for being early + 0.10 for a never-seen message type.")
    with st.expander("Context (only what the evidence lines show)"):
        st.dataframe(pd.DataFrame([{"field": k, "value": v if isinstance(v, str) else str(v)} for k, v in cx.items()
                                   if k not in ("candidates", "graph")]),
                     hide_index=True, width="stretch", row_height=ui.row_height())

with tlcol:
    st.subheader("Timeline")
    items = [(pd.Timestamp(e["ts"]), "Log Analysis", f"{e['anomaly_id']} in {e['service']}: {ui.nice_signal(e.get('signal'))}",
              ("anomaly", e["anomaly_id"])) for e in tl]
    if tl:
        items.append((pd.Timestamp(tl[0]["ts"]) + pd.Timedelta(microseconds=1), "Correlation",
                      f"linked {len(tl)} anomalies into {i['incident_id']}; root cause {root} "
                      f"(confidence {float(i['confidence']):.2f})", ("incident", i["incident_id"])))
    if "Zoom (" in (i.get("narrative") or ""):
        z = (i.get("narrative") or "").split("Zoom (", 1)[1].split(").", 1)[0]
        items.append((pd.Timestamp(tl[0]["ts"]) + pd.Timedelta(microseconds=2) if tl else pd.Timestamp(i["start_ts"]),
                      "Log Analysis (zoom)", f"finer windows: {z})", ("incident", i["incident_id"])))
    for p in after:
        items.append((pd.Timestamp((p.get("drivers") or {}).get("as_of")), "Prediction",
                      f"{p['prediction_id']}: {p['service']} {theme.RISK[p['risk']][1]} {p['risk_score']:.0f}",
                      ("prediction", p["prediction_id"])))
    items.sort(key=lambda x: x[0])  # newest at the bottom
    for k, (when, agent, text, target) in enumerate(items):
        with ui.card(f"tl_{k}"):
            ui.md(f"<span class='lp-muted'>{when.strftime('%H:%M:%S')}</span> {ui.chip(agent)}<br>{html.escape(text)}")
            if st.button("Evidence", key=f"tl_{k}", icon=":material/description:", type="tertiary"):
                ui.open_evidence(*target)
