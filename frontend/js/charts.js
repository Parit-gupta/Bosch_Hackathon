/**
 * Apache ECharts wrappers for LogPulse.
 * Responsive via ResizeObserver, theme-aware, clean disposal on route switch.
 */
import { colorOf, fmtMetric, fmtTs, isLightTheme, METRIC_LABEL, seriesPalette } from "./components.js";

const _instances = new Set();

export function disposeChart(chart) {
  if (!chart) return;
  if (chart.__lpRo) {
    chart.__lpRo.disconnect();
    delete chart.__lpRo;
  }
  _instances.delete(chart);
  if (!chart.isDisposed()) chart.dispose();
}

export function disposeAllCharts() {
  for (const c of Array.from(_instances)) disposeChart(c);
}

function getColors() {
  const light = isLightTheme();
  return {
    light,
    // same palette as css/theme.css and the Streamlit dashboard (app/ui/theme.py)
    text: light ? "#191919" : "#ededed",
    muted: light ? "#5f5f5f" : "#a0a0a0",
    grid: light ? "rgba(11,11,11,0.07)" : "rgba(255,255,255,0.06)",
    axis: light ? "#c2c2c2" : "#3d3d3d",
    surface: light ? "#ffffff" : "#141414",
    tooltipBg: light ? "rgba(255,255,255,0.98)" : "rgba(20,20,20,0.98)",
    purple: light ? "#257de0" : "#338ced",
    cyan: light ? "#00b894" : "#00a888",
    lime: "#0aac23",
    coral: "#dc3c3d",
    amber: "#fbb315",
    orange: "#f18a59",
    // sequential blue, low -> high anomaly score (on dark, more anomalous = lighter)
    ramp: light
      ? ["#cce3fd", "#9dc8f7", "#6aabf1", "#338ced", "#2370cd", "#1757ac"]
      : ["#1757ac", "#2370cd", "#338ced", "#6aabf1", "#9dc8f7", "#cce3fd"],
    series: seriesPalette(),
  };
}

function initChart(container, height = 270) {
  if (!window.echarts) {
    container.textContent = "Chart library (ECharts) failed to load.";
    return null;
  }
  const big = document.documentElement.getAttribute("data-projector") === "true";
  container.style.height = `${Math.round(height * (big ? 1.15 : 1))}px`;
  const existing = window.echarts.getInstanceByDom(container);
  if (existing) disposeChart(existing);

  const chart = window.echarts.init(container, null, { renderer: "canvas" });
  const ro = new ResizeObserver(() => {
    if (!chart.isDisposed()) chart.resize();
  });
  ro.observe(container);
  chart.__lpRo = ro;
  _instances.add(chart);
  return chart;
}

function baseTextStyle(c) {
  const big = document.documentElement.getAttribute("data-projector") === "true";
  return {
    color: c.muted,
    fontFamily: '"Inter", system-ui, sans-serif',
    fontSize: big ? 14 : 12,
  };
}

/** 1. Overview Timeline: volume line + severity anomaly markers + horizontal brush */
export function renderOverviewTimeline(container, { totals, anomalies, onBrush, onAnomalyClick }) {
  const chart = initChart(container, 220);
  if (!chart) return null;
  const c = getColors();

  const xs = totals.map((r) => fmtTs(r.window_start));
  const ys = totals.map((r) => Number(r.n_logs || 0));

  const findY = (ts) => {
    const key = fmtTs(ts);
    let last = 0;
    for (let i = 0; i < xs.length; i++) {
      if (xs[i] <= key) last = ys[i];
      else break;
    }
    return last;
  };

  const sevConf = [
    ["high", "Critical anomaly", c.coral, "diamond", 13],
    ["medium", "Major anomaly", c.orange, "triangle", 12],
    ["low", "Minor anomaly", c.amber, "circle", 10],
  ];

  const series = [
    {
      name: "Log volume",
      type: "line",
      data: totals.map((r) => [fmtTs(r.window_start), Number(r.n_logs || 0)]),
      showSymbol: false,
      smooth: 0.15,
      lineStyle: { color: c.muted, width: 1.5 },
      areaStyle: { color: c.light ? "rgba(11,11,11,0.04)" : "rgba(255,255,255,0.04)" },
    },
  ];

  for (const [sev, name, color, symbol, size] of sevConf) {
    const pts = anomalies.filter((a) => (a.severity || "low") === sev);
    if (!pts.length) continue;
    series.push({
      name,
      type: "scatter",
      symbol,
      symbolSize: size,
      itemStyle: { color, borderColor: c.surface, borderWidth: 2 },
      data: pts.map((a) => ({
        value: [fmtTs(a.window_start), findY(a.window_start)],
        anomalyId: a.anomaly_id,
        service: a.service,
        score: a.score,
      })),
    });
  }

  chart.setOption({
    backgroundColor: "transparent",
    textStyle: baseTextStyle(c),
    tooltip: {
      trigger: "axis",
      backgroundColor: c.tooltipBg,
      borderColor: c.axis,
      textStyle: { color: c.text },
    },
    legend: { top: 0, left: 0, textStyle: { color: c.muted } },
    grid: { left: 52, right: 18, top: 38, bottom: 28 },
    toolbox: {
      right: 6,
      top: -2,
      feature: {
        brush: { type: ["lineX", "clear"], title: { lineX: "Select time range", clear: "Clear selection" } },
      },
      iconStyle: { borderColor: c.muted },
    },
    brush: {
      xAxisIndex: 0,
      brushStyle: { borderWidth: 1, color: c.light ? "rgba(37,125,224,0.10)" : "rgba(51,140,237,0.14)", borderColor: c.purple },
    },
    xAxis: {
      type: "time",
      axisLine: { lineStyle: { color: c.axis } },
      splitLine: { show: false },
    },
    yAxis: {
      type: "value",
      splitLine: { lineStyle: { color: c.grid } },
      axisLine: { show: false },
    },
    series,
  });

  if (onBrush) {
    chart.on("brushEnd", (params) => {
      const area = params.areas?.[0];
      if (!area?.coordRange || area.coordRange.length < 2) return;
      const [t0, t1] = area.coordRange;
      if (Math.abs(t1 - t0) > 1000) {
        onBrush(new Date(Math.min(t0, t1)), new Date(Math.max(t0, t1)));
      }
    });
  }

  if (onAnomalyClick) {
    chart.on("click", (params) => {
      if (params.data?.anomalyId) onAnomalyClick(params.data.anomalyId);
    });
  }

  return chart;
}

