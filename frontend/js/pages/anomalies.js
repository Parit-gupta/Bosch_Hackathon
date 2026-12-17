import {
  renderDetectorTimelineChart,
  renderFlaggedPerWindowChart,
  renderNormalBandChart,
  renderSwimLanes,
} from "../charts.js";
import {
  chip,
  clear,
  dataTable,
  DETECTORS,
  disclosure,
  el,
  emptyState,
  fmtMetric,
  fmtTimeOnly,
  fmtTs,
  METRIC_LABEL,
  parseTs,
  refreshIcons,
  SEVERITY_MAP,
  severityBadge,
  statusBadge,
} from "../components.js";

const PAGE_SIZE = 25;
const METRIC_OPTS = [
  ["error_rate", "Error rate"],
  ["n_logs", "Log volume"],
  ["p95_latency_ms", "Latency p95"],
  ["ram_pct", "RAM %"],
];

function median(arr) {
  if (!arr.length) return 0;
  const s = [...arr].sort((a, b) => a - b);
  const mid = Math.floor(s.length / 2);
  return s.length % 2 ? s[mid] : (s[mid - 1] + s[mid]) / 2;
}

function typicalActual(a) {
  const sigs = (a.signals || []).filter((s) => s && typeof s === "object" && s.metric);
  if (!sigs.length) return "message mix differs (see detector votes)";
  const top = sigs.reduce((best, s) => (Math.abs(Number(s.z || 0)) > Math.abs(Number(best.z || 0)) ? s : best), sigs[0]);
  return `${METRIC_LABEL[top.metric] || top.metric}: ${fmtMetric(top.metric, top.baseline)} → ${fmtMetric(top.metric, top.observed)}`;
}

