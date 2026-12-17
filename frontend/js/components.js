/**
 * Shared XSS-safe DOM builders, formatters, badges, sparklines, log viewer,
 * template highlighter, data tables, pipeline bar, and toast notifications.
 */

// validated colour-blind-safe categorical palette (same as app/ui/theme.py)
export const SERIES_DARK = [
  "#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23", "#9887ef", "#eb6263",
];
export const SERIES_LIGHT = [
  "#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647",
];
export const OTHER_COLOR = "#8a8a8a";

export const DETECTORS = {
  D1: "z-score",
  D2: "new template",
  D3: "PCA",
  D4: "IForest",
  D5: "sequence",
  S5: "spike check",
};

export const METRIC_LABEL = {
  error_rate: "error rate",
  warn_rate: "warn rate",
  p95_latency_ms: "latency p95",
  max_latency_ms: "slowest operation",
  rate_5xx: "5xx rate",
  ram_pct: "RAM used",
  disk_pct: "disk used",
  vcpu_pct: "vCPU used",
  log_volume: "log volume",
  n_logs: "log volume",
  n_error: "errors",
};

export const STATUS_MAP = {
  good: { cls: "badge-good", icon: "check-circle-2", label: "Healthy", rank: 0 },
  warning: { cls: "badge-warning", icon: "alert-triangle", label: "Watch", rank: 1 },
  serious: { cls: "badge-serious", icon: "trending-up", label: "Degraded", rank: 2 },
  critical: { cls: "badge-critical", icon: "octagon-alert", label: "Critical", rank: 3 },
};

export const RISK_MAP = {
  H: { role: "critical", label: "High risk" },
  M: { role: "warning", label: "Medium risk" },
  L: { role: "good", label: "Low risk" },
};

export const SEVERITY_MAP = {
  high: { role: "critical", label: "Critical" },
  medium: { role: "serious", label: "Major" },
  low: { role: "warning", label: "Minor" },
};

const VAR_RE = /(\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b|blk_-?\d+|(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?::\d+)?(?![\w.])|\b0x[0-9a-fA-F]+\b|\b[0-9a-f]{16,}\b|(?<![\w.])-?\d+(?:\.\d+)?(?![\w.]))/g;
const SIG_RE = /([a-z_0-9]+) (-?[\d.]+(?:e[+-]?\d+)?) vs baseline (-?[\d.]+(?:e[+-]?\d+)?)(?: \(z (-?[\d.]+)\))?/g;
const TPL_VAR_RE = /(<[^<>\s]{1,12}>)/g;

/** Safe element factory — sets text via textContent to prevent XSS. */
export function el(tag, attrs = {}, children = []) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "class" || k === "className") node.className = v;
    else if (k === "text") node.textContent = String(v);
    else if (k === "dataset") Object.entries(v).forEach(([dk, dv]) => { if (dv !== undefined) node.dataset[dk] = String(dv); });
    else if (k === "style" && typeof v === "object") Object.assign(node.style, v);
    else if (k.startsWith("on") && typeof v === "function") node.addEventListener(k.slice(2).toLowerCase(), v);
    else if (v === true) node.setAttribute(k, "");
    else node.setAttribute(k, String(v));
  }
  const list = Array.isArray(children) ? children : [children];
  for (const child of list) {
    if (child === undefined || child === null || child === false) continue;
    if (typeof child === "string" || typeof child === "number") {
      node.appendChild(document.createTextNode(String(child)));
    } else if (child instanceof Node) {
      node.appendChild(child);
    }
  }
  return node;
}

export function clear(node) {
  while (node && node.firstChild) node.removeChild(node.firstChild);
  return node;
}

export function icon(name, size = 15) {
  const i = document.createElement("i");
  i.setAttribute("data-lucide", name);
  i.style.width = `${size}px`;
  i.style.height = `${size}px`;
  return i;
}