/** 2. Explore Volume by Level stacked bar chart */
export function renderLevelVolume(container, { buckets, levels, hideInfo }) {
  const chart = initChart(container, 270);
  if (!chart) return null;
  const c = getColors();

  const lvlColors = {
    INFO: c.light ? "#c2c2c2" : "#4a4a4a",
    WARN: c.amber,
    WARNING: c.amber,
    ERROR: c.orange,
    FATAL: c.coral,
    OTHER: c.light ? "#e0e0e0" : "#2e2e2e",
  };

  const order = ["INFO", "WARN", "ERROR", "FATAL", "OTHER"].filter((l) => {
    if (hideInfo && (l === "INFO" || l === "OTHER")) return false;
    return levels.includes(l);
  });

  const series = order.map((lvl) => ({
    name: lvl === "OTHER" ? "other / no level" : lvl,
    type: "bar",
    stack: "total",
    barMaxWidth: 26,
    itemStyle: { color: lvlColors[lvl] || c.purple, borderRadius: [2, 2, 0, 0] },
    data: buckets.map((b) => [b.t, b.counts[lvl] || 0]),
  }));

  chart.setOption({
    backgroundColor: "transparent",
    textStyle: baseTextStyle(c),
    tooltip: {
      trigger: "axis",
      axisPointer: { type: "shadow" },
      backgroundColor: c.tooltipBg,
      borderColor: c.axis,
      textStyle: { color: c.text },
    },
    legend: { top: 0, left: 0, textStyle: { color: c.muted } },
    grid: { left: 54, right: 16, top: 38, bottom: 28 },
    xAxis: { type: "time", axisLine: { lineStyle: { color: c.axis } }, splitLine: { show: false } },
    yAxis: { type: "value", splitLine: { lineStyle: { color: c.grid } } },
    series,
  });
  return chart;
}

/** 3. Anomalies Swim Lanes Heatmap */
export function renderSwimLanes(container, { labels, services, cells, maxScore, onCellClick }) {
  const height = Math.max(180, 100 + 42 * services.length);
  const chart = initChart(container, height);
  if (!chart) return null;
  const c = getColors();

  chart.setOption({
    backgroundColor: "transparent",
    textStyle: baseTextStyle(c),
    tooltip: {
      position: "top",
      backgroundColor: c.tooltipBg,
      borderColor: c.axis,
      textStyle: { color: c.text },
      formatter: (p) => {
        const d = p.data;
        if (!d || d.value[2] === null || d.value[2] === undefined) return "";
        const wrap = document.createElement("div");
        const l1 = document.createElement("strong");
        l1.textContent = `${services[d.value[1]]} · ${labels[d.value[0]]}`;
        const l2 = document.createElement("div");
        l2.textContent = `Score ${Number(d.value[2]).toFixed(2)} · ${d.severity}`;
        const l3 = document.createElement("div");
        l3.style.opacity = "0.8";
        l3.textContent = `${d.anomalyId} · ${d.detectors}`;
        wrap.append(l1, l2, l3);
        return wrap;
      },
    },
    grid: { left: 130, right: 72, top: 18, bottom: 38 },
    xAxis: {
      type: "category",
      data: labels,
      axisLine: { lineStyle: { color: c.axis } },
      splitArea: { show: false },
    },
    yAxis: {
      type: "category",
      data: services,
      inverse: true,
      axisLine: { lineStyle: { color: c.axis } },
      splitArea: { show: false },
    },
    visualMap: {
      min: 0,
      max: Math.max(7, maxScore || 7),
      orient: "vertical",
      right: 4,
      top: "middle",
      itemWidth: 10,
      itemHeight: 110,
      text: ["High", "Low"],
      textStyle: { color: c.muted, fontSize: 11 },
      inRange: { color: c.ramp },
    },
    series: [
      {
        name: "Anomaly score",
        type: "heatmap",
        data: cells,
        itemStyle: { borderColor: c.surface, borderWidth: 1.5, borderRadius: 3 },
        emphasis: { itemStyle: { borderColor: c.text, borderWidth: 2 } },
      },
    ],
  });

  if (onCellClick) {
    chart.on("click", (params) => {
      if (params.data?.anomalyId) onCellClick(params.data.anomalyId);
    });
  }
  return chart;
}

