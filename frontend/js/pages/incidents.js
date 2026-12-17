import {
  chip,
  clear,
  colorOf,
  dataTable,
  disclosure,
  el,
  emptyState,
  fmtDuration,
  fmtTimeOnly,
  fmtTs,
  icon,
  isLightTheme,
  niceSignal,
  parseTs,
  refreshIcons,
  RISK_MAP,
  severityBadge,
  sourceBadge,
  statusBadge,
} from "../components.js";

const SEV_ORDER = { high: 0, medium: 1, low: 2 };

function incidentSeverity(inc) {
  const tl = inc.timeline || [];
  if (!tl.length) return "low";
  return tl.reduce((worst, e) => {
    const s = e.severity || "low";
    return (SEV_ORDER[s] ?? 2) < (SEV_ORDER[worst] ?? 2) ? s : worst;
  }, "low");
}

function buildEvidenceGraphSvg(inc, tl, orderedServices, onNodeClick) {
  const ns = "http://www.w3.org/2000/svg";
  const light = isLightTheme();
  const textInk = light ? "#191919" : "#ededed";
  const mutedInk = light ? "#5f5f5f" : "#a0a0a0";
  const cardBg = light ? "#ffffff" : "#141414";
  const edgeInk = light ? "#c2c2c2" : "#3d3d3d";
  const purple = light ? "#257de0" : "#338ced";
  const sevColor = { high: "#dc3c3d", medium: "#f18a59", low: "#fbb315" };

  const rootSvc = inc.root_cause_candidate;
  const svcs = Array.from(new Set([rootSvc, ...tl.map((e) => e.service)].filter(Boolean)));
  const rowCount = Math.max(svcs.length, tl.length, 1);
  const rowH = 68;
  const padY = 26;
  const width = 760;
  const height = Math.max(220, padY * 2 + rowCount * rowH);

  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
  svg.setAttribute("class", "evidence-graph-svg");
  svg.style.height = `${height}px`;

  const defs = document.createElementNS(ns, "defs");
  const addMarker = (id, color) => {
    const m = document.createElementNS(ns, "marker");
    m.setAttribute("id", id);
    m.setAttribute("viewBox", "0 0 10 10");
    m.setAttribute("refX", "8");
    m.setAttribute("refY", "5");
    m.setAttribute("markerWidth", "6");
    m.setAttribute("markerHeight", "6");
    m.setAttribute("orient", "auto-start-reverse");
    const path = document.createElementNS(ns, "path");
    path.setAttribute("d", "M 0 1 L 10 5 L 0 9 z");
    path.setAttribute("fill", color);
    m.appendChild(path);
    defs.appendChild(m);
  };
  addMarker("lp-arr", edgeInk);
  addMarker("lp-arr-purple", purple);
  svg.appendChild(defs);

  const add = (tag, attrs = {}, parent = svg) => {
    const node = document.createElementNS(ns, tag);
    Object.entries(attrs).forEach(([k, v]) => { if (v !== undefined) node.setAttribute(k, String(v)); });
    parent.appendChild(node);
    return node;
  };

  // Column positions
  const svcX = 24;
  const svcW = 185;
  const anomX = 335;
  const lineX = 505;
  const lineW = 230;

  const svcPos = new Map();
  svcs.forEach((s, idx) => {
    const y = padY + idx * ((height - padY * 2) / Math.max(1, svcs.length)) + 22;
    svcPos.set(s, { x: svcX, y });
  });

  const anomPos = new Map();
  tl.forEach((e, idx) => {
    const y = padY + idx * ((height - padY * 2) / Math.max(1, tl.length)) + 22;
    anomPos.set(e.anomaly_id, { x: anomX, y, entry: e });
  });

  // Edges: service -> anomaly, anomaly -> next anomaly, anomaly -> log line
  tl.forEach((e, idx) => {
    const sp = svcPos.get(e.service);
    const ap = anomPos.get(e.anomaly_id);
    if (sp && ap) {
      add("path", {
        d: `M ${sp.x + svcW} ${sp.y} C ${sp.x + svcW + 55} ${sp.y}, ${ap.x - 65} ${ap.y}, ${ap.x - 34} ${ap.y}`,
        fill: "none",
        stroke: edgeInk,
        "stroke-width": 1.5,
        "marker-end": "url(#lp-arr)",
      });
    }
    if (idx > 0) {
      const prev = tl[idx - 1];
      const p1 = anomPos.get(prev.anomaly_id);
      const p2 = ap;
      if (p1 && p2) {
        const dt1 = parseTs(prev.ts);
        const dt2 = parseTs(e.ts);
        const diffMin = dt1 && dt2 ? Math.max(0, Math.round((dt2.getTime() - dt1.getTime()) / 60000)) : 0;
        add("line", {
          x1: p1.x,
          y1: p1.y + 24,
          x2: p2.x,
          y2: p2.y - 24,
          stroke: purple,
          "stroke-width": 1.4,
          "stroke-dasharray": "4 3",
          "marker-end": "url(#lp-arr-purple)",
        });
        const lbl = add("text", {
          x: p1.x + 8,
          y: (p1.y + p2.y) / 2 + 4,
          fill: mutedInk,
          "font-size": 10,
          "font-family": "var(--font-mono)",
        });
        lbl.textContent = `+${diffMin}m`;
      }
    }
    if (e.first_line && ap) {
      add("line", {
        x1: ap.x + 34,
        y1: ap.y,
        x2: lineX - 6,
        y2: ap.y,
        stroke: edgeInk,
        "stroke-width": 1.4,
        "marker-end": "url(#lp-arr)",
      });
    }
  });

  // Dependency arcs between services
  const deps = inc.context?.dependencies || [];
  for (const dep of deps) {
    const s = String(dep);
    if (!s.includes("→")) continue;
    const [uRaw, rest] = s.split("→");
    const u = uRaw.trim();
    const d = rest.split("(")[0].trim();
    const p1 = svcPos.get(u);
    const p2 = svcPos.get(d);
    if (p1 && p2 && u !== d) {
      add("path", {
        d: `M ${p1.x} ${p1.y} Q ${p1.x - 22} ${(p1.y + p2.y) / 2}, ${p2.x} ${p2.y}`,
        fill: "none",
        stroke: purple,
        "stroke-width": 1.6,
        "marker-end": "url(#lp-arr-purple)",
      });
    }
  }

  // Draw Service Nodes
  for (const [s, pos] of svcPos.entries()) {
    const isRoot = s === rootSvc;
    const c = colorOf(s, orderedServices);
    const g = add("g", { style: "cursor:pointer" });
    g.addEventListener("click", () => onNodeClick("incident", inc.incident_id));
    add("rect", {
      x: pos.x,
      y: pos.y - 22,
      width: svcW,
      height: 44,
      rx: 10,
      fill: cardBg,
      stroke: c,
      "stroke-width": isRoot ? 2.6 : 1.4,
    }, g);
    const t1 = add("text", {
      x: pos.x + 12,
      y: pos.y + (isRoot ? -2 : 4),
      fill: textInk,
      "font-size": 12.5,
      "font-weight": 650,
    }, g);
    t1.textContent = s.length > 22 ? s.slice(0, 21) + "…" : s;
    if (isRoot) {
      const t2 = add("text", {
        x: pos.x + 12,
        y: pos.y + 13,
        fill: c,
        "font-size": 10,
        "font-weight": 700,
      }, g);
      t2.textContent = "root cause";
    }
  }

  // Draw Anomaly Nodes & Log Line Nodes
  for (const [aid, pos] of anomPos.entries()) {
    const e = pos.entry;
    const c = sevColor[e.severity || "low"] || sevColor.low;
    const g = add("g", { style: "cursor:pointer" });
    g.addEventListener("click", () => onNodeClick("anomaly", aid));
    add("rect", {
      x: pos.x - 34,
      y: pos.y - 19,
      width: 68,
      height: 38,
      rx: 19,
      fill: cardBg,
      stroke: c,
      "stroke-width": 2,
    }, g);
    const lbl = add("text", {
      x: pos.x,
      y: pos.y + 4,
      "text-anchor": "middle",
      fill: textInk,
      "font-size": 11.5,
      "font-family": "var(--font-mono)",
      "font-weight": 650,
    }, g);
    lbl.textContent = aid;

    if (e.first_line) {
      const fl = e.first_line;
      const lg = add("g", { style: "cursor:pointer" });
      lg.addEventListener("click", () => onNodeClick("line", `${fl.file}:${fl.line}`));
      add("rect", {
        x: lineX,
        y: pos.y - 19,
        width: lineW,
        height: 38,
        rx: 7,
        fill: cardBg,
        stroke: edgeInk,
        "stroke-width": 1.2,
      }, lg);
      const lTxt = add("text", {
        x: lineX + 10,
        y: pos.y + 4,
        fill: mutedInk,
        "font-size": 11,
        "font-family": "var(--font-mono)",
      }, lg);
      const refStr = `${fl.file}:${fl.line}`;
      lTxt.textContent = refStr.length > 30 ? "…" + refStr.slice(-29) : refStr;
    }
  }

  return svg;
}

