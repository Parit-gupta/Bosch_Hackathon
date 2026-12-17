import { renderOverviewTimeline, renderSeverityDoughnut, renderStackedServiceBars } from "../charts.js";
import {
  clear,
  colorOf,
  dataTable,
  disclosure,
  el,
  emptyState,
  etaText,
  fmtInt,
  fmtMetric,
  fmtTs,
  icon,
  inputLabel,
  niceSignal,
  refreshIcons,
  RISK_MAP,
  riskBadge,
  SEVERITY_MAP,
  sparklineSvg,
  statTile,
  STATUS_MAP,
  statusBadge,
} from "../components.js";

export async function mount(root, ctx) {
  const { state } = ctx;
  const run = state.meta?.run;
  const demoBtn = root.querySelector("#ov-demo-btn");
  demoBtn?.addEventListener("click", () => ctx.startDemoMode());

  const emptyHost = root.querySelector("#ov-empty");
  const content = root.querySelector("#ov-content");

  if (!run?.run_id) {
    content.classList.add("hidden");
    emptyHost.appendChild(emptyState(
      "No analysed run yet. Pick a dataset in the top bar and click Run Pipeline, or stream logs on the Live Stream page.",
      "radar"
    ));
    return;
  }

  root.querySelector("#ov-run-meta").textContent =
    `Run ${run.run_id} · ${inputLabel(run.input_path)} · finished ${fmtTs(run.finished_at)}`;

  const order = state.meta?.services || [];
  const allAnoms = ctx.filterAnomalies();
  const realAnoms = allAnoms.filter((a) => !a.is_normal_spike);
  const incs = ctx.filterIncidents();
  const preds = ctx.filterPredictions();
  const scopedW = ctx.filterWindows();

  // ---------------- KPI Row ----------------
  const kpiHost = root.querySelector("#ov-kpis");
  clear(kpiHost);

  const bySev = { high: 0, medium: 0, low: 0 };
  for (const a of realAnoms) bySev[a.severity || "low"] = (bySev[a.severity || "low"] || 0) + 1;

  // Volume per window_start
  const volMap = new Map();
  for (const w of scopedW) {
    const k = String(w.window_start);
    volMap.set(k, (volMap.get(k) || 0) + Number(w.n_logs || 0));
  }
  const totals = Array.from(volMap.entries())
    .sort((a, b) => a[0].localeCompare(b[0]))
    .map(([window_start, n_logs]) => ({ window_start, n_logs }));

  // Anomaly counts over windows
  const anomPerWin = new Map();
  for (const a of realAnoms) {
    const k = String(a.window_start).slice(0, 16);
    anomPerWin.set(k, (anomPerWin.get(k) || 0) + 1);
  }
  const anomSpark = Array.from(anomPerWin.entries()).sort((a, b) => a[0].localeCompare(b[0])).map((x) => x[1]);

  // Error rate vs baseline
  const sumScopedErr = scopedW.reduce((s, w) => s + Number(w.n_error || 0), 0);
  const sumScopedLogs = scopedW.reduce((s, w) => s + Number(w.n_logs || 0), 0);
  const baseW = (state.windows || []).filter((w) => w.in_baseline);
  const sumBaseErr = baseW.reduce((s, w) => s + Number(w.n_error || 0), 0);
  const sumBaseLogs = baseW.reduce((s, w) => s + Number(w.n_logs || 0), 0);

  const errNow = scopedW.length ? sumScopedErr / Math.max(1, sumScopedLogs) : null;
  const errBase = baseW.length ? sumBaseErr / Math.max(1, sumBaseLogs) : null;

  const topPred = preds.length ? [...preds].sort((a, b) => Number(b.risk_score || 0) - Number(a.risk_score || 0))[0] : null;

  kpiHost.appendChild(statTile({
    label: "Lines Analysed",
    value: fmtInt(run.n_lines),
    sub: `Parse rate ${(100 * Number(run.parse_rate || 0)).toFixed(1)}%`,
    sparkValues: totals.map((t) => t.n_logs),
    sparkColor: "var(--cyan)",
  }));

  kpiHost.appendChild(statTile({
    label: "Services",
    value: fmtInt(order.length),
    sub: order.slice(0, 3).join(", ") + (order.length > 3 ? " …" : ""),
  }));

  kpiHost.appendChild(statTile({
    label: "Anomalies",
    value: fmtInt(realAnoms.length),
    sub: `${bySev.high} critical · ${bySev.medium} major · ${bySev.low} minor`,
    sparkValues: anomSpark,
    sparkColor: "var(--coral)",
    tone: bySev.high > 0 ? "critical" : realAnoms.length > 0 ? "warning" : "good",
  }));

  kpiHost.appendChild(statTile({
    label: "Active Incidents",
    value: fmtInt(incs.length),
    sub: `${incs.filter((i) => i.needs_review).length} need human review`,
    tone: incs.length > 0 ? "warning" : "good",
  }));

  if (topPred) {
    const subWrap = el("div", { style: { display: "flex", flexDirection: "column", gap: "4px", marginTop: "4px" } }, [
      riskBadge(topPred.risk),
      el("span", { text: etaText(topPred, false) }),
    ]);
    kpiHost.appendChild(statTile({
      label: "Highest Risk",
      value: topPred.service,
      sub: subWrap,
      isText: true,
      tone: RISK_MAP[topPred.risk]?.role || "warning",
      help: `${topPred.prediction_id}, as of ${topPred.drivers?.as_of || "–"}`,
      onClick: () => ctx.navigate("predictions"),
    }));
  } else {
    kpiHost.appendChild(statTile({
      label: "Highest Risk",
      value: "–",
      sub: "No prediction in this range",
    }));
  }

  if (errNow !== null && errBase !== null) {
    const deltaPts = 100 * (errNow - errBase);
    kpiHost.appendChild(statTile({
      label: "Error Rate",
      value: `${(100 * errNow).toFixed(2)}%`,
      delta: `${deltaPts > 0 ? "▲" : "▼"} ${Math.abs(deltaPts).toFixed(2)} pts vs baseline ${(100 * errBase).toFixed(2)}%`,
      good: deltaPts <= 0,
      tone: deltaPts > 0.5 ? "critical" : deltaPts > 0 ? "warning" : "good",
    }));
  }

  // ---------------- Service Health Grid ----------------
  const svcHost = root.querySelector("#ov-services");
  clear(svcHost);

  const bestPredBySvc = new Map();
  for (const p of preds) {
    const cur = bestPredBySvc.get(p.service);
    if (!cur || Number(p.risk_score || 0) > Number(cur.risk_score || 0)) bestPredBySvc.set(p.service, p);
  }

  const visibleSvcs = state.selectedServices.length ? state.selectedServices : order;
  const svcItems = visibleSvcs.map((svc) => {
    const sa = realAnoms.filter((a) => a.service === svc);
    const roles = sa.map((a) => (SEVERITY_MAP[a.severity || "low"] || SEVERITY_MAP.low).role);
    const p = bestPredBySvc.get(svc);
    if (p && RISK_MAP[p.risk]) roles.push(RISK_MAP[p.risk].role);
    const worst = roles.length
      ? roles.reduce((a, b) => (STATUS_MAP[b].rank > STATUS_MAP[a].rank ? b : a), "good")
      : "good";
    return { svc, worst, rank: STATUS_MAP[worst].rank, sa, p };
  }).sort((a, b) => (b.rank - a.rank) || a.svc.localeCompare(b.svc));

  if (!svcItems.length) {
    svcHost.appendChild(emptyState("No services match the current filter.", "layers"));
  } else {
    for (const item of svcItems.slice(0, 16)) {
      const sw = scopedW.filter((w) => w.service === item.svc)
        .sort((a, b) => String(a.window_start).localeCompare(String(b.window_start)));
      const errSeries = sw.map((w) => Number(w.error_rate || 0) * 100);
      const p95Vals = sw.map((w) => w.p95_latency_ms).filter((v) => v !== null && v !== undefined).map(Number);

      let facts = `${item.sa.length} open anomal${item.sa.length === 1 ? "y" : "ies"}`;
      if (p95Vals.length) {
        facts += ` · p95 ${fmtMetric("p95_latency_ms", p95Vals[p95Vals.length - 1])} (peak ${fmtMetric("p95_latency_ms", Math.max(...p95Vals))})`;
      }
      if (item.p) {
        facts += ` · ${RISK_MAP[item.p.risk]?.label || item.p.risk} ${Math.round(Number(item.p.risk_score || 0))}`;
      }

      const svcColor = colorOf(item.svc, order);
      const card = el("div", { class: "card card-interactive service-card" }, [
        el("div", { class: "service-card-head" }, [
          el("div", { class: "service-name", title: item.svc }, [
            el("span", { class: "color-dot", style: { background: svcColor } }),
            el("span", { text: item.svc }),
          ]),
          statusBadge(item.worst),
        ]),
        el("div", { class: "section-caption", text: "Error rate trend" }),
        sparklineSvg(errSeries, { color: svcColor, width: 220, height: 28 }) || el("div", { class: "section-caption", text: "Flat / single window" }),
        el("div", { class: "section-caption", text: facts }),
        el("div", { style: { marginTop: "auto" } }, [
          el("button", {
            type: "button",
            class: "btn btn-sm btn-ghost",
            onClick: () => {
              ctx.setServices([item.svc]);
              ctx.navigate("anomalies");
            },
          }, [el("span", { text: "Open anomalies" }), icon("arrow-right", 14)]),
        ]),
      ]);
      svcHost.appendChild(card);
    }
  }

  // ---------------- Top Risks Now ----------------
  const riskHost = root.querySelector("#ov-risks");
  clear(riskHost);
  const risky = preds
    .filter((p) => p.risk === "H" || p.risk === "M")
    .sort((a, b) => Number(b.risk_score || 0) - Number(a.risk_score || 0))
    .slice(0, 3);

  if (!risky.length) {
    riskHost.style.gridTemplateColumns = "1fr";
    riskHost.appendChild(emptyState("No High or Medium risk in this range. The baseline looks normal.", "shield-check"));
  } else {
    for (const p of risky) {
      const d = p.drivers || {};
      const f0 = (d.factors || [])[0] || {};
      const act = (p.actions || [])[0] || {};
      const toneCls = p.risk === "H" ? "card-accent-coral" : "card-accent-amber";

      const card = el("div", { class: `card risk-card ${toneCls}` }, [
        el("div", { style: { display: "flex", justifyContent: "space-between", alignItems: "center", gap: "8px", flexWrap: "wrap" } }, [
          el("div", {}, [
            el("strong", { text: p.service }),
            el("span", { class: "section-caption mono", text: ` · ${p.prediction_id}` }),
          ]),
          riskBadge(p.risk, ` · ${Math.round(Number(p.risk_score || 0))}`),
        ]),
        el("div", {
          class: "section-caption",
          text: `As of ${d.as_of || "–"} (${d.label || "latest"}) · ${etaText(p)}`,
        }),
        el("div", { style: { fontSize: "0.86rem" } }, [
          el("strong", { text: "Why: " }),
          el("span", { text: niceSignal(f0.detail || f0.factor || "–") }),
        ]),
        el("div", { style: { fontSize: "0.86rem" } }, [
          el("strong", { text: "Next: " }),
          el("span", { text: `${act.action || "Needs human review"} ` }),
          act.confidence ? el("span", { class: "section-caption", text: `(confidence ${act.confidence}, human approves)` }) : null,
        ]),
        el("div", { class: "risk-card-actions" }, [
          el("button", {
            type: "button",
            class: "btn btn-sm btn-cyan",
            onClick: () => {
              state.activePredictionId = p.prediction_id;
              ctx.navigate("predictions");
            },
          }, [el("span", { text: "Predictions" }), icon("arrow-right", 13)]),
          el("button", {
            type: "button",
            class: "btn btn-sm",
            onClick: () => ctx.openEvidence("prediction", p.prediction_id),
          }, [icon("file-text", 13), el("span", { text: "Evidence" })]),
        ]),
      ]);
      riskHost.appendChild(card);
    }
  }

  // ---------------- Risk Distribution, Affected Services & Severity Doughnut ----------------
  const riskDistBox = root.querySelector("#ov-risk-dist-chart");
  const riskDistNote = root.querySelector("#ov-risk-dist-note");
  const affectedBox = root.querySelector("#ov-affected-chart");
  const affectedNote = root.querySelector("#ov-affected-note");
  const sevBox = root.querySelector("#ov-severity-chart");
  const sevNote = root.querySelector("#ov-severity-note");

  const svcsRS = Array.from(new Set([...preds.map((p) => p.service), ...realAnoms.map((a) => a.service)])).sort();
  if (!svcsRS.length) {
    riskDistBox.replaceWith(emptyState("No risk ratings in this range.", "bar-chart-2"));
    affectedBox.replaceWith(emptyState("No anomalies in this range.", "bar-chart-2"));
  } else {
    const riskStacks = [
      { code: "H", name: "High", role: "critical" },
      { code: "M", name: "Medium", role: "warning" },
      { code: "L", name: "Low", role: "good" },
    ].map((lv) => ({
      name: lv.name,
      role: lv.role,
      values: svcsRS.map((s) => preds.filter((p) => p.service === s && p.risk === lv.code).length),
    })).filter((st) => st.values.some((v) => v > 0));

    if (riskStacks.length) {
      renderStackedServiceBars(riskDistBox, { services: svcsRS, stacks: riskStacks, unitLabel: "ratings" });
      const hm = Array.from(new Set(preds.filter((p) => p.risk === "H" || p.risk === "M").map((p) => p.service)));
      riskDistNote.textContent = hm.length
        ? `${hm.join(", ")} reached High or Medium risk. Counts reflect calibrated ratings across the run.`
        : "No service reached Medium or High risk at any rated moment.";
    } else {
      riskDistBox.replaceWith(emptyState("No prediction ratings in this range.", "bar-chart-2"));
    }

    const anomStacks = [
      { code: "high", name: "Critical", role: "critical" },
      { code: "medium", name: "Major", role: "serious" },
      { code: "low", name: "Minor", role: "warning" },
    ].map((lv) => ({
      name: lv.name,
      role: lv.role,
      values: svcsRS.map((s) => realAnoms.filter((a) => a.service === s && (a.severity || "low") === lv.code).length),
    })).filter((st) => st.values.some((v) => v > 0));

    if (anomStacks.length) {
      renderStackedServiceBars(affectedBox, { services: svcsRS, stacks: anomStacks, unitLabel: "anomalies" });
      const topSvcAnom = svcsRS.reduce((best, s) => {
        const c = realAnoms.filter((a) => a.service === s).length;
        return c > best.c ? { s, c } : best;
      }, { s: svcsRS[0], c: 0 });
      affectedNote.textContent = `${topSvcAnom.s} accounts for ${topSvcAnom.c} of ${realAnoms.length} flagged anomalies — pinpoint where to inspect first.`;
    } else {
      affectedBox.replaceWith(emptyState("No flagged anomalies in this range.", "shield-check"));
    }
  }

  const rawLevels = Object.entries(state.profile?.profile?.levels || {})
    .filter(([, n]) => Number(n) > 0)
    .sort((a, b) => Number(b[1]) - Number(a[1]));
  if (rawLevels.length) {
    renderSeverityDoughnut(sevBox, { levels: rawLevels });
    const hasErrWarn = rawLevels.some(([k]) => ["ERROR", "FATAL", "WARN", "WARNING"].includes(String(k).toUpperCase()));
    const guessed = Number(state.profile?.profile?.n_levels_guessed || 0);
    sevNote.textContent = guessed
      ? `${fmtInt(guessed)} lines had no explicit level tag (guessed from words; guessed levels never vote — Drain3 + ML catch failures instead).`
      : hasErrWarn
        ? "Original log severity breakdown emitted by services."
        : "No ERROR/WARN tags in raw logs — LogPulse relies on Drain3 templates and ML detectors rather than keyword grep.";
  } else {
    sevBox.replaceWith(emptyState("No raw log level statistics recorded.", "pie-chart"));
  }

  // ---------------- Timeline Strip ----------------
  const chartBox = root.querySelector("#ov-timeline-chart");
  const tableHost = root.querySelector("#ov-timeline-table");
  clear(tableHost);

  if (!totals.length) {
    chartBox.replaceWith(emptyState("No time windows in this range.", "clock"));
  } else {
    renderOverviewTimeline(chartBox, {
      totals,
      anomalies: realAnoms,
      onBrush: (t0, t1) => ctx.setCustomRange(t0, t1),
      onAnomalyClick: (aid) => ctx.openEvidence("anomaly", aid),
    });
    tableHost.appendChild(disclosure("Table view (volume per window)", dataTable({
      columns: [
        { key: "window_start", label: "Window", render: (r) => fmtTs(r.window_start) },
        { key: "n_logs", label: "Lines", align: "right", render: (r) => fmtInt(r.n_logs) },
      ],
      rows: totals,
    }), { secondary: true }));
  }

  refreshIcons(root);
}
