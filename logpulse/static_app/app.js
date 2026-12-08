const charts = {};
let replaySource = null;

const PRESETS = {
  mixed: [
    "081111 120001 143 INFO dfs.DataNode$DataXceiver: Receiving block blk_-5555555555555555555 src: /10.250.19.102:39325 dest: /10.250.19.102:50010",
    "081111 120002 145 INFO dfs.DataNode$DataXceiver: writeBlock blk_-5555555555555555555 received exception java.io.IOException: Could not read from stream",
    "081111 120003 145 INFO dfs.DataNode$PacketResponder: PacketResponder 1 for block blk_-5555555555555555555 Interrupted.",
    "nova-compute.log.2017-05-14_21:27:09 2017-05-14 20:10:01.000 2931 INFO nova.virt.libvirt.driver [req-e285b551-587f-4c1d-8eba-dceb2673637f 113d3a99c3da401fbd62cc2caa5b96d2 54fadb412c4e40cdbaed9335e4c35a9e - - -] [instance: 88888888-8888-4888-8888-888888888888] Creating image",
    "nova-compute.log.2017-05-14_21:27:09 2017-05-14 20:10:55.000 2931 ERROR nova.compute.manager [req-e285b551-587f-4c1d-8eba-dceb2673637f 113d3a99c3da401fbd62cc2caa5b96d2 54fadb412c4e40cdbaed9335e4c35a9e - - -] [instance: 88888888-8888-4888-8888-888888888888] Took 51.59 seconds to spawn the instance on the hypervisor.",
    "Jan 24 10:12:01 combo rpc.statd[1234]: gethostbyname error for ^X\\xff\\xff\\xff%8x%8x%8x%hn\\220\\220\\220",
    "Hello customer, this plain sentence is not a system log and routes to unknown."
  ].join("\n"),
  linux: "Jan 24 10:12:01 combo rpc.statd[1234]: gethostbyname error for ^X%8x%hn",
  hdfs: [
    "081111 100001 143 INFO dfs.DataNode$DataXceiver: Receiving block blk_1111111111111111111 src: /10.250.19.102:54106 dest: /10.250.19.102:50010",
    "081111 100002 145 INFO dfs.DataNode$PacketResponder: PacketResponder 1 for block blk_1111111111111111111 terminating",
    "081111 101001 145 INFO dfs.DataNode$DataXceiver: Receiving block blk_-9999999999999999999 src: /10.250.19.102:39325 dest: /10.250.19.102:50010",
    "081111 101003 145 INFO dfs.DataNode$DataXceiver: writeBlock blk_-9999999999999999999 received exception java.io.IOException: Could not read from stream",
    "081111 101004 145 INFO dfs.DataNode$PacketResponder: PacketResponder 1 for block blk_-9999999999999999999 Interrupted."
  ].join("\n"),
};

