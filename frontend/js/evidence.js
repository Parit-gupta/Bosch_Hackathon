/**
 * Global right-side slide-over Evidence Drawer.
 * Supports four entity types: anomaly, incident, prediction, line.
 * Tabs: Signals | Log Lines (+ 5-line context toggle) | What's Different (BubbleUp) | Raw JSON.
 */
import { api } from "./api.js";
import { disposeChart, renderBubbleUpChart } from "./charts.js";
import {
  chip,
  clear,
  dataTable,
  DETECTORS,
  el,
  emptyState,
  errorState,
  fmtMetric,
  fmtTs,
  loadingSkeleton,
  logViewer,
  METRIC_LABEL,
  niceSignal,
  refreshIcons,
  riskBadge,
  severityBadge,
  statusBadge,
  templateHighlight,
} from "./components.js";

let _drawerCharts = [];
let _abort = null;
let _isOpen = false;

function cleanupDrawerCharts() {
  for (const c of _drawerCharts) disposeChart(c);
  _drawerCharts = [];
}

export function initEvidenceDrawer() {
  const backdrop = document.getElementById("drawer-backdrop");
  const closeBtn = document.getElementById("drawer-close-btn");
  backdrop?.addEventListener("click", closeEvidence);
  closeBtn?.addEventListener("click", closeEvidence);
  document.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape" && _isOpen) {
      closeEvidence();
    }
  });
}

export function closeEvidence() {
  _isOpen = false;
  if (_abort) {
    _abort.abort();
    _abort = null;
  }
  cleanupDrawerCharts();
  document.getElementById("drawer-backdrop")?.classList.remove("open");
  const drawer = document.getElementById("evidence-drawer");
  if (drawer) {
    drawer.classList.remove("open");
    drawer.setAttribute("aria-hidden", "true");
  }
}

export async function openEvidence(kind, ident, appCtx) {
  const backdrop = document.getElementById("drawer-backdrop");
  const drawer = document.getElementById("evidence-drawer");
  const head = document.getElementById("drawer-header-content");
  const body = document.getElementById("drawer-body");
  if (!drawer || !head || !body) return;

  if (_abort) _abort.abort();
  _abort = new AbortController();
  const { signal } = _abort;
  cleanupDrawerCharts();

  _isOpen = true;
  backdrop?.classList.add("open");
  drawer.classList.add("open");
  drawer.setAttribute("aria-hidden", "false");

  clear(head);
  clear(body);
  head.appendChild(el("div", { class: "card-title", text: `Evidence · ${ident}` }));
  head.appendChild(el("div", { class: "section-caption", text: `Loading ${kind} details…` }));
  body.appendChild(loadingSkeleton(160));
  refreshIcons(drawer);

  try {
    if (kind === "anomaly") {
      const a = await api.anomalyDetail(ident, signal);
      renderAnomalyDrawer(head, body, a, signal);
    } else if (kind === "incident") {
      const inc = await api.incidentDetail(ident, signal);
      renderIncidentDrawer(head, body, inc, signal);
    } else if (kind === "prediction") {
      const preds = appCtx?.state?.predictions?.length ? appCtx.state.predictions : await api.predictions({ limit: 200, signal });
      const p = preds.find((x) => x.prediction_id === ident);
      if (!p) throw new Error(`Prediction ${ident} not found in the latest run.`);
      renderPredictionDrawer(head, body, p, appCtx, signal);
    } else if (kind === "line") {
      const idx = String(ident).lastIndexOf(":");
      const file = idx > 0 ? ident.slice(0, idx) : ident;
      const line = idx > 0 ? Number(ident.slice(idx + 1)) : 1;
      const rows = await api.contextLines(file, line, 5, signal);
      clear(head);
      clear(body);
      head.appendChild(el("div", { class: "card-title mono", text: `${file}:${line}` }));
      head.appendChild(el("div", { class: "section-caption", text: "Raw log line with ±5 lines of surrounding context" }));
      body.appendChild(logViewer(rows, { focusSet: new Set([`${file}:${line}`]) }));
    }
    refreshIcons(drawer);
  } catch (err) {
    if (err.name === "AbortError") return;
    clear(body);
    body.appendChild(errorState("Unable to load evidence", err.message));
    refreshIcons(drawer);
  }
}