/** 4. Anomalies Metric with Normal Band (median ± k·MAD) */
export function renderNormalBandChart(container, { service, metric, metricLabel, points, band, anomalies, orderedServices, onAnomalyClick }) {
  const chart = initChart(container, 300);
  if (!chart) return null;
  const c = getColors();
  const svcColor = colorOf(service, orderedServices);
  const series = [];

  if (band && points.length >= 2) {
    const tStart = points[0][0];
    const tEnd = points[points.length - 1][0];
    series.push({
      name: `Normal band (median ± ${band.k}·MAD)`,
      type: "line",
      data: [[tStart, band.lo], [tEnd, band.lo]],
      lineStyle: { opacity: 0 },
      symbol: "none",
      stack: "normal-band",
      silent: true,
    });
    series.push({
      name: `Normal band (median ± ${band.k}·MAD)`,
      type: "line",
      data: [[tStart, Math.max(0, band.hi - band.lo)], [tEnd, Math.max(0, band.hi - band.lo)]],
      lineStyle: { opacity: 0 },
      symbol: "none",
      stack: "normal-band",
      areaStyle: { color: c.light ? "rgba(11,11,11,0.06)" : "rgba(255,255,255,0.07)" },
      silent: true,
    });
    series.push({
      name: "Baseline median",
      type: "line",
      data: [[tStart, band.med], [tEnd, band.med]],
      symbol: "none",
      lineStyle: { color: c.axis, width: 1.2, type: "dotted" },
      silent: true,
    });
  }

  series.push({
    name: metricLabel,
    type: "line",
    data: points,
    showSymbol: false,
    connectNulls: false,
    lineStyle: { color: svcColor, width: 2.2 },
  });

  const sevConf = [
    ["high", "Critical anomaly", c.coral, "diamond", 13],
    ["medium", "Major anomaly", c.orange, "triangle", 12],
    ["low", "Minor anomaly", c.amber, "circle", 10],
  ];

  for (const [sev, name, color, symbol, size] of sevConf) {
    const pts = anomalies.filter((a) => a.severity === sev);
    if (!pts.length) continue;
    series.push({
      name,
      type: "scatter",
      symbol,
      symbolSize: size,
      itemStyle: { color, borderColor: c.surface, borderWidth: 2 },
      data: pts.map((p) => ({ value: [p.x, p.y], anomalyId: p.id })),
    });
  }

  chart.setOption({
    backgroundColor: "transparent",
    textStyle: baseTextStyle(c),
    tooltip: {
      trigger: "axis",
      backgroundColor: c.tooltipBg,
      borderColor: c.axis,
      textStyle: { color: c.text },
    },
    legend: { top: 0, left: 0, textStyle: { color: c.muted } },
    grid: { left: 60, right: 18, top: 40, bottom: 28 },
    xAxis: { type: "time", axisLine: { lineStyle: { color: c.axis } }, splitLine: { show: false } },
    yAxis: {
      type: "value",
      splitLine: { lineStyle: { color: c.grid } },
      axisLabel: {
        formatter: (v) => (metric === "error_rate" ? `${(v * 100).toFixed(1)}%` : fmtMetric(metric, v)),
      },
    },
    series,
  });

  if (onAnomalyClick) {
    chart.on("click", (params) => {
      if (params.data?.anomalyId) onAnomalyClick(params.data.anomalyId);
    });
  }
  return chart;
}