export function refreshIcons(root = document.body) {
  if (window.lucide && typeof window.lucide.createIcons === "function") {
    try {
      window.lucide.createIcons({ root });
    } catch (_) {
      window.lucide.createIcons();
    }
  }
}

export function isLightTheme() {
  return document.documentElement.getAttribute("data-theme") === "light";
}

export function seriesPalette() {
  return isLightTheme() ? SERIES_LIGHT : SERIES_DARK;
}

export function colorOf(service, orderedServices = []) {
  const idx = orderedServices.indexOf(service);
  if (idx >= 0 && idx < 8) return seriesPalette()[idx];
  return OTHER_COLOR;
}

// ---------------- Formatting ----------------
export function fmtInt(n) {
  if (n === undefined || n === null || Number.isNaN(Number(n))) return "–";
  return Math.round(Number(n)).toLocaleString();
}

export function fmtNum(n, digits = 2) {
  if (n === undefined || n === null || Number.isNaN(Number(n))) return "–";
  return Number(n).toLocaleString(undefined, { maximumFractionDigits: digits });
}

export function fmtMetric(metric, val) {
  if (val === undefined || val === null || Number.isNaN(Number(val))) return "–";
  const m = metric || "";
  const v = Number(val);
  if (m.includes("latency")) return v >= 1000 ? `${(v / 1000).toFixed(1)} s` : `${Math.round(v)} ms`;
  if (m === "error_rate" || m === "warn_rate" || m === "rate_5xx") return `${(100 * v).toFixed(1)} %`;
  if (m.endsWith("_pct")) return `${v.toFixed(1)} %`;
  if (["n_logs", "log_volume", "n_error", "n_error_explicit"].includes(m)) return `${Math.round(v).toLocaleString()} lines`;
  return Number(v.toPrecision(4)).toLocaleString();
}

export function niceSignal(text) {
  return String(text || "").replace(SIG_RE, (_, metric, obs, base, z) => {
    const zPart = z ? ` (z ${z})` : "";
    return `${METRIC_LABEL[metric] || metric} ${fmtMetric(metric, Number(obs))} vs ${fmtMetric(metric, Number(base))} normal${zPart}`;
  });
}

export function etaText(p, withConfidence = true) {
  const lo = p?.eta_minutes_low;
  const hi = p?.eta_minutes_high;
  if (lo === undefined || lo === null) return "no rising trend";
  if (Number(lo) === 0 && (hi === 0 || hi === null || hi === undefined)) return "already above alarm level";
  const rng = hi !== null && hi !== undefined ? `${Math.round(lo)}–${Math.round(hi)} min` : `${Math.round(lo)}+ min`;
  const conf = withConfidence && p?.eta_confidence ? ` (${p.eta_confidence} confidence)` : "";
  return `${rng} to threshold${conf}`;
}

export function inputLabel(path) {
  const p = String(path || "").replace(/\\/g, "/").replace(/\/+$/, "");
  if (p.endsWith("live/snapshot")) return "live stream (HTTP API)";
  const parts = p.split("/");
  return parts[parts.length - 1] || p || "–";
}

export function parseTs(v) {
  if (!v) return null;
  const s = String(v).replace(" ", "T");
  const d = new Date(s);
  return Number.isNaN(d.getTime()) ? null : d;
}

export function fmtTs(v) {
  if (!v) return "–";
  const s = String(v).replace("T", " ").replace(/\.\d+.*$/, "");
  return s.slice(0, 19);
}

export function fmtTimeOnly(v) {
  const s = fmtTs(v);
  return s.length >= 19 ? s.slice(11, 19) : s;
}

export function fmtDuration(a, b) {
  const da = parseTs(a);
  const db = parseTs(b);
  if (!da || !db) return "–";
  const sec = Math.max(0, Math.round((db.getTime() - da.getTime()) / 1000));
  if (sec >= 3600) return `${Math.floor(sec / 3600)} h ${Math.floor((sec % 3600) / 60)} min`;
  if (sec >= 60) return `${Math.floor(sec / 60)} min ${sec % 60} s`;
  return `${sec} s`;
}