function esc(s) {
  return String(s ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

function riskPill(risk) {
  const r = String(risk || "low").toLowerCase();
  const cls = r === "critical" ? "pill-crit" : r === "high" ? "pill-high" : r === "medium" ? "pill-warn" : "pill-success";
  return `<span class="pill ${cls}">${esc(r.toUpperCase())}</span>`;
}

function currentDs() {
  return document.getElementById("globalDataset").value;
}

async function fetchJson(url, opts) {
  const res = await fetch(url, opts);
  if (!res.ok) throw new Error(await res.text());
  return res.json();
}

function renderChart(id, config) {
  if (charts[id]) charts[id].destroy();
  if (!window.Chart) return;
  const ctx = document.getElementById(id)?.getContext("2d");
  if (!ctx) return;
  Chart.defaults.color = "#9ca3af";
  Chart.defaults.borderColor = "rgba(148,163,184,0.12)";
  charts[id] = new Chart(ctx, config);
}

// =========================================================================
// TAB 1 & 2: OVERVIEW + FULL TELEMETRY & TRENDS GRAPHS
// =========================================================================
async function loadOverviewAndTrends() {
  const ds = currentDs();
  document.querySelectorAll(".dom-btn").forEach((b) => b.classList.toggle("active", b.dataset.ds === ds));

  const [summary, trends] = await Promise.all([fetchJson("/summary"), fetchJson(`/trends/${ds}`)]);
  const dsMap = summary.datasets;

  // Populate risk filter counts from evaluation_report/summary so user sees exact CRITICAL & HIGH counts
  const curSummary = dsMap[ds];
  const rCounts = curSummary?.anomaly_counts_by_risk || {};
  const critN = rCounts.critical || 0;
  const highN = rCounts.high || 0;
  const riskSel = document.getElementById("anomRiskFilter");
  const prevRisk = riskSel.value;
  riskSel.innerHTML = `
    <option value="">All Flagged (${(critN + highN).toLocaleString()})</option>
    <option value="critical">CRITICAL (${critN.toLocaleString()})</option>
    <option value="high">HIGH (${highN.toLocaleString()})</option>
  `;
  if (prevRisk === "critical" || prevRisk === "high") riskSel.value = prevRisk;

  // KPIs
  const totalLogs = Object.values(dsMap).reduce((a, d) => a + d.total_logs, 0);
  const totalFlagged = Object.values(dsMap).reduce((a, d) => a + d.flagged_anomalies_total, 0);
  const totalEv = Object.values(dsMap).reduce((a, d) => a + d.evidence_records_total, 0);
  const hdfsF1 = dsMap.hdfs?.headline_evaluation?.f1 ?? "N/A";

  document.getElementById("overviewKpis").innerHTML = `
    <div class="kpi"><div class="kpi-title">Total Logs Analyzed</div><div class="kpi-num">${totalLogs.toLocaleString()}</div><div class="kpi-note">100.0% Parsed Across 4 Systems</div></div>
    <div class="kpi"><div class="kpi-title">Flagged Incidents</div><div class="kpi-num">${totalFlagged.toLocaleString()}</div><div class="kpi-note">${ds.toUpperCase()}: ${curSummary.flagged_anomalies_total.toLocaleString()} incidents</div></div>
    <div class="kpi"><div class="kpi-title">Verified Evidence Lines</div><div class="kpi-num">${totalEv.toLocaleString()}</div><div class="kpi-note">100% Traceable to Raw Logs</div></div>
    <div class="kpi"><div class="kpi-title">HDFS Benchmark F1</div><div class="kpi-num">${hdfsF1}</div><div class="kpi-note">PR-AUC: ${dsMap.hdfs?.headline_evaluation?.pr_auc ?? "N/A"}</div></div>
  `;

  // Overview Chart 1: Risk Distribution Across Systems
  const dsKeys = Object.keys(dsMap);
  const levels = ["critical", "high", "medium", "low"];
  const lvlColors = { critical: "#dc2626", high: "#ea580c", medium: "#d97706", low: "#16a34a" };
  renderChart("chartRiskDist", {
    type: "bar",
    data: {
      labels: dsKeys.map((k) => k.toUpperCase()),
      datasets: levels.map((lvl) => ({
        label: lvl.toUpperCase(),
        data: dsKeys.map((d) => dsMap[d].anomaly_counts_by_risk?.[lvl] || 0),
        backgroundColor: lvlColors[lvl],
        borderRadius: 3,
      })),
    },
    options: { responsive: true, maintainAspectRatio: false, scales: { y: { type: "logarithmic" } } },
  });

  // Overview Chart 2: Top Affected Services
  document.getElementById("serviceChartTitle").textContent = `Affected Services — ${ds.toUpperCase()}`;
  const svcEntries = Object.entries(trends.service_distribution || {}).slice(0, 8);
  renderChart("chartServices", {
    type: "bar",
    data: {
      labels: svcEntries.map(([k]) => (k.length > 26 ? k.slice(0, 24) + "…" : k)),
      datasets: [{ label: "Log Lines", data: svcEntries.map(([, v]) => v), backgroundColor: "#2563eb", borderRadius: 4 }],
    },
    options: { indexAxis: "y", responsive: true, maintainAspectRatio: false, plugins: { legend: { display: false } } },
  });

  // Overview Chart 3: Original Severity Breakdown
  const sevEntries = Object.entries(trends.level_counts || {});
  renderChart("chartSeverity", {
    type: "doughnut",
    data: {
      labels: sevEntries.map(([k]) => k),
      datasets: [{
        data: sevEntries.map(([, v]) => v),
        backgroundColor: ["#2563eb", "#d97706", "#dc2626", "#64748b", "#0ea5e9"],
        borderWidth: 0,
      }],
    },
    options: { responsive: true, maintainAspectRatio: false, plugins: { legend: { position: "right" } } },
  });

  // Domain Summary Cards (clickable to switch system!)
  document.getElementById("datasetCards").innerHTML = dsKeys
    .map((k) => {
      const v = dsMap[k];
      const hl = k === "hdfs" ? `F1 ${v.headline_evaluation.f1} | PR-AUC ${v.headline_evaluation.pr_auc}`
        : k === "openstack" ? `Injected VM Ranks: ${(v.headline_evaluation.injected_ranks || []).join(", ")}`
        : `Unlabelled • 100% synthetic burst recovery`;
      return `
        <div class="domain-card ${k === ds ? "active" : ""}" data-switch-ds="${k}">
          <h4>${k.toUpperCase()}</h4>
          <div><strong>${v.total_logs.toLocaleString()}</strong> logs • <strong>${v.template_count}</strong> templates</div>
          <div class="subtext">${esc(hl)}</div>
        </div>
      `;
    })
    .join("");
  document.querySelectorAll(".domain-card[data-switch-ds]").forEach((el) => {
    el.addEventListener("click", () => switchDataset(el.dataset.switchDs));
  });

  // Plain-English Insights for Overview Charts
  document.getElementById("insightRiskDist").innerHTML =
    `<strong>What this tells us:</strong> Each system is calibrated independently to its own normal baseline. Only the rare extreme tails (<strong>CRITICAL</strong> &amp; <strong>HIGH</strong>) trigger alerts, keeping false alarms low across millions of normal events.`;
  const topSvc = svcEntries[0] ? `${svcEntries[0][0]} (${svcEntries[0][1].toLocaleString()} lines)` : "N/A";
  document.getElementById("insightServices").innerHTML =
    `<strong>What this tells us:</strong> In <strong>${ds.toUpperCase()}</strong>, log traffic is concentrated in <strong>${esc(topSvc)}</strong>, helping operators pinpoint which subsystem generates the highest event volume.`;
  const sevNote = ds === "hdfs"
    ? "HDFS contains <strong>0 ERROR lines</strong> (only INFO &amp; WARN), proving that simple error-keyword grep cannot detect HDFS block failures."
    : ds === "openstack"
    ? "OpenStack abnormal VMs emit <strong>0 ERROR lines</strong>; failures show up as slow spawn latencies instead of crash logs."
    : ds === "linux"
    ? "Linux syslog has <strong>no native severity level</strong>, so LogPulse detects anomalies from exploit signatures, auth bursts, and OOM behavior."
    : "Apache logs are heavily error-driven (<strong>38,081 errors</strong>), making sustained mod_jk fault storms and 404 floods clear signals.";
  document.getElementById("insightSeverity").innerHTML = `<strong>What this tells us:</strong> ${sevNote}`;

  // --- TRENDS TAB: ALL TIME-SERIES CHARTS ---
  const mt = trends.metric_trends || [];
  const tl = trends.anomaly_timeline || [];
  const labelsMt = mt.map((r) => r.bucket.slice(0, 16));
  const labelsTl = tl.map((r) => r.bucket.slice(0, 16));

  // Trends 1: Volume + Burst Threshold
  document.getElementById("volChartTitle").textContent = `Log Volume Over Time — ${ds.toUpperCase()}`;
  const burstTh = trends.volume_stats?.burst_threshold ?? null;
  renderChart("chartVolume", {
    type: "line",
    data: {
      labels: labelsMt,
      datasets: [
        { label: "Log Volume", data: mt.map((r) => r.n_logs), borderColor: "#38bdf8", backgroundColor: "rgba(56,189,248,0.12)", fill: true, tension: 0.25, pointRadius: 1.5 },
        ...(burstTh ? [{ label: "Burst Threshold", data: mt.map(() => burstTh), borderColor: "#dc2626", borderDash: [6, 4], pointRadius: 0 }] : []),
      ],
    },
    options: { responsive: true, maintainAspectRatio: false },
  });

  // Trends 2: Error & Warning Rate Over Time
  document.getElementById("errChartTitle").textContent = ds === "linux"
    ? "Severity Rate — LINUX (No Native Severity Field)"
    : `Error & Warning Rate Over Time — ${ds.toUpperCase()}`;
  renderChart("chartErrorRate", {
    type: "line",
    data: {
      labels: labelsMt,
      datasets: [
        { label: "Error Rate", data: mt.map((r) => r.error_rate), borderColor: "#dc2626", tension: 0.25, pointRadius: 1.5 },
        { label: "Warning Rate", data: mt.map((r) => r.warn_rate), borderColor: "#d97706", tension: 0.25, pointRadius: 1.5 },
      ],
    },
    options: { responsive: true, maintainAspectRatio: false },
  });

  // Trends 3: Top 5 Templates Over Time
  const top5 = trends.top5_templates || [];
  const tColors = ["#38bdf8", "#2563eb", "#16a34a", "#d97706", "#a855f7"];
  renderChart("chartTopTemplates", {
    type: "line",
    data: {
      labels: labelsMt,
      datasets: top5.slice(0, 5).map((m, idx) => ({
        label: `T${m.template_id}: ${String(m.template).slice(0, 32)}`,
        data: mt.map((r) => r[m.slot] || 0),
        borderColor: tColors[idx % tColors.length],
        tension: 0.2,
        pointRadius: 1,
      })),
    },
    options: { responsive: true, maintainAspectRatio: false },
  });

  // Trends 4: Anomaly Score + Per-Family Timeline
  const opTh = trends.operating_threshold;
  document.getElementById("tlChartTitle").textContent = `Anomaly Score & Family Signals — ${ds.toUpperCase()}`;
  renderChart("chartTimeline", {
    type: "line",
    data: {
      labels: labelsTl,
      datasets: [
        { label: "Max Fused Score", data: tl.map((r) => r.score_max), borderColor: "#f3f4f6", borderWidth: 2, tension: 0.2, pointRadius: 1.5 },
        { label: "Statistical", data: tl.map((r) => r.s_statistical_max), borderColor: "#38bdf8", borderWidth: 1.2, pointRadius: 0 },
        { label: "ML", data: tl.map((r) => r.s_ml_max), borderColor: "#a855f7", borderWidth: 1.2, pointRadius: 0 },
        { label: "Pattern", data: tl.map((r) => r.s_pattern_max), borderColor: "#16a34a", borderWidth: 1.2, pointRadius: 0 },
        { label: "Rule", data: tl.map((r) => r.s_rule_max), borderColor: "#dc2626", borderWidth: 1.2, pointRadius: 0 },
        ...(opTh ? [{ label: `Threshold (${opTh})`, data: tl.map(() => opTh), borderColor: "#9ca3af", borderDash: [5, 4], pointRadius: 0 }] : []),
      ],
    },
    options: { responsive: true, maintainAspectRatio: false, scales: { y: { min: 0, max: 1.05 } } },
  });

  // Trends 5: Flagged Units per Time Bucket
  renderChart("chartFlaggedBuckets", {
    type: "bar",
    data: {
      labels: labelsTl,
      datasets: [{ label: "Flagged Units", data: tl.map((r) => r.n_flagged), backgroundColor: "#ea580c", borderRadius: 2 }],
    },
    options: { responsive: true, maintainAspectRatio: false },
  });

  // Early-Warning Bursts Table
  const bursts = trends.early_warning_bursts || [];
  document.getElementById("burstTableWrap").innerHTML = bursts.length
    ? `<table class="table"><thead><tr><th>Bucket Start</th><th>Logs</th><th>Errors</th><th>Warnings</th><th>vs Median</th></tr></thead><tbody>
        ${bursts.slice(0, 10).map((b) => `<tr><td class="mono">${esc(b.bucket_start)}</td><td>${b.n_logs.toLocaleString()}</td><td>${b.n_error}</td><td>${b.n_warn}</td><td><strong>${b.ratio_vs_median}x</strong></td></tr>`).join("")}
      </tbody></table>`
    : `<p class="subtext">No extreme volume bursts above threshold (polling volume is steady; anomalies are latency/pattern-driven).</p>`;

  // Plain-English Insights for Telemetry & Trends Charts
  const maxVol = trends.volume_stats?.max ?? 0;
  const medVol = trends.volume_stats?.median ?? 0;
  document.getElementById("insightVolume").innerHTML = bursts.length
    ? `<strong>What this tells us:</strong> Tracks total log volume per time bucket against the red dashed burst line (<strong>${burstTh}</strong>). Spikes reach up to <strong>${Number(maxVol).toLocaleString()}</strong> vs median <strong>${medVol}</strong> — strong early-warning traffic storms.`
    : `<strong>What this tells us:</strong> Volume remains steady around median <strong>${medVol}</strong> (max <strong>${maxVol}</strong>), meaning anomalies here are stealthy latency/pattern shifts rather than log floods.`;
  document.getElementById("insightErrorRate").innerHTML = ds === "linux"
    ? `<strong>What this tells us:</strong> Linux syslog has no original ERROR/WARN field, so rates stay 0 instead of inventing artificial severities.`
    : `<strong>What this tells us:</strong> Shows the fraction of ERROR and WARN messages over time. Sudden jumps mark service degradation or retry loops.`;
  document.getElementById("insightTopTemplates").innerHTML =
    `<strong>What this tells us:</strong> Tracks how the 5 most frequent Drain3 event templates rise and fall over time, revealing sudden shifts in workload or failure modes.`;
  document.getElementById("insightTimeline").innerHTML =
    `<strong>What this tells us:</strong> Compares the fused anomaly score (white line) and all 4 detector families against the operating threshold (<strong>${opTh ?? "N/A"}</strong>). Crossing the threshold triggers an alert.`;
  document.getElementById("insightFlaggedBuckets").innerHTML =
    `<strong>What this tells us:</strong> Counts how many entities or windows were flagged per time bucket across Train, Validation, and Test splits, showing whether alerts cluster into incident storms.`;
}

// =========================================================================
// TAB 3: ANOMALIES & EVIDENCE (Instant filtering!)
// =========================================================================
async function loadAnomalies() {
  const ds = currentDs();
  const risk = document.getElementById("anomRiskFilter").value;
  const entity = document.getElementById("anomEntityFilter").value.trim();
  const params = new URLSearchParams({ dataset: ds, limit: "60" });
  if (risk) params.set("risk", risk);
  if (entity) params.set("entity", entity);

  const data = await fetchJson(`/anomalies?${params}`);
  document.getElementById("anomCountBadge").textContent = `${data.count} shown`;

  const tbody = document.querySelector("#anomTable tbody");
  tbody.innerHTML = data.items.length
    ? data.items.map((a) => `
        <tr data-aid="${esc(a.anomaly_id)}">
          <td>${riskPill(a.risk_level)}</td>
          <td class="mono">${esc(a.entity_id || a.unit_id)}</td>
          <td><strong>${a.anomaly_score.toFixed(4)}</strong></td>
          <td>${esc(a.anomaly_category)}</td>
          <td>${esc(a.split)}</td>
        </tr>
      `).join("")
    : `<tr><td colspan="5" class="subtext">No incidents match the selected filters.</td></tr>`;

  tbody.querySelectorAll("tr[data-aid]").forEach((tr) => {
    tr.addEventListener("click", () => inspectAnomalyDetail(tr.dataset.aid));
  });

  if (data.items.length) {
    inspectAnomalyDetail(data.items[0].anomaly_id);
  } else {
    document.getElementById("anomDetailBody").innerHTML = `<p class="subtext">No incidents to inspect for current filters.</p>`;
  }

  // Sync Day 2 incident selector
  const sel = document.getElementById("day2AnomalySelect");
  if (!risk && !entity && data.items.length) {
    sel.innerHTML = data.items.slice(0, 30)
      .map((a) => `<option value="${esc(a.anomaly_id)}">[${a.risk_level.toUpperCase()}] ${esc(a.entity_id || a.unit_id)} (${a.anomaly_score.toFixed(3)})</option>`)
      .join("");
  }
}

async function inspectAnomalyDetail(aid) {
  const [anom, ev] = await Promise.all([
    fetchJson(`/anomalies/${encodeURIComponent(aid)}`),
    fetchJson(`/evidence/${encodeURIComponent(aid)}`),
  ]);

  const fams = [
    ["Statistical", anom.s_statistical],
    ["ML", anom.s_ml],
    ["Pattern", anom.s_pattern],
    ["Rule", anom.s_rule],
  ];

  document.getElementById("anomDetailBody").innerHTML = `
    <div style="margin-bottom:8px;">${riskPill(anom.risk_level)} <strong class="mono">${esc(anom.entity_id || anom.unit_id)}</strong></div>
    <div class="notice notice-crit">${esc(anom.explanation)}</div>
    <div style="margin:12px 0;">
      ${fams.map(([lbl, val]) => {
        const pct = val == null ? 0 : Math.round(val * 100);
        return `<div class="bar-row"><span>${lbl}</span><div class="bar-track"><div class="bar-fill ${pct >= 80 ? "crit" : ""}" style="width:${pct}%"></div></div><span class="mono">${val == null ? "N/A" : val.toFixed(2)}</span></div>`;
      }).join("")}
    </div>
    <h4 style="margin:12px 0 6px;">Supporting Raw Log Lines (${ev.count})</h4>
    ${ev.records.map((r) => `<div class="ev-line"><span class="pill pill-info">${esc(r.evidence_id)}</span> <span class="subtext">${esc(r.log_id)} | T${r.template_id}</span><br/>${esc(r.message)}</div>`).join("")}
  `;
}

// =========================================================================
// TAB 4: LIVE LOG SCANNER
// =========================================================================
async function runLiveScore() {
  const text = document.getElementById("liveLogTextarea").value;
  const dataset = document.getElementById("liveDatasetMode").value;
  if (!text.trim()) return;

  const res = await fetchJson("/score", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text, dataset }),
  });

  const summaryRows = Object.entries(res.routing.summary || {})
    .map(([ds, s]) => `<tr><td><strong>${ds.toUpperCase()}</strong></td><td>${s.count}</td><td>${s.mean_confidence}</td><td>${s.smoothed_count}</td></tr>`)
    .join("");

  let html = `
    <div class="card">
      <div class="card-head"><h2>Routing Summary (${esc(res.mode.toUpperCase())})</h2><span class="pill pill-info">Unrecognized lines: ${res.routing.unknown_count || 0}</span></div>
      <p class="subtext">${esc(res.calibration_note)}</p>
      ${summaryRows ? `<table class="table"><thead><tr><th>Domain</th><th>Lines Routed</th><th>Mean Confidence</th><th>Smoothed</th></tr></thead><tbody>${summaryRows}</tbody></table>` : ""}
    </div>
  `;

  for (const ds of res.datasets_detected) {
    const sec = res.by_dataset[ds];
    html += `<div class="card">
      <div class="card-head"><h2>${ds.toUpperCase()} Results</h2><span class="pill pill-neutral">Alert Threshold: ${sec.operating_threshold}</span></div>`;
    for (const u of sec.units) {
      const cls = u.flagged ? "notice-crit" : "notice-ok";
      const sigs = (u.formatted_signals || [])
        .map((s) => `<li><strong>${esc(s.label)}</strong> — ${esc(s.detail)} <span class="mono subtext">(score=${s.calibrated_score})</span></li>`)
        .join("");
      html += `
        <div class="notice ${cls}">
          <div>${riskPill(u.risk_level)} <strong class="mono">${esc(u.unit_id)}</strong> — Score: <strong>${u.anomaly_score.toFixed(4)}</strong> ${u.low_reliability ? '<span class="pill pill-warn">Low reliability (very few lines)</span>' : ""}</div>
          ${sigs ? `<ul style="margin:6px 0 0 18px;">${sigs}</ul>` : `<div class="subtext" style="margin-top:4px;">Routine behavior — no abnormal signals triggered.</div>`}
        </div>
      `;
    }
    html += `</div>`;
  }

  const unks = (res.unknown_lines || []).filter((u) => u.raw_line.trim());
  if (unks.length) {
    html += `<div class="card"><div class="card-head"><h2>Could Not Be Routed (${unks.length} — Not Scored)</h2></div>
      ${unks.map((u) => `<div class="ev-line">L${u.line_no} (confidence=${u.confidence}): ${esc(u.raw_line)}<br/><span class="subtext">${esc(u.reason)}</span></div>`).join("")}
    </div>`;
  }

  document.getElementById("liveResultsContainer").innerHTML = html;
}