export async function mount(root, ctx) {
  const { state } = ctx;
  const run = state.meta?.run;
  const emptyHost = root.querySelector("#an-empty");
  const content = root.querySelector("#an-content");

  if (!run?.run_id) {
    content.classList.add("hidden");
    emptyHost.appendChild(emptyState("No analysed run yet. Pick a dataset in the top bar and click Run Pipeline.", "shield-alert"));
    return;
  }

  const allScoped = ctx.filterAnomalies();
  const realAnoms = allScoped.filter((a) => !a.is_normal_spike);
  const scopedW = ctx.filterWindows();
  const fullOrder = state.meta?.services || [];
  const order = state.selectedServices.length ? fullOrder.filter((s) => state.selectedServices.includes(s)) : fullOrder;

  // ---------------- 1. Swim Lanes Heatmap ----------------
  const swimSection = root.querySelector("#an-swim-section");
  const swimChart = root.querySelector("#an-swim-chart");
  const swimCaption = root.querySelector("#an-swim-caption");

  if (!realAnoms.length || !scopedW.length) {
    clear(swimChart);
    swimChart.appendChild(emptyState("No anomalies in this range. The baseline looks normal.", "shield-check"));
  } else {
    const startSet = new Set();
    for (const w of scopedW) {
      if (Number(w.n_logs || 0) > 0) startSet.add(String(w.window_start));
    }
    const starts = Array.from(startSet).sort();
    const bucketSize = Math.max(1, Math.ceil(starts.length / 100));
    const colStarts = starts.filter((_, i) => i % bucketSize === 0);
    const colOf = new Map();
    starts.forEach((s, i) => colOf.set(s, Math.floor(i / bucketSize)));
    const labels = colStarts.map((s) => fmtTs(s).slice(5, 16));

    const cellMap = new Map();
    let maxScore = 7;
    for (const a of realAnoms) {
      const rIdx = order.indexOf(a.service);
      if (rIdx < 0) continue;
      const aStart = parseTs(a.window_start);
      const aEnd = parseTs(a.window_end || a.window_start);
      const matching = scopedW.filter((w) => {
        if (w.service !== a.service) return false;
        const ws = parseTs(w.window_start);
        const we = parseTs(w.window_end || w.window_start);
        return (!aStart || !we || we > aStart) && (!aEnd || !ws || ws < aEnd);
      });
      for (const w of matching) {
        const cIdx = colOf.get(String(w.window_start));
        if (cIdx === undefined) continue;
        const key = `${cIdx}:${rIdx}`;
        const score = Number(a.score || 0);
        const prev = cellMap.get(key);
        if (!prev || score > prev.value[2]) {
          if (score > maxScore) maxScore = score;
          cellMap.set(key, {
            value: [cIdx, rIdx, Number(score.toFixed(2))],
            anomalyId: a.anomaly_id,
            severity: (SEVERITY_MAP[a.severity || "low"] || SEVERITY_MAP.low).label,
            detectors: (a.detectors || []).map((d) => DETECTORS[d] || d).join(", "),
          });
        }
      }
    }
    swimCaption.textContent = `Services × time windows (${bucketSize > 1 ? `${bucketSize} windows merged per column` : "1 window per column"}) · click any cell for Evidence Drawer`;
    renderSwimLanes(swimChart, {
      labels,
      services: order,
      cells: Array.from(cellMap.values()),
      maxScore,
      onCellClick: (aid) => ctx.openEvidence("anomaly", aid),
    });
  }

  // ---------------- 2. Metric with Normal Band ----------------
  const availableMetrics = METRIC_OPTS.filter(([m]) =>
    scopedW.some((w) => w[m] !== null && w[m] !== undefined && Number(w[m]) !== 0)
  );
  const metricList = availableMetrics.length ? availableMetrics : [METRIC_OPTS[0]];

  // Default service = service with most anomalies
  const countsBySvc = new Map();
  for (const a of realAnoms) countsBySvc.set(a.service, (countsBySvc.get(a.service) || 0) + 1);
  let selectedSvc = [...countsBySvc.entries()].sort((a, b) => b[1] - a[1])[0]?.[0] || order[0] || "";
  let selectedMetric = metricList[0][0];

  const svcSelect = root.querySelector("#an-band-service");
  const metGroup = root.querySelector("#an-band-metric");
  const bandChart = root.querySelector("#an-band-chart");
  const bandTable = root.querySelector("#an-band-table");

  clear(svcSelect);
  for (const s of order) svcSelect.appendChild(el("option", { value: s, text: s }));
  svcSelect.value = selectedSvc;

  clear(metGroup);
  for (const [mKey, mLabel] of metricList) {
    metGroup.appendChild(el("button", {
      type: "button",
      dataset: { metric: mKey },
      class: mKey === selectedMetric ? "active" : "",
      text: mLabel,
    }));
  }

  const drawNormalBand = () => {
    clear(bandTable);
    if (!selectedSvc || !scopedW.length) {
      clear(bandChart);
      bandChart.appendChild(emptyState("No window metrics available for this selection.", "activity"));
      return;
    }
    const allW = state.windows || [];
    const baseVals = allW
      .filter((w) => w.service === selectedSvc && w.in_baseline && w[selectedMetric] !== null && w[selectedMetric] !== undefined)
      .map((w) => Number(w[selectedMetric]));
    const sw = scopedW
      .filter((w) => w.service === selectedSvc)
      .sort((a, b) => String(a.window_start).localeCompare(String(b.window_start)));

    const k = Number(state.meta?.z_threshold ?? 3.5);
    const madK = Number(state.meta?.mad_k ?? 1.4826);
    const floors = state.meta?.d1_floors || {};

    let band = null;
    if (baseVals.length >= 3) {
      const floorKey = selectedMetric === "n_logs" ? "log_volume" : selectedMetric;
      const floor = floors[floorKey];
      const vals = selectedMetric === "n_logs" ? baseVals.map((v) => Math.log1p(Math.max(0, v))) : baseVals;
      const med = median(vals);
      const mad = median(vals.map((v) => Math.abs(v - med)));
      const sc = Math.max(madK * mad, floor !== undefined && floor !== null ? Number(floor) : Math.max(1, 0.05 * Math.abs(med)));
      let lo = med - k * sc;
      let hi = med + k * sc;
      let medOut = med;
      if (selectedMetric === "n_logs") {
        lo = Math.max(0, Math.expm1(lo));
        hi = Math.expm1(hi);
        medOut = Math.expm1(med);
      }
      band = { lo: Math.max(0, lo), hi, med: medOut, k };
    }

    const points = sw.map((w) => [fmtTs(w.window_start), w[selectedMetric] !== null && w[selectedMetric] !== undefined ? Number(w[selectedMetric]) : null]);

    // Match anomalies relevant to this service & metric
    const markers = [];
    for (const a of realAnoms) {
      if (a.service !== selectedSvc) continue;
      const sigMetrics = new Set((a.signals || []).filter((s) => s && typeof s === "object").map((s) => s.metric));
      const relevant =
        sigMetrics.has(selectedMetric) ||
        (selectedMetric === "p95_latency_ms" && sigMetrics.has("max_latency_ms")) ||
        (selectedMetric === "n_logs" && sigMetrics.size === 0) ||
        (selectedMetric === "error_rate" && sigMetrics.has("n_error"));
      if (!relevant) continue;

      const aTs = fmtTs(a.window_start);
      let match = null;
      for (const w of sw) {
        if (fmtTs(w.window_start) <= aTs) match = w;
        else break;
      }
      if (match && match[selectedMetric] !== null && match[selectedMetric] !== undefined) {
        markers.push({
          x: fmtTs(match.window_start),
          y: Number(match[selectedMetric]),
          id: a.anomaly_id,
          severity: a.severity || "low",
        });
      }
    }

    const mLabel = METRIC_OPTS.find(([key]) => key === selectedMetric)?.[1] || selectedMetric;
    renderNormalBandChart(bandChart, {
      service: selectedSvc,
      metric: selectedMetric,
      metricLabel: mLabel,
      points,
      band,
      anomalies: markers,
      orderedServices: fullOrder,
      onAnomalyClick: (aid) => ctx.openEvidence("anomaly", aid),
    });

    bandTable.appendChild(disclosure(`Table view (${selectedSvc} · ${mLabel})`, dataTable({
      columns: [
        { key: "window_start", label: "Window Start", render: (r) => fmtTs(r.window_start) },
        { key: "window_end", label: "Window End", render: (r) => fmtTs(r.window_end) },
        { key: selectedMetric, label: mLabel, align: "right", render: (r) => fmtMetric(selectedMetric, r[selectedMetric]) },
        { key: "in_baseline", label: "Baseline", render: (r) => (r.in_baseline ? chip("baseline") : "–") },
      ],
      rows: sw,
    }), { secondary: true }));
    refreshIcons(bandTable);
  };

  const drawDetectorTimeline = () => {
    const detHost = root.querySelector("#an-detector-timeline-chart");
    const detNote = root.querySelector("#an-detector-timeline-note");
    const [r0, r1] = ctx.getRange();
    const ws = (state.windowScores || []).filter((r) => {
      if (selectedSvc && r.service !== selectedSvc) return false;
      if (r0 && r1) {
        const s = parseTs(r.window_start);
        const e = parseTs(r.window_end || r.window_start);
        if (e && e < r0) return false;
        if (s && s > r1) return false;
      }
      return true;
    }).sort((a, b) => String(a.window_start).localeCompare(String(b.window_start)));

    if (!ws.length) {
      clear(detHost);
      detHost.appendChild(emptyState("No per-window detector scores available for this run yet. Re-run the pipeline to populate D1–D4 scores.", "activity"));
      detNote.textContent = "";
      return;
    }
    renderDetectorTimelineChart(detHost, { rows: ws });
    const votesBy = {
      D1: ws.filter((r) => r.d1_fired).length,
      D2: ws.filter((r) => r.d2_fired).length,
      D3: ws.filter((r) => r.d3_fired).length,
      D4: ws.filter((r) => r.d4_fired).length,
    };
    const flaggedN = ws.filter((r) => r.is_anomaly).length;
    const busiest = Object.entries(votesBy).sort((a, b) => b[1] - a[1])[0];
    detNote.textContent = `Across ${ws.length} windows of ${selectedSvc}, ${busiest[0]} voted most often (${busiest[1]}×; D1:${votesBy.D1}, D2:${votesBy.D2}, D3:${votesBy.D3}, D4:${votesBy.D4}). ${flaggedN} window(s) crossed the ensemble threshold.`;
  };

  svcSelect.addEventListener("change", () => {
    selectedSvc = svcSelect.value;
    drawNormalBand();
    drawDetectorTimeline();
  });
  metGroup.addEventListener("click", (ev) => {
    const btn = ev.target.closest("button[data-metric]");
    if (!btn) return;
    selectedMetric = btn.dataset.metric;
    metGroup.querySelectorAll("button").forEach((b) => b.classList.toggle("active", b.dataset.metric === selectedMetric));
    drawNormalBand();
  });
  drawNormalBand();
  drawDetectorTimeline();

  // ---------------- 2b. Flagged Anomalies per Time Window ----------------
  const flagHost = root.querySelector("#an-flagged-bar-chart");
  const flagNote = root.querySelector("#an-flagged-bar-note");
  const bucketMap = new Map();
  for (const w of scopedW) {
    const k = fmtTs(w.window_start).slice(5, 16);
    if (!bucketMap.has(k)) bucketMap.set(k, { real: 0, spike: 0 });
  }
  for (const a of allScoped) {
    const k = fmtTs(a.window_start).slice(5, 16);
    const cur = bucketMap.get(k) || { real: 0, spike: 0 };
    if (a.is_normal_spike) cur.spike += 1;
    else cur.real += 1;
    bucketMap.set(k, cur);
  }
  const flagEntries = Array.from(bucketMap.entries()).sort((a, b) => a[0].localeCompare(b[0]));
  const activeFlagEntries = flagEntries.filter(([, v]) => v.real > 0 || v.spike > 0);
  if (!activeFlagEntries.length) {
    clear(flagHost);
    flagHost.appendChild(emptyState("No anomalies flagged in any window within this range.", "bar-chart-2"));
    flagNote.textContent = "";
  } else {
    renderFlaggedPerWindowChart(flagHost, {
      labels: flagEntries.map(([k]) => k),
      realCounts: flagEntries.map(([, v]) => v.real),
      spikeCounts: flagEntries.map(([, v]) => v.spike),
    });
    const peak = activeFlagEntries.reduce((b, x) => ((x[1].real + x[1].spike) > (b[1].real + b[1].spike) ? x : b), activeFlagEntries[0]);
    flagNote.textContent = `${realAnoms.length} flagged anomal${realAnoms.length === 1 ? "y" : "ies"} across ${activeFlagEntries.length} active time bucket(s); peak bucket ${peak[0]} (${peak[1].real} flagged).`;
  }

  // ---------------- 3. Anomaly Table ----------------
  let mode = "real";
  let page = 0;
  let sortState = { key: "score", dir: "desc" };
  const modeGroup = root.querySelector("#an-filter-mode");
  const searchIn = root.querySelector("#an-search");
  const tableHost = root.querySelector("#an-table-host");
  const tableCount = root.querySelector("#an-table-count");

  const sevRank = { high: 3, medium: 2, low: 1 };

  const renderTable = () => {
    const q = (searchIn.value || "").trim().toLowerCase();
    let list = allScoped.filter((a) => {
      if (mode === "real" && a.is_normal_spike) return false;
      if (mode === "normal" && !a.is_normal_spike) return false;
      if (q) {
        const hay = `${a.anomaly_id} ${a.service} ${(a.detectors || []).map((d) => DETECTORS[d] || d).join(" ")} ${typicalActual(a)}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });

    list = [...list].sort((a, b) => {
      const mul = sortState.dir === "asc" ? 1 : -1;
      if (sortState.key === "score") return mul * (Number(a.score || 0) - Number(b.score || 0));
      if (sortState.key === "severity") return mul * ((sevRank[a.severity] || 0) - (sevRank[b.severity] || 0));
      if (sortState.key === "window_start") return mul * String(a.window_start || "").localeCompare(String(b.window_start || ""));
      if (sortState.key === "service") return mul * String(a.service || "").localeCompare(String(b.service || ""));
      return mul * String(a[sortState.key] || "").localeCompare(String(b[sortState.key] || ""));
    });

    const totalPages = Math.max(1, Math.ceil(list.length / PAGE_SIZE));
    page = Math.max(0, Math.min(page, totalPages - 1));
    const slice = list.slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE);

    tableCount.textContent = `${list.length} matching records · click a row to open Evidence Drawer`;
    clear(tableHost);

    tableHost.appendChild(dataTable({
      columns: [
        { key: "anomaly_id", label: "ID", sortable: true, render: (a) => el("span", { class: "mono", style: { fontWeight: 600 }, text: a.anomaly_id }) },
        {
          key: "window_start",
          label: "Window",
          sortable: true,
          render: (a) => el("span", { class: "mono section-caption", text: `${fmtTs(a.window_start)} → ${fmtTimeOnly(a.window_end)}` }),
        },
        { key: "service", label: "Service", sortable: true },
        { key: "severity", label: "Severity", sortable: true, render: (a) => severityBadge(a.severity) },
        { key: "score", label: "Score", align: "right", sortable: true, render: (a) => Number(a.score || 0).toFixed(2) },
        {
          key: "detectors",
          label: "Detectors",
          render: (a) => el("div", { style: { display: "flex", gap: "4px", flexWrap: "wrap" } },
            (a.detectors || []).map((d) => chip(DETECTORS[d] || d))),
        },
        { key: "typical", label: "Typical → Actual", render: (a) => typicalActual(a) },
        { key: "verdict", label: "Verdict", render: (a) => chip(a.is_normal_spike ? "normal spike" : "real anomaly") },
        { key: "review", label: "Review", render: (a) => (a.needs_review ? statusBadge("warning", "review") : "–") },
        { key: "evidence", label: "Lines", align: "right", render: (a) => String((a.evidence_line_nos || []).length) },
      ],
      rows: slice,
      sortState,
      onSort: (key) => {
        if (sortState.key === key) sortState.dir = sortState.dir === "asc" ? "desc" : "asc";
        else sortState = { key, dir: "desc" };
        renderTable();
      },
      onRowClick: (a) => ctx.openEvidence("anomaly", a.anomaly_id),
      emptyText: mode === "normal"
        ? "No volume spikes were judged normal in this range."
        : "No anomalies in this range. The baseline looks normal.",
    }));

    if (list.length > PAGE_SIZE) {
      tableHost.appendChild(el("div", { class: "pagination-bar" }, [
        el("span", { text: `Showing ${page * PAGE_SIZE + 1}–${Math.min((page + 1) * PAGE_SIZE, list.length)} of ${list.length}` }),
        el("div", { style: { display: "flex", gap: "6px" } }, [
          el("button", { type: "button", class: "btn btn-sm", disabled: page === 0, text: "Previous", onClick: () => { page--; renderTable(); } }),
          el("button", { type: "button", class: "btn btn-sm", disabled: page >= totalPages - 1, text: "Next", onClick: () => { page++; renderTable(); } }),
        ]),
      ]));
    }
    refreshIcons(tableHost);
  };

  modeGroup.addEventListener("click", (ev) => {
    const btn = ev.target.closest("button[data-mode]");
    if (!btn) return;
    mode = btn.dataset.mode;
    modeGroup.querySelectorAll("button").forEach((b) => b.classList.toggle("active", b.dataset.mode === mode));
    page = 0;
    renderTable();
  });
  searchIn.addEventListener("input", () => { page = 0; renderTable(); });

  renderTable();
  refreshIcons(root);
}