// ---------------- Badges & Chips ----------------
export function statusBadge(role, customLabel) {
  const info = STATUS_MAP[role] || STATUS_MAP.warning;
  return el("span", { class: `badge ${info.cls}`, role: "status" }, [
    icon(info.icon, 13),
    el("span", { text: customLabel || info.label }),
  ]);
}

export function riskBadge(risk, extra = "") {
  const r = RISK_MAP[risk] || { role: "warning", label: String(risk || "Unknown") };
  return statusBadge(r.role, r.label + extra);
}

export function severityBadge(sev) {
  const s = SEVERITY_MAP[sev || "low"] || SEVERITY_MAP.low;
  return statusBadge(s.role, s.label);
}

export function sourceBadge(source) {
  if (source === "llm") {
    return el("span", { class: "badge badge-purple" }, [
      icon("sparkles", 12),
      el("span", { text: "grounded · Verifier checked" }),
    ]);
  }
  return chip("rules text (LLM off or fallback)");
}

export function chip(text, { isNew = false, onClick, title } = {}) {
  const tag = onClick ? "button" : "span";
  const cls = `chip${isNew ? " chip-new" : ""}${onClick ? " chip-btn" : ""}`;
  return el(tag, { class: cls, type: onClick ? "button" : undefined, onClick, title, text });
}

export function meter(pct, role = "cyan") {
  const clamped = Math.max(0, Math.min(100, Number(pct) || 0));
  return el("div", { class: "meter", "aria-label": `${Math.round(clamped)}%` }, [
    el("div", { class: `meter-fill meter-${role}`, style: { width: `${clamped.toFixed(1)}%` } }),
  ]);
}

// ---------------- Inline SVG Sparkline ----------------
export function sparklineSvg(values, { color = "var(--cyan)", width = 140, height = 28 } = {}) {
  const vals = (values || []).map(Number).filter((v) => Number.isFinite(v));
  if (vals.length < 2) return null;
  const lo = Math.min(...vals);
  const hi = Math.max(...vals);
  const span = hi - lo || 1;
  const pts = vals.map((v, i) => {
    const x = (i * (width - 4)) / (vals.length - 1) + 2;
    const y = height - 3 - ((v - lo) / span) * (height - 6);
    return `${x.toFixed(1)},${y.toFixed(1)}`;
  });

  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("width", String(width));
  svg.setAttribute("height", String(height));
  svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
  svg.setAttribute("aria-hidden", "true");

  const poly = document.createElementNS(ns, "polyline");
  poly.setAttribute("points", pts.join(" "));
  poly.setAttribute("fill", "none");
  poly.setAttribute("stroke", color);
  poly.setAttribute("stroke-width", "2");
  poly.setAttribute("stroke-linejoin", "round");
  poly.setAttribute("stroke-linecap", "round");
  svg.appendChild(poly);
  return svg;
}

// ---------------- Stat Tile ----------------
export function statTile({ label, value, sub, delta, good, sparkValues, sparkColor, tone, isText = false, help, onClick }) {
  const tile = el("div", {
    class: `card stat-tile${onClick ? " card-interactive" : ""}`,
    dataset: tone ? { tone } : undefined,
    title: help,
    onClick,
  });
  tile.appendChild(el("div", { class: "stat-label", text: label }));
  const valEl = el("div", { class: `stat-value${isText ? " is-text" : ""}` });
  if (value instanceof Node) valEl.appendChild(value);
  else valEl.textContent = String(value ?? "–");
  tile.appendChild(valEl);

  if (delta) {
    tile.appendChild(el("div", { class: `stat-delta ${good === true ? "good" : good === false ? "bad" : ""}`, text: delta }));
  }
  if (sub) {
    const subEl = el("div", { class: "stat-sub" });
    if (sub instanceof Node) subEl.appendChild(sub);
    else if (Array.isArray(sub)) sub.forEach((n) => subEl.appendChild(n instanceof Node ? n : document.createTextNode(String(n))));
    else subEl.textContent = String(sub);
    tile.appendChild(subEl);
  }
  if (sparkValues && sparkValues.length >= 2) {
    const svg = sparklineSvg(sparkValues, { color: sparkColor || "var(--cyan)", width: 150, height: 26 });
    if (svg) tile.appendChild(el("div", { class: "stat-spark" }, [svg]));
  }
  return tile;
}