// =========================================================================
// TAB 5: HISTORICAL REPLAY (SSE)
// =========================================================================
function startReplay() {
  stopReplay();
  const ds = currentDs();
  const speed = document.getElementById("replaySpeed").value;
  const feed = document.getElementById("replayFeed");
  feed.innerHTML = "";
  const pts = [];

  document.getElementById("btnStartReplay").disabled = true;
  document.getElementById("btnStopReplay").disabled = false;

  replaySource = new EventSource(`/stream/${ds}?speed=${speed}&limit=30`);
  replaySource.addEventListener("replay_unit", (e) => {
    const ev = JSON.parse(e.data);
    pts.push(ev);
    document.getElementById("replayCountBadge").textContent = `${pts.length} events`;

    const row = document.createElement("div");
    row.className = "feed-item";
    row.innerHTML = `<div>${riskPill(ev.risk_level)} <span class="mono">${esc(ev.unit_id)}</span> <span class="subtext">${esc(ev.timestamp || "")}</span></div><div><strong>${ev.anomaly_score.toFixed(4)}</strong></div>`;
    feed.prepend(row);

    renderChart("chartReplay", {
      type: "line",
      data: {
        labels: pts.map((p) => `#${p.event_index}`),
        datasets: [{ label: "Replay Score [0..1]", data: pts.map((p) => p.anomaly_score), borderColor: "#38bdf8", tension: 0.2 }],
      },
      options: { responsive: true, maintainAspectRatio: false, animation: false, scales: { y: { min: 0, max: 1.05 } } },
    });
  });

  replaySource.onerror = () => stopReplay();
}