/** 5. Predictions Forecast Chart (Actual + Dashed Forecast + Widening Uncertainty Band + Threshold) */
export function renderForecastChart(container, { service, trend, actualPoints, orderedServices }) {
  const chart = initChart(container, 285);
  if (!chart) return null;
  const c = getColors();
  const svcColor = colorOf(service, orderedServices);

  const asOf = new Date(String(trend.asOf).replace(" ", "T")).getTime();
  const slope = Number(trend.slope_per_h || 0);
  const se = Number(trend.se || 0);
  const cur = Number(trend.current || 0);
  const alarm = Number(trend.alarm);
  const horizonH = Math.max(1, Math.min(12, 1.5 * Number(trend.eta_high_h || trend.eta_h || 1)));

  const forecastPts = [];
  const bandBase = [];
  const bandSpan = [];
  for (let i = 0; i <= 24; i++) {
    const h = (horizonH * i) / 24;
    const t = asOf + h * 3600 * 1000;
    const mid = cur + slope * h;
    const lo = cur + (slope - se) * h;
    const hi = cur + (slope + se) * h;
    forecastPts.push([t, mid]);
    bandBase.push([t, lo]);
    bandSpan.push([t, Math.max(0, hi - lo)]);
  }

  chart.setOption({
    backgroundColor: "transparent",
    textStyle: baseTextStyle(c),
    tooltip: {
      trigger: "axis",
      backgroundColor: c.tooltipBg,
      borderColor: c.axis,
      textStyle: { color: c.text },
    },
    legend: { top: 0, left: 0, textStyle: { color: c.muted } },
    grid: { left: 60, right: 18, top: 40, bottom: 28 },
    xAxis: { type: "time", axisLine: { lineStyle: { color: c.axis } }, splitLine: { show: false } },
    yAxis: {
      type: "value",
      splitLine: { lineStyle: { color: c.grid } },
      axisLabel: { formatter: (v) => fmtMetric(trend.metric, v) },
    },
    series: [
      {
        name: "Forecast range (±1 s.e.)",
        type: "line",
        data: bandBase,
        lineStyle: { opacity: 0 },
        symbol: "none",
        stack: "fc-band",
        silent: true,
      },
      {
        name: "Forecast range (±1 s.e.)",
        type: "line",
        data: bandSpan,
        lineStyle: { opacity: 0 },
        symbol: "none",
        stack: "fc-band",
        areaStyle: { color: c.light ? "rgba(37,125,224,0.12)" : "rgba(51,140,237,0.14)" },
        silent: true,
      },
      {
        name: "Actual",
        type: "line",
        data: actualPoints,
        showSymbol: false,
        lineStyle: { color: svcColor, width: 2.2 },
      },
      {
        name: "Forecast",
        type: "line",
        data: forecastPts,
        showSymbol: false,
        lineStyle: { color: c.purple, width: 2.2, type: "dashed" },
        markLine: Number.isFinite(alarm)
          ? {
              silent: true,
              symbol: "none",
              lineStyle: { color: c.coral, width: 1.6, type: "dotted" },
              label: { formatter: "failure threshold", color: c.coral, position: "insideStartTop" },
              data: [{ yAxis: alarm }],
            }
          : undefined,
      },
    ],
  });
  return chart;
}

/** 6. Evidence Drawer BubbleUp Paired Horizontal Bars */
export function renderBubbleUpChart(container, { title, rows }) {
  const height = Math.max(140, 76 + 32 * rows.length);
  const chart = initChart(container, height);
  if (!chart) return null;
  const c = getColors();

  chart.setOption({
    backgroundColor: "transparent",
    textStyle: baseTextStyle(c),
    title: { text: title, left: 0, top: 0, textStyle: { color: c.text, fontSize: 13, fontWeight: 600 } },
    tooltip: {
      trigger: "axis",
      axisPointer: { type: "shadow" },
      backgroundColor: c.tooltipBg,
      borderColor: c.axis,
      textStyle: { color: c.text },
    },
    legend: { top: 20, left: 0, textStyle: { color: c.muted, fontSize: 11 } },
    grid: { left: 96, right: 20, top: 52, bottom: 24 },
    xAxis: {
      type: "value",
      axisLabel: { formatter: "{value}%" },
      splitLine: { lineStyle: { color: c.grid } },
    },
    yAxis: {
      type: "category",
      inverse: true,
      data: rows.map((r) => r.v),
      axisLine: { lineStyle: { color: c.axis } },
    },
    series: [
      {
        name: "Baseline period",
        type: "bar",
        data: rows.map((r) => r.baseline_pct),
        itemStyle: { color: c.cyan, borderRadius: [0, 3, 3, 0] },
      },
      {
        name: "This window",
        type: "bar",
        data: rows.map((r) => r.selection_pct),
        itemStyle: { color: c.purple, borderRadius: [0, 3, 3, 0] },
      },
    ],
  });
  return chart;
}