// ---------------- Template & Log Viewer (XSS-safe) ----------------
export function templateHighlight(tpl) {
  const wrap = el("span", { class: "mono" });
  const text = String(tpl || "");
  let last = 0;
  for (const m of text.matchAll(TPL_VAR_RE)) {
    if (m.index > last) wrap.appendChild(document.createTextNode(text.slice(last, m.index)));
    wrap.appendChild(el("span", { class: "tpl-var", text: m[0] }));
    last = m.index + m[0].length;
  }
  if (last < text.length) wrap.appendChild(document.createTextNode(text.slice(last)));
  return wrap;
}

function appendHighlightedLogText(container, text) {
  const s = String(text || "");
  let last = 0;
  for (const m of s.matchAll(VAR_RE)) {
    if (m.index > last) container.appendChild(document.createTextNode(s.slice(last, m.index)));
    container.appendChild(el("span", { class: "log-var", text: m[0] }));
    last = m.index + m[0].length;
  }
  if (last < s.length) container.appendChild(document.createTextNode(s.slice(last)));
}

export function logViewer(rows, { focusSet = null, showCopy = true } = {}) {
  if (!rows || !rows.length) {
    return emptyState("No log lines available for this item.", "file-text");
  }
  const wrap = el("div", { class: "log-viewer-wrap" });
  const box = el("div", { class: "log-viewer", role: "log" });
  let anyGuessed = false;

  for (const r of rows) {
    if (r.guessed) anyGuessed = true;
    const key = `${r.file}:${r.line}`;
    const isFocus = focusSet && focusSet.has(key);
    const rawLvl = String(r.level || "").toUpperCase();
    const lvlText = rawLvl + (r.guessed ? "*" : "");
    const txtSpan = el("span", { class: "log-text" });
    appendHighlightedLogText(txtSpan, r.text);

    box.appendChild(el("div", { class: `log-row${isFocus ? " focus" : ""}` }, [
      el("span", { class: "log-gutter", text: `${r.file}:${r.line}` }),
      el("span", { class: `log-lvl lvl-${rawLvl}`, text: lvlText || "–" }),
      txtSpan,
    ]));
  }
  wrap.appendChild(box);

  if (anyGuessed) {
    wrap.appendChild(el("div", {
      class: "section-caption",
      text: "* Level guessed from message words (the line had no level field); guessed levels never vote.",
    }));
  }

  if (showCopy) {
    const plain = rows.map((r) => `${r.file}:${r.line}  ${r.text}`).join("\n");
    const copyBtn = el("button", {
      type: "button",
      class: "btn btn-sm btn-ghost",
      onClick: async () => {
        try {
          await navigator.clipboard.writeText(plain);
          toast("Copied log lines to clipboard", "good");
        } catch {
          toast("Clipboard copy unavailable", "warning");
        }
      },
    }, [icon("copy", 13), el("span", { text: "Copy plain text" })]);
    wrap.appendChild(el("div", { style: { display: "flex", justifyContent: "flex-end" } }, [copyBtn]));
  }
  return wrap;
}

// ---------------- Disclosure / Collapsible ----------------
export function disclosure(summaryText, contentNode, { open = false, secondary = false } = {}) {
  const d = el("details", { class: `disclosure${secondary ? " secondary-panel" : ""}`, open });
  d.appendChild(el("summary", {}, [
    el("span", { text: summaryText }),
    icon("chevron-down", 15),
  ]));
  const body = el("div", { class: "disclosure-body" });
  if (contentNode instanceof Node) body.appendChild(contentNode);
  else if (typeof contentNode === "string") body.textContent = contentNode;
  d.appendChild(body);
  return d;
}