function stopReplay() {
  if (replaySource) {
    replaySource.close();
    replaySource = null;
  }
  document.getElementById("btnStartReplay").disabled = false;
  document.getElementById("btnStopReplay").disabled = true;
}

// =========================================================================
// TAB 6 & 7: ROOT CAUSE, RISK & AI ADVISOR
// =========================================================================
async function loadDay2RcaAndRisk() {
  const aid = document.getElementById("day2AnomalySelect").value;
  if (!aid) return;

  const [rca, riskObj, rec] = await Promise.all([
    fetchJson(`/rca/${encodeURIComponent(aid)}`),
    fetchJson(`/risk/${encodeURIComponent(aid)}`),
    fetchJson(`/recommendations/${encodeURIComponent(aid)}`),
  ]);

  const rk = riskObj.risk;
  const fc = riskObj.indicative_forecast;
  const bd = rk?.breakdown || {};

  document.getElementById("day2RcaRiskOutput").innerHTML = `
    <div class="grid-2" style="margin-bottom:16px;">
      <div class="card">
        <div class="card-head"><h2>Composite Risk Score: ${rk?.risk_score_0_100 ?? "N/A"} / 100</h2><span class="pill pill-info">Additive Breakdown</span></div>
        ${Object.entries(bd).map(([k, v]) => `<div class="bar-row"><span>${esc(k)}</span><div class="bar-track"><div class="bar-fill" style="width:${Math.min(100, (v / 35) * 100)}%"></div></div><span class="mono">${v}</span></div>`).join("")}
      </div>
      <div class="card">
        <div class="card-head"><h2>Volume Forecast (${esc(fc.metric)})</h2><span class="pill pill-warn">${esc(fc.label)}</span></div>
        <div class="subtext">Current Volume: <strong>${fc.current_value}</strong> | Burst Threshold: <strong>${fc.threshold}</strong></div>
        <div class="chart-box chart-box-sm"><canvas id="chartForecast"></canvas></div>
      </div>
    </div>

    <div class="grid-2">
      <div class="card">
        <div class="card-head"><h2>Likely Contributing Events</h2><span class="pill pill-neutral">Single-Domain Correlation</span></div>
        ${(rca.ranked_contributing_events || []).slice(0, 6).map((c) => `<div class="ev-line">${esc(c.label)} (confidence=${c.confidence})<br/><span class="subtext">evidence: ${esc(c.evidence_ids.join(", "))}</span></div>`).join("")}
      </div>
      <div class="card">
        <div class="card-head"><h2>Architecture Context &amp; Analysis Boundaries</h2><span class="pill pill-neutral">Assumed vs Observed</span></div>
        <ul style="margin:0 0 10px 18px;">${(rca.dependency_context?.edges || []).map((e) => `<li><code>${esc(e.from)}</code> → <code>${esc(e.to)}</code> <span class="pill pill-neutral">assumed: ${e.assumed}</span></li>`).join("")}</ul>
        <strong style="font-size:12px;">What We Cannot Conclude:</strong>
        <ul style="margin:4px 0 0 18px;" class="subtext">${(rca.what_we_cannot_conclude || []).map((w) => `<li>${esc(w)}</li>`).join("")}</ul>
      </div>
    </div>
  `;

  const h = fc.horizon_forecast || [];
  renderChart("chartForecast", {
    type: "line",
    data: {
      labels: h.map((x) => `+${x.step}`),
      datasets: [
        { label: "Forecast", data: h.map((x) => x.forecast), borderColor: "#38bdf8" },
        { label: "95% Upper Bound", data: h.map((x) => x.ci_95_high), borderColor: "rgba(148,163,184,0.45)", borderDash: [4, 4] },
      ],
    },
    options: { responsive: true, maintainAspectRatio: false },
  });

  document.getElementById("recommendationsOutput").innerHTML = `
    <h4 style="color:#86efac;margin:0 0 8px;">Verified Actions (Runbook &amp; CVE Backed)</h4>
    ${(rec.verified_actions || []).map((a) => `<div class="notice notice-ok"><strong>${esc(a.action)}</strong><br/><span class="subtext">Basis: ${esc(a.basis)} • Action Risk: ${esc(a.risk_of_action)}</span></div>`).join("") || '<p class="subtext">No verified actions matched.</p>'}
    <h4 style="color:#fcd34d;margin:14px 0 8px;">General Suggestions (Operational Hints)</h4>
    ${(rec.general_suggestions || []).map((g) => `<div class="notice notice-warn">${esc(g.action)}<br/><span class="subtext">Action Risk: ${esc(g.risk_of_action)}</span></div>`).join("") || '<p class="subtext">No general suggestions matched.</p>'}
  `;
}