/** 7. Stacked Horizontal Bars by Service (Overview: Risk Distribution & Affected Services) */
export function renderStackedServiceBars(container, { services, stacks, unitLabel = "count" }) {
  const height = Math.max(190, 96 + 38 * services.length);
  const chart = initChart(container, height);
  if (!chart) return null;
  const c = getColors();

  const colorMap = { critical: c.coral, serious: c.orange, warning: c.amber, good: c.lime, cyan: c.cyan, purple: c.purple };
  const series = stacks.map((st) => ({
    name: st.name,
    type: "bar",
    stack: "total",
    barMaxWidth: 24,
    itemStyle: { color: colorMap[st.role] || c.purple, borderColor: c.surface, borderWidth: 1, borderRadius: 2 },
    data: st.values,
  }));

  chart.setOption({
    backgroundColor: "transparent",
    textStyle: baseTextStyle(c),
    tooltip: {
      trigger: "axis",
      axisPointer: { type: "shadow" },
      backgroundColor: c.tooltipBg,
      borderColor: c.axis,
      textStyle: { color: c.text },
    },
    legend: { top: 0, left: 0, textStyle: { color: c.muted } },
    grid: { left: 124, right: 20, top: 38, bottom: 28 },
    xAxis: {
      type: "value",
      name: unitLabel,
      nameLocation: "middle",
      nameGap: 20,
      minInterval: 1,
      splitLine: { lineStyle: { color: c.grid } },
    },
    yAxis: {
      type: "category",
      inverse: true,
      data: services,
      axisLine: { lineStyle: { color: c.axis } },
    },
    series,
  });
  return chart;
}

/** 8. Severity Breakdown Doughnut (Overview: Original Logs) */
export function renderSeverityDoughnut(container, { levels }) {
  const chart = initChart(container, 250);
  if (!chart) return null;
  const c = getColors();

  const colorOfLvl = (lvl) => {
    const u = String(lvl || "").toUpperCase();
    if (u === "FATAL") return "#b91c1c";
    if (u === "ERROR" || u === "ERR") return c.coral;
    if (u === "WARN" || u === "WARNING") return c.amber;
    if (u === "INFO" || u === "NOTICE") return c.purple;
    if (u === "DEBUG") return c.cyan;
    return c.muted;
  };

  chart.setOption({
    backgroundColor: "transparent",
    textStyle: baseTextStyle(c),
    tooltip: {
      trigger: "item",
      backgroundColor: c.tooltipBg,
      borderColor: c.axis,
      textStyle: { color: c.text },
      formatter: "{b}: {c} lines ({d}%)",
    },
    legend: { orient: "vertical", right: 6, top: "middle", textStyle: { color: c.muted } },
    series: [
      {
        name: "Log Severity",
        type: "pie",
        radius: ["52%", "78%"],
        center: ["38%", "50%"],
        avoidLabelOverlap: true,
        itemStyle: { borderColor: c.surface, borderWidth: 2, borderRadius: 4 },
        label: { show: false },
        emphasis: { label: { show: true, fontSize: 13, fontWeight: 600, color: c.text } },
        data: levels.map(([name, value]) => ({
          name,
          value,
          itemStyle: { color: colorOfLvl(name) },
        })),
      },
    ],
  });
  return chart;
}

/** 9. Log Volume Over Time + Dashed Mean + 2xStd Burst Threshold (Explore) */
export function renderVolumeBurstChart(container, { points, mean, threshold }) {
  const chart = initChart(container, 260);
  if (!chart) return null;
  const c = getColors();

  const burstPts = points.filter(([, y]) => y > threshold);
  const series = [
    {
      name: "Log volume",
      type: "line",
      data: points,
      showSymbol: false,
      smooth: 0.12,
      lineStyle: { color: c.purple, width: 2 },
      areaStyle: { color: c.light ? "rgba(37,125,224,0.10)" : "rgba(51,140,237,0.14)" },
      markLine: {
        silent: true,
        symbol: "none",
        data: [
          {
            yAxis: threshold,
            lineStyle: { color: c.coral, width: 1.6, type: "dashed" },
            label: { formatter: `Burst threshold (Mean+2σ: ${Math.round(threshold).toLocaleString()})`, color: c.coral, position: "insideEndTop" },
          },
          {
            yAxis: mean,
            lineStyle: { color: c.axis, width: 1.2, type: "dotted" },
            label: { formatter: `Mean: ${Math.round(mean).toLocaleString()}`, color: c.muted, position: "insideStartTop" },
          },
        ],
      },
    },
  ];
  if (burstPts.length) {
    series.push({
      name: "Volume burst",
      type: "scatter",
      symbol: "circle",
      symbolSize: 9,
      itemStyle: { color: c.coral, borderColor: c.surface, borderWidth: 1.5 },
      data: burstPts,
    });
  }

  chart.setOption({
    backgroundColor: "transparent",
    textStyle: baseTextStyle(c),
    tooltip: { trigger: "axis", backgroundColor: c.tooltipBg, borderColor: c.axis, textStyle: { color: c.text } },
    legend: { top: 0, left: 0, textStyle: { color: c.muted } },
    grid: { left: 56, right: 18, top: 38, bottom: 28 },
    xAxis: { type: "time", axisLine: { lineStyle: { color: c.axis } }, splitLine: { show: false } },
    yAxis: { type: "value", splitLine: { lineStyle: { color: c.grid } } },
    series,
  });
  return chart;
}