function buildTabs(container, tabDefs) {
  const bar = el("div", { class: "tabs", role: "tablist" });
  const pane = el("div", { style: { display: "flex", flexDirection: "column", gap: "12px" } });

  const activate = (idx) => {
    cleanupDrawerCharts();
    Array.from(bar.children).forEach((b, i) => {
      b.classList.toggle("active", i === idx);
      b.setAttribute("aria-selected", String(i === idx));
    });
    clear(pane);
    tabDefs[idx].render(pane);
    refreshIcons(pane);
  };

  tabDefs.forEach((t, idx) => {
    bar.appendChild(el("button", {
      type: "button",
      class: `tab-btn${idx === 0 ? " active" : ""}`,
      role: "tab",
      "aria-selected": String(idx === 0),
      text: t.label,
      onClick: () => activate(idx),
    }));
  });

  container.appendChild(bar);
  container.appendChild(pane);
  activate(0);
}

async function renderWhatsDifferent(pane, { service, t0, t1, signal }) {
  pane.appendChild(loadingSkeleton(180));
  try {
    const res = await api.evidenceDiff({ service, t0, t1, top: 8, signal });
    clear(pane);
    if (!res.has_baseline) {
      pane.appendChild(emptyState("No baseline period in this run, so there is nothing to compare against.", "sliders"));
      return;
    }
    const labels = [
      ["template_id", "Message type"],
      ["level", "Log level"],
      ["host", "Host"],
    ];
    let any = false;
    for (const [field, label] of labels) {
      const rows = res.fields?.[field];
      if (!rows || !rows.length) continue;
      any = true;
      const box = el("div", { class: "card" });
      const chartDiv = el("div", { class: "chart-box" });
      box.appendChild(chartDiv);
      pane.appendChild(box);
      const chart = renderBubbleUpChart(chartDiv, { title: `By ${label}: biggest differences first`, rows });
      if (chart) _drawerCharts.push(chart);

      if (field === "template_id" && res.templates) {
        const list = el("div", { style: { marginTop: "10px", display: "flex", flexDirection: "column", gap: "4px" } });
        for (const r of rows.slice(0, 5)) {
          list.appendChild(el("div", { class: "section-caption" }, [
            el("strong", { text: `${r.v} ` }),
            templateHighlight(res.templates[r.v] || ""),
          ]));
        }
        box.appendChild(list);
      }
    }
    if (!any) {
      pane.appendChild(emptyState("No distribution differences found for this window.", "bar-chart-2"));
    }
  } catch (err) {
    if (err.name === "AbortError") return;
    clear(pane);
    pane.appendChild(errorState("Comparison failed", err.message));
  }
}