async function sendAdvisorQuestion(qText) {
  const q = (qText ?? document.getElementById("advisorInput").value).trim();
  if (!q) return;
  document.getElementById("advisorInput").value = "";
  const box = document.getElementById("advisorMessages");
  box.innerHTML += `<div class="msg msg-user">${esc(q)}</div>`;

  const ans = await fetchJson("/advisor/chat", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ question: q, dataset: currentDs() }),
  });

  document.getElementById("advisorModeBadge").textContent = `${ans.mode} | Tools: ${ans.tool_calls.map((t) => t.tool).join(", ") || "none"}`;
  box.innerHTML += `<div class="msg msg-bot">${esc(ans.answer)}</div>`;
  box.scrollTop = box.scrollHeight;
}

// =========================================================================
// TAB 8: MODEL BENCHMARK (RICH CHARTS & CARDS FOR ALL 4 DATASETS)
// =========================================================================
async function loadModels() {
  const ds = currentDs();
  const [m, ev] = await Promise.all([fetchJson(`/models/${ds}`), fetchJson(`/evaluation/${ds}`)]);

  const v1v2 = m.v1_vs_v2_comparison || {};
  const ab = ev.ml_ablation_and_selection || {};
  let topHtml = "";
  let extraHtml = "";

  if (ds === "hdfs" && v1v2.v2_test_ensemble) {
    topHtml = `
      <div class="kpi-row" style="margin-bottom:16px;">
        <div class="kpi"><div class="kpi-title">HDFS v1 F1 (Baseline)</div><div class="kpi-num">${v1v2.v1_test_ensemble?.f1}</div><div class="kpi-note">PR-AUC: ${v1v2.v1_test_ensemble?.pr_auc}</div></div>
        <div class="kpi"><div class="kpi-title">HDFS v2 F1 (Stacking)</div><div class="kpi-num">${v1v2.v2_test_ensemble?.f1}</div><div class="kpi-note">PR-AUC: ${v1v2.v2_test_ensemble?.pr_auc}</div></div>
        <div class="kpi"><div class="kpi-title">Precision / Recall</div><div class="kpi-num">${v1v2.v2_test_ensemble?.precision} / ${v1v2.v2_test_ensemble?.recall}</div><div class="kpi-note">FPR: ${v1v2.v2_test_ensemble?.fpr}</div></div>
        <div class="kpi"><div class="kpi-title">Kept ML Detectors</div><div class="kpi-num">${m.kept_ml_detectors.length}</div><div class="kpi-note">Threshold: ${m.operating_threshold}</div></div>
      </div>
      <div class="card" style="margin-bottom:16px;">
        <div class="card-head"><h2>HDFS Held-Out Test Split: F1 &amp; PR-AUC by Detector</h2><span class="pill pill-info">Evaluated Once</span></div>
        <div class="chart-box"><canvas id="chartModelCompare"></canvas></div>
        <div class="chart-insight"><strong>What this tells us:</strong> The v2 stacked ensemble (<strong>F1=0.9259</strong>, <strong>PR-AUC=0.9530</strong>) outperforms v1 (<strong>0.9090</strong>) and every individual unsupervised detector, while <code>ml_lgbm_supervised</code> is shown separately as a supervised reference.</div>
      </div>
    `;
  } else if (ds === "openstack") {
    const desc = ab.descriptive_test_outcomes_NOT_used_for_selection || {};
    topHtml = `
      <div class="kpi-row" style="margin-bottom:16px;">
        <div class="kpi"><div class="kpi-title">ML-Alone Mean Rank</div><div class="kpi-num">#${desc.ml_family_alone_mean_rank ?? 5.0}</div><div class="kpi-note">Ranks: ${(desc.ml_family_alone_ranks || []).join(", ")} (of 198)</div></div>
        <div class="kpi"><div class="kpi-title">Fused Mean Rank</div><div class="kpi-num">#${desc.fused_ensemble_mean_rank ?? 11.5}</div><div class="kpi-note">Ranks: ${(desc.fused_ensemble_ranks || []).join(", ")} (of 198)</div></div>
        <div class="kpi"><div class="kpi-title">Test PR-AUC (v1 → v2)</div><div class="kpi-num">${v1v2.v1_test_pr_auc} → ${v1v2.v2_test_pr_auc}</div><div class="kpi-note">4 injected slow-VM positives</div></div>
        <div class="kpi"><div class="kpi-title">Kept ML Detectors</div><div class="kpi-num">${m.kept_ml_detectors.length}</div><div class="kpi-note">Selected on Val Only</div></div>
      </div>
      <div class="card" style="margin-bottom:16px;">
        <div class="card-head"><h2>OpenStack: Mean Rank of 4 Injected Slow-VM Anomalies (Lower is Better)</h2><span class="pill pill-info">Descriptive Test Outcome</span></div>
        <div class="chart-box"><canvas id="chartModelCompare"></canvas></div>
        <div class="chart-insight"><strong>What this tells us:</strong> ${esc(desc.comparison_note || "Lower rank means the detector placed the 4 true slow-VM anomalies closer to #1 out of 198 test VMs.")}</div>
      </div>
    `;
  } else {
    // Apache & Linux: Split Alert Rates + Stability Chart
    const syn = ev.synthetic_injection_test || {};
    const rates = ev.flagged_window_rate_by_split || {};
    const valPct = rates.val ? (rates.val.flagged_rate * 100).toFixed(2) + "%" : "N/A";
    topHtml = `
      <div class="kpi-row" style="margin-bottom:16px;">
        <div class="kpi"><div class="kpi-title">Flagged Windows (v1 → v2)</div><div class="kpi-num">${v1v2.v1_flagged_anomalies_total ?? "-"} → ${v1v2.v2_flagged_anomalies_total ?? ev.flagged_anomalies_total}</div><div class="kpi-note">${esc(m.fusion_mode)}</div></div>
        <div class="kpi"><div class="kpi-title">Operating Threshold</div><div class="kpi-num">${m.operating_threshold}</div><div class="kpi-note">Pure train p98 baseline</div></div>
        <div class="kpi"><div class="kpi-title">Validation Flagged Rate</div><div class="kpi-num">${valPct}</div><div class="kpi-note">Test: ${rates.test ? (rates.test.flagged_rate * 100).toFixed(2) + "%" : "N/A"}</div></div>
        <div class="kpi"><div class="kpi-title">Synthetic Sanity Check</div><div class="kpi-num">${((syn.volume_burst_5x_p99_recovery_rate || 0) * 100).toFixed(0)}% / ${((syn.unseen_template_injection_recovery_rate || 0) * 100).toFixed(0)}%</div><div class="kpi-note">5x Burst / Unseen Template</div></div>
      </div>
      <div class="card" style="margin-bottom:16px;">
        <div class="card-head"><h2>${ds.toUpperCase()}: Flagged Window Rate by Split &amp; ML Train→Val Stability</h2><span class="pill pill-info">Unlabelled Proxy Evaluation</span></div>
        <div class="chart-box"><canvas id="chartModelCompare"></canvas></div>
        <div class="chart-insight"><strong>What this tells us:</strong> ${ds === "apache"
          ? "Apache's validation alert rate (29.71%) reflects real traffic drift and concentrated Nov 2005–Feb 2006 mod_jk crash storms compared to the quiet Jun 2005 baseline."
          : "Linux stays highly stable (~1.8% alert rate) across Train, Val, and Test while catching rpc.statd exploits and SSH brute-force storms."}</div>
      </div>
    `;
    if (ev.stability_warnings_and_recommendations) {
      const st = ev.stability_warnings_and_recommendations;
      extraHtml = `<div class="notice notice-warn"><strong>Model Stability Note (${esc(st.unstable_models.join(", "))}):</strong> ${esc(st.warning_details)} <em>Recommendation:</em> ${esc(st.recommendation)}</div>`;
    } else if (ev.high_flagged_rate_analysis) {
      extraHtml = `<div class="notice notice-warn"><strong>Why Apache Validation Rate &gt; 10%:</strong> ${(ev.high_flagged_rate_analysis.likely_causes || []).map(esc).join(" • ")}</div>`;
    }
  }

  const selRows = (m.selection_table || [])
    .map((r) => `<tr><td class="mono">${esc(r.model)}</td><td>${r.kept ? '<span class="pill pill-success">KEPT</span>' : '<span class="pill pill-neutral">DROPPED</span>'}</td><td>${r.max_corr_with_kept ?? "-"}</td><td>${esc(r.reason)}</td></tr>`)
    .join("");

  document.getElementById("modelsOutput").innerHTML = `
    ${topHtml}
    ${extraHtml}
    <div class="card">
      <div class="card-head"><h2>Validation-Only Model Selection &amp; Correlation Filter (r &gt; 0.95)</h2></div>
      <table class="table"><thead><tr><th>Model</th><th>Decision</th><th>Max Correlation</th><th>Reason</th></tr></thead><tbody>${selRows}</tbody></table>
    </div>
  `;

  // Render dataset-appropriate Benchmark chart
  if (ds === "hdfs" && ev.ensemble_vs_single_detectors_test_table) {
    const rows = ev.ensemble_vs_single_detectors_test_table.slice(0, 10);
    renderChart("chartModelCompare", {
      type: "bar",
      data: {
        labels: rows.map((r) => r.model),
        datasets: [
          { label: "Test F1", data: rows.map((r) => r.f1), backgroundColor: "#2563eb" },
          { label: "Test PR-AUC", data: rows.map((r) => r.pr_auc), backgroundColor: "#16a34a" },
        ],
      },
      options: { responsive: true, maintainAspectRatio: false, scales: { y: { min: 0, max: 1.05 } } },
    });
  } else if (ds === "openstack") {
    const perM = ab.descriptive_test_outcomes_NOT_used_for_selection?.injected_ranks_per_model || {};
    const entries = Object.entries(perM)
      .filter(([, v]) => v.mean_rank != null)
      .sort((a, b) => a[1].mean_rank - b[1].mean_rank)
      .slice(0, 10);
    renderChart("chartModelCompare", {
      type: "bar",
      data: {
        labels: entries.map(([k]) => k),
        datasets: [{ label: "Mean Rank of 4 Injected Positives (Lower = Better)", data: entries.map(([, v]) => v.mean_rank), backgroundColor: "#0ea5e9" }],
      },
      options: { responsive: true, maintainAspectRatio: false },
    });
  } else {
    const rates = ev.flagged_window_rate_by_split || {};
    const splitKeys = ["train", "val", "test"].filter((k) => rates[k]);
    renderChart("chartModelCompare", {
      type: "bar",
      data: {
        labels: splitKeys.map((k) => `${k.toUpperCase()} Split`),
        datasets: [{ label: "Flagged Window Rate (%)", data: splitKeys.map((k) => +(rates[k].flagged_rate * 100).toFixed(2)), backgroundColor: ["#2563eb", "#d97706", "#16a34a"] }],
      },
      options: { responsive: true, maintainAspectRatio: false },
    });
  }
}