/** 10. Error & Warning Rate Over Time (Explore) */
export function renderErrorWarnRateChart(container, { errorPoints, warnPoints }) {
  const chart = initChart(container, 260);
  if (!chart) return null;
  const c = getColors();

  chart.setOption({
    backgroundColor: "transparent",
    textStyle: baseTextStyle(c),
    tooltip: {
      trigger: "axis",
      backgroundColor: c.tooltipBg,
      borderColor: c.axis,
      textStyle: { color: c.text },
      valueFormatter: (v) => `${Number(v || 0).toFixed(2)}%`,
    },
    legend: { top: 0, left: 0, textStyle: { color: c.muted } },
    grid: { left: 54, right: 18, top: 38, bottom: 28 },
    xAxis: { type: "time", axisLine: { lineStyle: { color: c.axis } }, splitLine: { show: false } },
    yAxis: {
      type: "value",
      min: 0,
      axisLabel: { formatter: "{value}%" },
      splitLine: { lineStyle: { color: c.grid } },
    },
    series: [
      {
        name: "ERROR rate %",
        type: "line",
        data: errorPoints,
        showSymbol: false,
        lineStyle: { color: c.coral, width: 2.2 },
        areaStyle: { color: c.light ? "rgba(220,60,61,0.08)" : "rgba(220,60,61,0.14)" },
      },
      {
        name: "WARN rate %",
        type: "line",
        data: warnPoints,
        showSymbol: false,
        lineStyle: { color: c.amber, width: 2 },
      },
    ],
  });
  return chart;
}

/** 11. Top 5 Event Templates Over Time (Explore: Template Drift) */
export function renderTopTemplatesChart(container, { labels, seriesData, asPercent = true }) {
  const chart = initChart(container, 290);
  if (!chart) return null;
  const c = getColors();

  chart.setOption({
    backgroundColor: "transparent",
    textStyle: baseTextStyle(c),
    tooltip: {
      trigger: "axis",
      backgroundColor: c.tooltipBg,
      borderColor: c.axis,
      textStyle: { color: c.text },
      valueFormatter: (v) => (asPercent ? `${Number(v || 0).toFixed(1)}%` : `${Math.round(Number(v || 0)).toLocaleString()} lines`),
    },
    legend: { bottom: 0, left: 0, type: "scroll", textStyle: { color: c.muted, fontSize: 11 } },
    grid: { left: 54, right: 16, top: 18, bottom: 52 },
    xAxis: { type: "category", data: labels, axisLine: { lineStyle: { color: c.axis } }, splitLine: { show: false } },
    yAxis: {
      type: "value",
      min: 0,
      axisLabel: { formatter: asPercent ? "{value}%" : "{value}" },
      splitLine: { lineStyle: { color: c.grid } },
    },
    series: seriesData.map((s, idx) => ({
      name: s.name,
      type: "line",
      data: s.values,
      showSymbol: false,
      smooth: 0.15,
      lineStyle: { color: c.series[idx % c.series.length], width: 2 },
    })),
  });
  return chart;
}