function renderAnomalyDrawer(head, body, a, signal) {
  clear(head);
  clear(body);
  head.appendChild(el("div", { class: "card-title", text: `${a.anomaly_id} · ${a.service}` }));
  const badgeRow = el("div", { style: { display: "flex", gap: "6px", flexWrap: "wrap", marginTop: "6px" } }, [
    severityBadge(a.severity),
    chip(a.is_normal_spike ? "normal spike" : "real anomaly"),
    a.needs_review ? statusBadge("warning", "needs human review") : null,
  ]);
  head.appendChild(badgeRow);
  const sub = `${fmtTs(a.window_start)} → ${fmtTs(a.window_end)} · ${a.scope || "window"}${a.session_id ? ` · session ${a.session_id}` : ""}`;
  head.appendChild(el("div", { class: "section-caption mono", style: { marginTop: "6px" }, text: sub }));

  const focusSet = new Set((a.evidence_line_nos || []).map((r) => `${r.file}:${r.line}`));

  buildTabs(body, [
    {
      label: "Signals",
      render: (pane) => {
        const sigs = (a.signals || []).filter((s) => s && typeof s === "object");
        if (sigs.length) {
          pane.appendChild(dataTable({
            columns: [
              { key: "metric", label: "Metric", render: (s) => METRIC_LABEL[s.metric] || s.metric },
              { key: "observed", label: "Observed", align: "right", render: (s) => fmtMetric(s.metric, s.observed) },
              { key: "baseline", label: "Baseline", align: "right", render: (s) => fmtMetric(s.metric, s.baseline) },
              { key: "z", label: "Z-score", align: "right", render: (s) => (s.z !== undefined && s.z !== null ? Number(s.z).toFixed(2) : "–") },
            ],
            rows: sigs,
          }));
        } else {
          pane.appendChild(el("div", {
            class: "section-caption",
            text: "No metric signal: this anomaly comes from message types (see detector votes below).",
          }));
        }

        const votes = Object.entries(a.votes || {}).map(([k, v]) => ({
          detector: `${k} ${DETECTORS[k] || ""}`.trim(),
          voted: v?.fired ? "yes" : "no",
          score: v?.score !== undefined && v?.score !== null ? Number(v.score).toFixed(2) : "–",
          reason: niceSignal(v?.reason || ""),
        }));
        pane.appendChild(dataTable({
          columns: [
            { key: "detector", label: "Detector" },
            {
              key: "voted",
              label: "Voted",
              render: (r) => (r.voted === "yes" ? statusBadge("critical", "fired") : chip("quiet")),
            },
            { key: "score", label: "Score", align: "right" },
            { key: "reason", label: "Reason" },
          ],
          rows: votes,
          emptyText: "No detector votes recorded.",
        }));
        if (a.reason) pane.appendChild(el("div", { class: "section-caption", text: a.reason }));
      },
    },
    {
      label: "Log Lines",
      render: (pane) => {
        const rows = a.evidence || [];
        const viewerHost = el("div");
        if (rows.length) {
          const toggle = el("input", { type: "checkbox", class: "toggle-input" });
          const label = el("label", { class: "toggle-label" }, [
            toggle,
            el("span", { text: "Show ±5 lines of context around first evidence line" }),
          ]);
          toggle.addEventListener("change", async () => {
            clear(viewerHost);
            if (!toggle.checked) {
              viewerHost.appendChild(logViewer(rows, { focusSet }));
              refreshIcons(viewerHost);
              return;
            }
            viewerHost.appendChild(loadingSkeleton(120));
            try {
              const ctxRows = await api.contextLines(rows[0].file, rows[0].line, 5, signal);
              clear(viewerHost);
              viewerHost.appendChild(logViewer(ctxRows, { focusSet }));
              refreshIcons(viewerHost);
            } catch (err) {
              if (err.name === "AbortError") return;
              clear(viewerHost);
              viewerHost.appendChild(errorState("Context unavailable", err.message));
            }
          });
          pane.appendChild(label);
        }
        viewerHost.appendChild(logViewer(rows, { focusSet }));
        pane.appendChild(viewerHost);
      },
    },
    {
      label: "What's Different",
      render: (pane) => renderWhatsDifferent(pane, { service: a.service, t0: a.window_start, t1: a.window_end, signal }),
    },
    {
      label: "Raw JSON",
      render: (pane) => {
        pane.appendChild(el("pre", { class: "json-pre", text: JSON.stringify(a, null, 2) }));
      },
    },
  ]);
}