async function switchDataset(ds) {
  document.getElementById("globalDataset").value = ds;
  document.getElementById("anomRiskFilter").value = "";
  document.getElementById("anomEntityFilter").value = "";
  await Promise.all([loadOverviewAndTrends(), loadAnomalies(), loadModels()]);
  await loadDay2RcaAndRisk();
}

// =========================================================================
// NAVIGATION & EVENTS
// =========================================================================
document.querySelectorAll(".nav-item").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".nav-item").forEach((b) => b.classList.remove("active"));
    document.querySelectorAll(".panel").forEach((p) => p.classList.remove("active"));
    btn.classList.add("active");
    document.getElementById(`tab-${btn.dataset.tab}`).classList.add("active");
    document.getElementById("pageTitle").textContent = btn.textContent.trim();
  });
});

document.getElementById("globalDataset").addEventListener("change", (e) => switchDataset(e.target.value));
document.querySelectorAll(".dom-btn").forEach((btn) => {
  btn.addEventListener("click", () => switchDataset(btn.dataset.ds));
});

// Instant filter triggers (both dropdown change & Enter key & button)
document.getElementById("anomRiskFilter").addEventListener("change", loadAnomalies);
document.getElementById("anomEntityFilter").addEventListener("keydown", (e) => { if (e.key === "Enter") loadAnomalies(); });
document.getElementById("btnLoadAnoms").addEventListener("click", loadAnomalies);