/** 12. Anomaly Score & Detector Family Timeline D1-D4 + Operating Threshold (Anomalies) */
export function renderDetectorTimelineChart(container, { rows }) {
  const chart = initChart(container, 320);
  if (!chart) return null;
  const c = getColors();

  const labels = rows.map((r) => fmtTs(r.window_start).slice(5, 19));
  const norm = (vals) => {
    const mx = Math.max(1e-9, ...vals.map((v) => Math.abs(Number(v || 0))));
    return vals.map((v) => Number((Math.abs(Number(v || 0)) / mx).toFixed(3)));
  };

  const d1 = norm(rows.map((r) => r.d1_score));
  const d2 = norm(rows.map((r) => r.d2_score));
  const d3 = norm(rows.map((r) => r.d3_score));
  const d4 = norm(rows.map((r) => r.d4_score));
  const fused = rows.map((r) => Number((Number(r.n_votes || 0) / 4).toFixed(3)));

  chart.setOption({
    backgroundColor: "transparent",
    textStyle: baseTextStyle(c),
    tooltip: {
      trigger: "axis",
      backgroundColor: c.tooltipBg,
      borderColor: c.axis,
      textStyle: { color: c.text },
      formatter: (params) => {
        if (!params?.length) return "";
        const idx = params[0].dataIndex;
        const r = rows[idx];
        const box = document.createElement("div");
        const h = document.createElement("strong");
        h.textContent = `${r.service} · ${fmtTs(r.window_start)}`;
        box.appendChild(h);
        const lines = [
          `Votes: ${r.n_votes || 0}/4 ${r.is_anomaly ? "(ANOMALY)" : "(normal)"}`,
          `D1 z-score: ${Number(r.d1_score || 0).toFixed(2)} ${r.d1_fired ? "✓ voted" : ""}`,
          `D2 new/rare tpl: ${Number(r.d2_score || 0).toFixed(2)} ${r.d2_fired ? "✓ voted" : ""}`,
          `D3 PCA error: ${Number(r.d3_score || 0).toFixed(2)} ${r.d3_fired ? "✓ voted" : ""}`,
          `D4 IForest: ${Number(r.d4_score || 0).toFixed(2)} ${r.d4_fired ? "✓ voted" : ""}`,
        ];
        for (const t of lines) {
          const d = document.createElement("div");
          d.textContent = t;
          box.appendChild(d);
        }
        return box;
      },
    },
    legend: { top: 0, left: 0, textStyle: { color: c.muted } },
    grid: { left: 52, right: 20, top: 40, bottom: 32 },
    xAxis: { type: "category", data: labels, axisLine: { lineStyle: { color: c.axis } }, splitLine: { show: false } },
    yAxis: {
      type: "value",
      min: 0,
      max: 1.05,
      name: "normalized (0–1)",
      nameLocation: "middle",
      nameGap: 36,
      splitLine: { lineStyle: { color: c.grid } },
    },
    series: [
      {
        name: "Fused vote share",
        type: "line",
        data: fused,
        showSymbol: false,
        lineStyle: { color: c.coral, width: 2.5 },
        markLine: {
          silent: true,
          symbol: "none",
          data: [{
            yAxis: 0.5,
            lineStyle: { color: c.coral, width: 1.4, type: "dashed" },
            label: { formatter: "Operating threshold (2/4 votes)", color: c.coral, position: "insideEndTop" },
          }],
        },
      },
      { name: "D1 z-score (Stat)", type: "line", data: d1, showSymbol: false, lineStyle: { color: c.series[0], width: 1.6 } },
      { name: "D2 new template (Pattern)", type: "line", data: d2, showSymbol: false, lineStyle: { color: c.series[1], width: 1.6 } },
      { name: "D3 PCA (ML)", type: "line", data: d3, showSymbol: false, lineStyle: { color: c.series[2], width: 1.6 } },
      { name: "D4 IForest (ML)", type: "line", data: d4, showSymbol: false, lineStyle: { color: c.series[3], width: 1.6 } },
    ],
  });
  return chart;
}

/** 14. Flagged Anomalies per Time Window (Anomalies) */
export function renderFlaggedPerWindowChart(container, { labels, realCounts, spikeCounts }) {
  const chart = initChart(container, 220);
  if (!chart) return null;
  const c = getColors();

  const series = [
    {
      name: "Flagged anomalies",
      type: "bar",
      stack: "a",
      barMaxWidth: 26,
      itemStyle: { color: c.coral, borderRadius: [3, 3, 0, 0] },
      data: realCounts,
    },
  ];
  if (spikeCounts.some((v) => v > 0)) {
    series.push({
      name: "Normal spikes (S5)",
      type: "bar",
      stack: "a",
      barMaxWidth: 26,
      itemStyle: { color: c.amber, borderRadius: [3, 3, 0, 0] },
      data: spikeCounts,
    });
  }

  chart.setOption({
    backgroundColor: "transparent",
    textStyle: baseTextStyle(c),
    tooltip: { trigger: "axis", axisPointer: { type: "shadow" }, backgroundColor: c.tooltipBg, borderColor: c.axis, textStyle: { color: c.text } },
    legend: { top: 0, left: 0, textStyle: { color: c.muted } },
    grid: { left: 44, right: 16, top: 36, bottom: 28 },
    xAxis: { type: "category", data: labels, axisLine: { lineStyle: { color: c.axis } }, splitLine: { show: false } },
    yAxis: { type: "value", minInterval: 1, splitLine: { lineStyle: { color: c.grid } } },
    series,
  });
  return chart;
}