export async function mount(root, ctx) {
  const { state } = ctx;
  const run = state.meta?.run;
  const emptyHost = root.querySelector("#inc-empty");
  const content = root.querySelector("#inc-content");

  if (!run?.run_id) {
    content.classList.add("hidden");
    emptyHost.appendChild(emptyState("No analysed run yet. Pick a dataset in the top bar and click Run Pipeline.", "git-branch"));
    return;
  }

  const incs = [...ctx.filterIncidents()].sort((a, b) => {
    const sa = SEV_ORDER[incidentSeverity(a)] ?? 2;
    const sb = SEV_ORDER[incidentSeverity(b)] ?? 2;
    if (sa !== sb) return sa - sb;
    return Number(b.confidence || 0) - Number(a.confidence || 0);
  });

  if (!incs.length) {
    content.classList.add("hidden");
    emptyHost.appendChild(emptyState("No incidents in this range: no anomalies were linked across services and time.", "git-branch"));
    return;
  }

  const anomsById = new Map((state.anomalies || []).map((a) => [a.anomaly_id, a]));
  const orderedServices = state.meta?.services || [];
  let selectedId = state.activeIncidentId && incs.some((i) => i.incident_id === state.activeIncidentId)
    ? state.activeIncidentId
    : incs[0].incident_id;

  const listCount = root.querySelector("#inc-list-count");
  const listHost = root.querySelector("#inc-list");
  const detailHost = root.querySelector("#inc-detail");

  const renderAll = () => {
    state.activeIncidentId = selectedId;
    listCount.textContent = `${incs.length} incident${incs.length === 1 ? "" : "s"} in scope · most severe first`;
    clear(listHost);

    for (const inc of incs) {
      const isSel = inc.incident_id === selectedId;
      const svcs = inc.services || [];
      const nA = (inc.anomaly_ids || []).length;
      const item = el("div", {
        class: `card card-interactive incident-item${isSel ? " selected" : ""}`,
        onClick: () => {
          selectedId = inc.incident_id;
          renderAll();
        },
      }, [
        el("div", {}, [
          el("strong", { class: "mono", text: inc.incident_id }),
          el("span", { text: ` · ${inc.title || "Untitled incident"}` }),
        ]),
        el("div", { style: { display: "flex", gap: "6px", flexWrap: "wrap" } }, [
          severityBadge(incidentSeverity(inc)),
          inc.needs_review ? statusBadge("warning", "needs review") : chip("confirmed"),
        ]),
        el("div", { class: "section-caption", text: `${fmtTs(inc.start_ts)} · lasted ${fmtDuration(inc.start_ts, inc.end_ts)}` }),
        el("div", { class: "section-caption", text: `Blast radius: ${svcs.length} service${svcs.length === 1 ? "" : "s"}, ${nA} anomal${nA === 1 ? "y" : "ies"}` }),
      ]);
      listHost.appendChild(item);
    }

    const inc = incs.find((x) => x.incident_id === selectedId) || incs[0];
    const tl = [...(inc.timeline || [])].sort((a, b) => String(a.ts || "").localeCompare(String(b.ts || "")));
    const rootSvc = inc.root_cause_candidate || "–";
    const first = tl[0] || {};
    const worst = tl.reduce((best, e) => {
      const rank = { high: 3, medium: 2, low: 1 };
      const ra = rank[e.severity || "low"] || 1;
      const rb = rank[best.severity || "low"] || 1;
      const sa = Number(anomsById.get(e.anomaly_id)?.score || 0);
      const sb = Number(anomsById.get(best.anomaly_id)?.score || 0);
      return (ra > rb || (ra === rb && sa > sb)) ? e : best;
    }, first);

    const others = (inc.services || []).filter((s) => s !== rootSvc);
    const cx = inc.context || {};
    const afterPreds = (state.predictions || []).filter((p) => p.drivers?.label === `just after ${inc.incident_id}`);

    let impactText = others.length ? `${others.join(", ")} (downstream)` : `Contained to ${rootSvc}`;
    if (cx.instances && typeof cx.instances === "object" && cx.instances.count) {
      impactText += ` · ${cx.instances.count} VM instance(s)`;
    }
    if (typeof cx.requests === "number" && cx.requests) {
      impactText += ` · ${cx.requests} request(s)`;
    }

    clear(detailHost);

    // Header Card
    detailHost.appendChild(el("div", { class: "card card-accent-purple" }, [
      el("h2", { text: `${inc.incident_id} · ${inc.title || ""}` }),
      el("div", { style: { display: "flex", gap: "8px", alignItems: "center", flexWrap: "wrap", marginTop: "8px" } }, [
        severityBadge(incidentSeverity(inc)),
        chip(`confidence ${Number(inc.confidence || 0).toFixed(2)}`),
        inc.needs_review ? statusBadge("warning", "needs human review") : null,
        el("span", { class: "section-caption mono", text: `${fmtTs(inc.start_ts)} → ${fmtTs(inc.end_ts)}` }),
      ]),
    ]));

    // RCA 3-part Strip
    const rcaStrip = el("div", { class: "rca-strip" }, [
      el("div", { class: "card rca-box" }, [
        el("div", { class: "rca-eyebrow", text: "Root Cause" }),
        el("strong", { text: rootSvc }),
        el("div", { class: "section-caption", text: `First signal ${first.anomaly_id || "–"} at ${fmtTs(first.ts)}` }),
        el("div", { class: "section-caption", text: niceSignal(first.signal) }),
        first.anomaly_id ? el("div", { style: { marginTop: "auto", paddingTop: "6px" } }, [
          el("button", {
            type: "button",
            class: "btn btn-sm btn-ghost",
            onClick: () => ctx.openEvidence("anomaly", first.anomaly_id),
          }, [icon("file-text", 13), el("span", { text: "Evidence" })]),
        ]) : null,
      ]),
      el("div", { class: "rca-arrow", text: "→" }),
      el("div", { class: "card rca-box" }, [
        el("div", { class: "rca-eyebrow", text: "Critical Failure" }),
        el("div", { style: { display: "flex", alignItems: "center", gap: "6px", flexWrap: "wrap" } }, [
          el("strong", { text: worst.service || "–" }),
          worst.severity ? severityBadge(worst.severity) : null,
        ]),
        el("div", { class: "section-caption", text: `${worst.anomaly_id || "–"} at ${fmtTs(worst.ts)}` }),
        el("div", { class: "section-caption", text: niceSignal(worst.signal) }),
        worst.anomaly_id ? el("div", { style: { marginTop: "auto", paddingTop: "6px" } }, [
          el("button", {
            type: "button",
            class: "btn btn-sm btn-ghost",
            onClick: () => ctx.openEvidence("anomaly", worst.anomaly_id),
          }, [icon("file-text", 13), el("span", { text: "Evidence" })]),
        ]) : null,
      ]),
      el("div", { class: "rca-arrow", text: "→" }),
      el("div", { class: "card rca-box" }, [
        el("div", { class: "rca-eyebrow", text: "Impact" }),
        el("strong", { text: `${(inc.services || []).length} service(s), ${(inc.anomaly_ids || []).length} anomalies` }),
        el("div", { class: "section-caption", text: impactText }),
        el("div", { style: { marginTop: "auto", paddingTop: "6px" } }, [
          el("button", {
            type: "button",
            class: "btn btn-sm btn-ghost",
            onClick: () => ctx.openEvidence("incident", inc.incident_id),
          }, [icon("file-text", 13), el("span", { text: "Incident Evidence" })]),
        ]),
      ]),
    ]);
    detailHost.appendChild(rcaStrip);

    // 3 Summary Cards
    const act = (afterPreds[0]?.actions || [])[0] || {};
    const fl = first.first_line || {};
    const nextText = act.action
      ? `${act.action} (confidence ${act.confidence ?? "–"}, ${act.recovery_time ?? "–"}). Recommendation; a human approves it.`
      : "Needs human review: no playbook action matched.";

    detailHost.appendChild(el("div", { class: "grid grid-3" }, [
      el("div", { class: "card" }, [
        el("div", { class: "rca-eyebrow", text: "Root Cause" }),
        el("div", { style: { fontSize: "0.86rem", marginTop: "4px" }, text: `${rootSvc} is the earliest anomalous component (confidence ${Number(inc.confidence || 0).toFixed(2)}${inc.needs_review ? ", needs review" : ""}).` }),
      ]),
      el("div", { class: "card" }, [
        el("div", { class: "rca-eyebrow", text: "Evidence" }),
        el("div", { style: { fontSize: "0.86rem", marginTop: "4px" } }, [
          el("span", { text: `${tl.length} anomalies · first line ` }),
          el("span", { class: "mono", text: `${fl.file || "–"}:${fl.line || "–"}` }),
          el("span", { text: ` · ${niceSignal(first.signal)}` }),
        ]),
      ]),
      el("div", { class: "card" }, [
        el("div", { class: "rca-eyebrow", text: "Next Steps" }),
        el("div", { style: { fontSize: "0.86rem", marginTop: "4px" }, text: nextText }),
      ]),
    ]));

    // Narrative Disclosure
    if (inc.narrative) {
      const narBody = el("div", { style: { display: "flex", flexDirection: "column", gap: "8px" } }, [
        el("div", { style: { whiteSpace: "pre-wrap", fontSize: "0.88rem" }, text: inc.narrative }),
        el("div", {}, [sourceBadge(inc.narrative_source)]),
      ]);
      detailHost.appendChild(disclosure("Incident Narrative", narBody, { open: document.documentElement.getAttribute("data-projector") !== "true" }));
    }

    // Bottom Split: Evidence Graph + Curated Timeline
    const bottomSplit = el("div", { class: "grid grid-split-3-2" });

    // Left: Evidence Graph + Context
    const graphCol = el("div", { style: { display: "flex", flexDirection: "column", gap: "12px" } });
    graphCol.appendChild(el("div", { class: "section-title" }, [icon("share-2", 16), el("span", { text: "Evidence Graph" })]));
    graphCol.appendChild(el("div", { class: "section-caption", text: "Services → Anomalies → First Log Lines (left to right). Click any node to open its Evidence Drawer." }));
    graphCol.appendChild(el("div", { class: "evidence-graph-wrap" }, [
      buildEvidenceGraphSvg(inc, tl, orderedServices, (kind, ident) => ctx.openEvidence(kind, ident)),
    ]));
    graphCol.appendChild(el("div", { class: "chart-guide" }, [
      el("div", {}, [
        el("strong", { text: "Purpose: " }),
        "Maps how correlated services, anomalies, and first raw log lines link left-to-right in time order, highlighting the root-cause service.",
      ]),
      el("div", {}, [
        el("strong", { text: "Why it matters: " }),
        "Traces how a failure propagated across components and lets you click any node to inspect its exact raw log evidence.",
      ]),
    ]));
    const ctxRows = Object.entries(cx).map(([k, v]) => ({ field: k, value: typeof v === "string" ? v : JSON.stringify(v) }));
    if (ctxRows.length) {
      graphCol.appendChild(disclosure("Context (only what evidence lines show)", dataTable({
        columns: [
          { key: "field", label: "Field" },
          { key: "value", label: "Value" },
        ],
        rows: ctxRows,
      }), { secondary: true }));
    }
    bottomSplit.appendChild(graphCol);

    // Right: Curated Timeline
    const tlCol = el("div", { style: { display: "flex", flexDirection: "column", gap: "10px" } });
    tlCol.appendChild(el("div", { class: "section-title" }, [icon("clock", 16), el("span", { text: "Curated Timeline" })]));

    const items = tl.map((e) => ({
      ts: parseTs(e.ts)?.getTime() || 0,
      time: fmtTimeOnly(e.ts),
      agent: "Log Analysis",
      text: `${e.anomaly_id} in ${e.service}: ${niceSignal(e.signal)}`,
      target: ["anomaly", e.anomaly_id],
    }));

    if (tl.length) {
      const t0Ms = parseTs(tl[0].ts)?.getTime() || 0;
      items.push({
        ts: t0Ms + 1,
        time: fmtTimeOnly(tl[0].ts),
        agent: "Correlation",
        text: `Linked ${tl.length} anomalies into ${inc.incident_id}; root cause ${rootSvc} (confidence ${Number(inc.confidence || 0).toFixed(2)})`,
        target: ["incident", inc.incident_id],
      });
      if ((inc.narrative || "").includes("Zoom (")) {
        const z = inc.narrative.split("Zoom (")[1].split(").")[0];
        items.push({
          ts: t0Ms + 2,
          time: fmtTimeOnly(tl[0].ts),
          agent: "Log Analysis (zoom)",
          text: `Finer windows: ${z})`,
          target: ["incident", inc.incident_id],
        });
      }
    }
    for (const p of afterPreds) {
      items.push({
        ts: parseTs(p.drivers?.as_of)?.getTime() || Date.now(),
        time: fmtTimeOnly(p.drivers?.as_of),
        agent: "Prediction",
        text: `${p.prediction_id}: ${p.service} ${RISK_MAP[p.risk]?.label || p.risk} (${Math.round(Number(p.risk_score || 0))})`,
        target: ["prediction", p.prediction_id],
      });
    }
    items.sort((a, b) => a.ts - b.ts);

    const feed = el("div", { class: "timeline-feed" });
    for (const it of items) {
      feed.appendChild(el("div", { class: "card timeline-entry" }, [
        el("div", { style: { display: "flex", alignItems: "center", gap: "8px", flexWrap: "wrap" } }, [
          el("span", { class: "mono section-caption", text: it.time }),
          chip(it.agent),
        ]),
        el("div", { style: { fontSize: "0.86rem" }, text: it.text }),
        el("div", {}, [
          el("button", {
            type: "button",
            class: "btn btn-sm btn-ghost",
            onClick: () => ctx.openEvidence(it.target[0], it.target[1]),
          }, [icon("file-text", 13), el("span", { text: "Evidence" })]),
        ]),
      ]));
    }
    tlCol.appendChild(feed);
    bottomSplit.appendChild(tlCol);
    detailHost.appendChild(bottomSplit);

    refreshIcons(root);
  };

  renderAll();
}