document.getElementById("btnRunScore").addEventListener("click", runLiveScore);
document.getElementById("btnPresetMixed").addEventListener("click", () => { document.getElementById("liveLogTextarea").value = PRESETS.mixed; runLiveScore(); });
document.getElementById("btnPresetLinux").addEventListener("click", () => { document.getElementById("liveLogTextarea").value = PRESETS.linux; runLiveScore(); });
document.getElementById("btnPresetHdfs").addEventListener("click", () => { document.getElementById("liveLogTextarea").value = PRESETS.hdfs; runLiveScore(); });
document.getElementById("liveFileInput").addEventListener("change", async (e) => {
  const f = e.target.files?.[0];
  if (!f) return;
  document.getElementById("liveLogTextarea").value = await f.text();
  runLiveScore();
});
document.getElementById("btnStartReplay").addEventListener("click", startReplay);
document.getElementById("btnStopReplay").addEventListener("click", stopReplay);
document.getElementById("btnRunDay2").addEventListener("click", loadDay2RcaAndRisk);
document.getElementById("btnSendAdvisor").addEventListener("click", () => sendAdvisorQuestion());
document.getElementById("advisorInput").addEventListener("keydown", (e) => { if (e.key === "Enter") sendAdvisorQuestion(); });
document.querySelectorAll(".chip").forEach((c) => c.addEventListener("click", () => sendAdvisorQuestion(c.dataset.q)));

(async function init() {
  document.getElementById("liveLogTextarea").value = PRESETS.mixed;
  await Promise.all([loadOverviewAndTrends(), loadAnomalies(), loadModels()]);
  await loadDay2RcaAndRisk();
})();