// ---------------- Reusable Data Table ----------------
export function dataTable({ columns, rows, onRowClick, selectedKey, getRowKey, sortState, onSort, emptyText = "No records found." }) {
  if (!rows || !rows.length) {
    return emptyState(emptyText, "inbox");
  }
  const wrap = el("div", { class: "table-wrap" });
  const table = el("table", { class: "data-table" });

  const thead = el("thead");
  const htr = el("tr");
  for (const col of columns) {
    const th = el("th", {
      class: `${col.align === "right" ? "num" : ""} ${col.sortable ? "sortable" : ""}`.trim(),
      onClick: col.sortable && onSort ? () => onSort(col.key) : undefined,
    });
    const label = col.label + (sortState?.key === col.key ? (sortState.dir === "asc" ? " ↑" : " ↓") : "");
    th.textContent = label;
    htr.appendChild(th);
  }
  thead.appendChild(htr);
  table.appendChild(thead);

  const tbody = el("tbody");
  for (const row of rows) {
    const rKey = getRowKey ? getRowKey(row) : undefined;
    const isSel = selectedKey !== undefined && rKey === selectedKey;
    const tr = el("tr", {
      class: `${onRowClick ? "clickable" : ""} ${isSel ? "selected" : ""}`.trim(),
      onClick: onRowClick ? () => onRowClick(row) : undefined,
    });
    for (const col of columns) {
      const td = el("td", { class: col.align === "right" ? "num" : undefined });
      const rendered = col.render ? col.render(row) : row[col.key];
      if (rendered instanceof Node) td.appendChild(rendered);
      else if (Array.isArray(rendered)) rendered.forEach((n) => td.appendChild(n instanceof Node ? n : document.createTextNode(String(n))));
      else td.textContent = rendered === undefined || rendered === null || rendered === "" ? "–" : String(rendered);
      tr.appendChild(td);
    }
    tbody.appendChild(tr);
  }
  table.appendChild(tbody);
  wrap.appendChild(table);
  return wrap;
}

// ---------------- Empty, Error, Loading ----------------
export function emptyState(msg, ic = "inbox") {
  return el("div", { class: "empty-state" }, [
    icon(ic, 24),
    el("div", { text: msg }),
  ]);
}

export function errorState(title, detail) {
  return el("div", { class: "error-state", role: "alert" }, [
    el("strong", { text: title }),
    detail ? el("div", { class: "muted", text: String(detail) }) : null,
  ]);
}

export function loadingSkeleton(height = 140) {
  return el("div", { class: "skeleton", style: { height: `${height}px`, width: "100%" } });
}

// ---------------- Toast Notifications ----------------
export function toast(message, tone = "purple", ms = 3600) {
  const stack = document.getElementById("toast-stack");
  if (!stack) return;
  const node = el("div", { class: `toast ${tone}` }, [
    el("span", { text: message }),
  ]);
  stack.appendChild(node);
  setTimeout(() => {
    node.style.opacity = "0";
    node.style.transition = "opacity 180ms ease";
    setTimeout(() => node.remove(), 200);
  }, ms);
}

// ---------------- Agent Pipeline State & Visualiser ----------------
const STAGES = [
  ["ingest", "Ingest"],
  ["log_analysis", "Log Analysis"],
  ["correlation", "Correlation"],
  ["prediction", "Prediction"],
  ["advisor", "Advisor"],
];