/** 14. Indicative EWMA Forecast with Confidence Band (Predictions fallback when no linear ramp) */
export function renderIndicativeEwmaChart(container, { metricLabel, actualPoints, forecastPoints, bandLow, bandSpan, threshold }) {
  const chart = initChart(container, 275);
  if (!chart) return null;
  const c = getColors();

  chart.setOption({
    backgroundColor: "transparent",
    textStyle: baseTextStyle(c),
    tooltip: { trigger: "axis", backgroundColor: c.tooltipBg, borderColor: c.axis, textStyle: { color: c.text } },
    legend: { top: 0, left: 0, textStyle: { color: c.muted } },
    grid: { left: 56, right: 18, top: 38, bottom: 28 },
    xAxis: { type: "time", axisLine: { lineStyle: { color: c.axis } }, splitLine: { show: false } },
    yAxis: { type: "value", min: 0, splitLine: { lineStyle: { color: c.grid } } },
    series: [
      { name: "Confidence band", type: "line", data: bandLow, lineStyle: { opacity: 0 }, symbol: "none", stack: "ewma", silent: true },
      {
        name: "Confidence band",
        type: "line",
        data: bandSpan,
        lineStyle: { opacity: 0 },
        symbol: "none",
        stack: "ewma",
        areaStyle: { color: c.light ? "rgba(37,125,224,0.12)" : "rgba(51,140,237,0.16)" },
        silent: true,
      },
      { name: `Actual ${metricLabel}`, type: "line", data: actualPoints, showSymbol: false, lineStyle: { color: c.cyan, width: 2 } },
      {
        name: "Indicative EWMA projection",
        type: "line",
        data: forecastPoints,
        showSymbol: false,
        lineStyle: { color: c.purple, width: 2, type: "dashed" },
        markLine: threshold !== null && threshold !== undefined
          ? {
              silent: true,
              symbol: "none",
              lineStyle: { color: c.coral, width: 1.5, type: "dotted" },
              label: { formatter: "warning threshold", color: c.coral, position: "insideStartTop" },
              data: [{ yAxis: threshold }],
            }
          : undefined,
      },
    ],
  });
  return chart;
}

/** 17. Live Replay Streaming Score Chart (Live Stream) */
export function renderLiveReplayChart(container, { labels, scores, anomalies }) {
  const chart = initChart(container, 260);
  if (!chart) return null;
  const c = getColors();

  chart.setOption({
    backgroundColor: "transparent",
    textStyle: baseTextStyle(c),
    animationDurationUpdate: 180,
    tooltip: { trigger: "axis", backgroundColor: c.tooltipBg, borderColor: c.axis, textStyle: { color: c.text } },
    legend: { top: 0, left: 0, textStyle: { color: c.muted } },
    grid: { left: 50, right: 18, top: 38, bottom: 30 },
    xAxis: { type: "category", data: labels, axisLine: { lineStyle: { color: c.axis } }, splitLine: { show: false } },
    yAxis: { type: "value", min: 0, max: 1.05, splitLine: { lineStyle: { color: c.grid } } },
    series: [
      {
        name: "Fused window score",
        type: "line",
        data: scores,
        showSymbol: false,
        lineStyle: { color: c.purple, width: 2 },
        areaStyle: { color: c.light ? "rgba(37,125,224,0.09)" : "rgba(51,140,237,0.14)" },
        markLine: {
          silent: true,
          symbol: "none",
          data: [{
            yAxis: 0.5,
            lineStyle: { color: c.coral, width: 1.4, type: "dashed" },
            label: { formatter: "Alert threshold (2/4 votes)", color: c.coral, position: "insideEndTop" },
          }],
        },
      },
      {
        name: "Flagged alert",
        type: "scatter",
        symbol: "diamond",
        symbolSize: 11,
        itemStyle: { color: c.coral, borderColor: c.surface, borderWidth: 1.5 },
        data: anomalies,
      },
    ],
  });
  return chart;
}

/** 18. Model / Detector Comparison Benchmark Chart (Validation) */
export function renderModelBenchmarkChart(container, { names, metrics, xMax = 1.0, xLabel = "score" }) {
  const height = Math.max(190, 96 + 44 * names.length);
  const chart = initChart(container, height);
  if (!chart) return null;
  const c = getColors();

  chart.setOption({
    backgroundColor: "transparent",
    textStyle: baseTextStyle(c),
    tooltip: { trigger: "axis", axisPointer: { type: "shadow" }, backgroundColor: c.tooltipBg, borderColor: c.axis, textStyle: { color: c.text } },
    legend: { top: 0, left: 0, textStyle: { color: c.muted } },
    grid: { left: 138, right: 22, top: 38, bottom: 30 },
    xAxis: {
      type: "value",
      min: 0,
      max: xMax,
      name: xLabel,
      nameLocation: "middle",
      nameGap: 20,
      splitLine: { lineStyle: { color: c.grid } },
    },
    yAxis: { type: "category", inverse: true, data: names, axisLine: { lineStyle: { color: c.axis } } },
    series: metrics.map((m, idx) => ({
      name: m.name,
      type: "bar",
      barMaxWidth: 18,
      itemStyle: { color: c.series[idx % c.series.length], borderRadius: [0, 3, 3, 0] },
      data: m.values,
    })),
  });
  return chart;
}