function renderIncidentDrawer(head, body, inc, signal) {
  clear(head);
  clear(body);
  head.appendChild(el("div", { class: "card-title", text: `${inc.incident_id} · ${inc.title || ""}` }));
  head.appendChild(el("div", {
    class: "section-caption mono",
    style: { marginTop: "4px" },
    text: `${fmtTs(inc.start_ts)} → ${fmtTs(inc.end_ts)} · root cause: ${inc.root_cause_candidate || "–"}`,
  }));

  const tl = inc.timeline || [];
  buildTabs(body, [
    {
      label: "Signals",
      render: (pane) => {
        pane.appendChild(dataTable({
          columns: [
            { key: "anomaly_id", label: "Anomaly", render: (r) => el("span", { class: "mono", text: r.anomaly_id }) },
            { key: "service", label: "Service" },
            { key: "ts", label: "Time", render: (r) => fmtTs(r.ts) },
            { key: "signal", label: "Signal", render: (r) => niceSignal(r.signal) },
          ],
          rows: tl,
          emptyText: "No timeline signals recorded.",
        }));
      },
    },
    {
      label: "Log Lines",
      render: async (pane) => {
        const refs = tl.filter((e) => e.first_line).map((e) => ({ file: e.first_line.file, line: e.first_line.line }));
        if (!refs.length) {
          pane.appendChild(emptyState("No evidence log lines attached to this incident.", "file-text"));
          return;
        }
        pane.appendChild(loadingSkeleton(120));
        try {
          const rows = await api.linesBatch(refs, 12, signal);
          clear(pane);
          const focusSet = new Set(refs.map((r) => `${r.file}:${r.line}`));
          pane.appendChild(logViewer(rows, { focusSet }));
          refreshIcons(pane);
        } catch (err) {
          if (err.name === "AbortError") return;
          clear(pane);
          pane.appendChild(errorState("Unable to load log lines", err.message));
        }
      },
    },
    {
      label: "What's Different",
      render: (pane) => renderWhatsDifferent(pane, {
        service: inc.root_cause_candidate,
        t0: inc.start_ts,
        t1: inc.end_ts,
        signal,
      }),
    },
    {
      label: "Raw JSON",
      render: (pane) => {
        pane.appendChild(el("pre", { class: "json-pre", text: JSON.stringify(inc, null, 2) }));
      },
    },
  ]);
}

function renderPredictionDrawer(head, body, p, appCtx, signal) {
  clear(head);
  clear(body);
  head.appendChild(el("div", { class: "card-title", text: `${p.prediction_id} · ${p.service}` }));
  head.appendChild(el("div", { style: { display: "flex", gap: "6px", flexWrap: "wrap", marginTop: "6px" } }, [
    riskBadge(p.risk, ` · ${Math.round(Number(p.risk_score || 0))}`),
    p.needs_review ? statusBadge("warning", "needs human review") : null,
  ]));

  const drivers = p.drivers || {};
  buildTabs(body, [
    {
      label: "Signals",
      render: (pane) => {
        const factors = drivers.factors || [];
        pane.appendChild(dataTable({
          columns: [
            { key: "factor", label: "Factor" },
            { key: "points", label: "Points", align: "right", render: (r) => `+${Math.round(Number(r.points || 0))}` },
            { key: "detail", label: "Detail", render: (r) => niceSignal(r.detail) },
          ],
          rows: factors,
          emptyText: "No scoring factors listed.",
        }));
        if (drivers.trends?.length) {
          pane.appendChild(el("h3", { style: { marginTop: "8px" }, text: "Fitted trends" }));
          pane.appendChild(dataTable({
            columns: [
              { key: "metric", label: "Metric", render: (t) => METRIC_LABEL[t.metric] || t.metric },
              { key: "current", label: "Current", align: "right", render: (t) => fmtMetric(t.metric, t.current) },
              { key: "alarm", label: "Threshold", align: "right", render: (t) => fmtMetric(t.metric, t.alarm) },
              { key: "r2", label: "R²", align: "right" },
              { key: "confidence", label: "Confidence" },
            ],
            rows: drivers.trends,
          }));
        }
      },
    },
    {
      label: "Log Lines",
      render: async (pane) => {
        const allAnoms = appCtx?.state?.anomalies || [];
        const refs = [];
        for (const aid of p.evidence_ids || []) {
          const a = allAnoms.find((x) => x.anomaly_id === aid);
          if (a?.evidence_line_nos) refs.push(...a.evidence_line_nos.slice(0, 3));
        }
        if (!refs.length) {
          pane.appendChild(emptyState("No evidence log lines linked to this prediction.", "file-text"));
          return;
        }
        pane.appendChild(loadingSkeleton(120));
        try {
          const rows = await api.linesBatch(refs, 12, signal);
          clear(pane);
          pane.appendChild(logViewer(rows));
          refreshIcons(pane);
        } catch (err) {
          if (err.name === "AbortError") return;
          clear(pane);
          pane.appendChild(errorState("Unable to load log lines", err.message));
        }
      },
    },
    {
      label: "Raw JSON",
      render: (pane) => {
        pane.appendChild(el("pre", { class: "json-pre", text: JSON.stringify(p, null, 2) }));
      },
    },
  ]);
}