export function pipelineState(events = []) {
  const tok = {};
  for (const e of events) {
    if (e.event === "llm_call") {
      const a = e.agent;
      tok[a] = (tok[a] || 0) + Number(e.input_tokens || 0) + Number(e.output_tokens || 0);
    }
  }
  const out = [];
  for (const [key, label] of STAGES) {
    if (key === "ingest") {
      const ev = events.filter((e) => e.event === "tool" && e.tool === "ingest");
      const laStarted = events.some((e) => e.agent === "log_analysis" && e.event === "start");
      const o = ev[0]?.outputs || {};
      const status = ev.length ? "done" : laStarted ? "running" : "pending";
      out.push({
        key,
        label,
        status,
        seconds: ev.length ? Number((Number(ev[0].duration_ms || 0) / 1000).toFixed(1)) : null,
        llm: 0,
        tokens: 0,
        rows: typeof o.events === "number" ? `files → ${o.events.toLocaleString()} events` : "files → events",
        outputs: o,
        passes: ev.length ? 1 : 0,
      });
      continue;
    }
    const starts = events.filter((e) => e.agent === key && e.event === "start");
    const ends = events.filter((e) => e.agent === key && e.event === "end");
    const failed = ends.some((e) => e.outputs && "error" in e.outputs);
    let status = failed
      ? "failed"
      : ends.length && ends.length >= starts.length
        ? "done"
        : starts.length
          ? "running"
          : "pending";
    if (key === "log_analysis" && status === "running" && out.length && out[0].status !== "done") {
      status = "pending";
    }
    const o = ends.length ? ends[ends.length - 1].outputs || {} : {};
    const rowsMap = {
      log_analysis: `events → ${o.n_anomalies ?? "–"} anomalies`,
      correlation: `anomalies → ${o.n_incidents ?? "–"} incidents`,
      prediction: `incidents → ${o.n_predictions ?? "–"} predictions`,
      advisor: "facts → 2 briefing answers",
    };
    const totalMs = ends.reduce((acc, e) => acc + Number(e.duration_ms || 0), 0);
    const totalLlm = ends.reduce((acc, e) => acc + Number(e.llm_calls || 0), 0);
    out.push({
      key,
      label,
      status,
      seconds: ends.length ? Number((totalMs / 1000).toFixed(1)) : null,
      llm: totalLlm,
      tokens: tok[key] || 0,
      rows: rowsMap[key] || "",
      outputs: o,
      passes: ends.length,
    });
  }
  return out;
}

export function pipelineBar(stages, { onStageClick } = {}) {
  const zoomed = stages.some((s) => (s.passes || 0) > 1);
  const bar = el("div", { class: "pipeline-bar" });
  stages.forEach((s, idx) => {
    let badgeNode;
    if (s.status === "done") badgeNode = statusBadge("good", "done");
    else if (s.status === "running") badgeNode = statusBadge("warning", "running");
    else if (s.status === "failed") badgeNode = statusBadge("critical", "failed");
    else badgeNode = chip("pending");

    const stats = s.status === "pending"
      ? "waiting for previous step"
      : `${s.seconds !== null ? s.seconds : "…"} s · ${s.llm} LLM · ${fmtInt(s.tokens)} tok`;
    const extra = s.passes > 1 ? ` · ${s.passes} passes (zoom)` : "";

    const stageNode = el("div", {
      class: `pipeline-stage status-${s.status}${onStageClick ? " card-interactive" : ""}`,
      onClick: onStageClick ? () => onStageClick(s) : undefined,
      style: onStageClick ? { cursor: "pointer" } : undefined,
    }, [
      el("strong", { text: s.label }),
      badgeNode,
      el("div", { class: "section-caption tabular", text: stats }),
      el("div", { class: "section-caption", text: `${s.rows}${extra}` }),
    ]);
    bar.appendChild(stageNode);

    if (idx < stages.length - 1) {
      const isZoomLink = s.key === "correlation" && zoomed;
      bar.appendChild(el("div", {
        class: `pipeline-link${isZoomLink ? " zoomed" : ""}`,
        title: isZoomLink ? "Zoom handoff loop between Correlation and Log Analysis" : "Next stage",
        text: isZoomLink ? "⇄" : "→",
      }));
    }
  });
  return bar;
}
