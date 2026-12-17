/**
 * LogPulse application shell controller.
 * Manages global state, topbar filters, pipeline runner banner, demo walkthrough,
 * keyboard shortcuts (g o..g l), Ctrl+K Command Palette, and shared Evidence Drawer.
 */
import { api } from "./api.js";
import {
  chip,
  clear,
  colorOf,
  el,
  fmtDuration,
  fmtTs,
  icon,
  inputLabel,
  parseTs,
  pipelineBar,
  pipelineState,
  refreshIcons,
  statusBadge,
  toast,
} from "./components.js";
import { closeEvidence, initEvidenceDrawer, openEvidence } from "./evidence.js";
import { ROUTES, Router } from "./router.js";

const DEMO_STEPS = [
  { route: "overview", label: "Overview: is anything wrong, where, how bad?" },
  { route: "anomalies", label: "Anomalies: open the top anomaly's evidence" },
  { route: "incidents", label: "Incidents: root cause → critical failure → impact" },
  { route: "predictions", label: "Predictions: why, how soon, what next" },
  { route: "ask", label: 'Ask: "Why is the top service at risk?"' },
];

const SHORTCUT_MAP = {
  o: "overview",
  e: "explore",
  a: "anomalies",
  i: "incidents",
  p: "predictions",
  q: "ask",
  g: "agents",
  v: "validation",
  l: "live",
};

const state = {
  meta: null,
  profile: {},
  windows: [],
  windowScores: [],
  anomalies: [],
  incidents: [],
  predictions: [],
  trace: [],
  rangePreset: "All",
  customRange: null, // [Date, Date]
  selectedServices: [],
  activeJobId: null,
  activeJob: null,
  demoStep: null,
  chatHistory: [],
  activeIncidentId: null,
  activePredictionId: null,
};

let router = null;
let _jobTimer = null;
let _cmdkOpen = false;
let _cmdkIndex = 0;

function toLocalInputValue(date) {
  if (!date) return "";
  const pad = (n) => String(n).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`;
}

function getRange() {
  const bounds = state.meta?.time_bounds;
  if (!bounds || !bounds[0] || !bounds[1]) return [null, null];
  const lo = parseTs(bounds[0]);
  const hi = parseTs(bounds[1]);
  if (!lo || !hi) return [null, null];

  if (state.rangePreset === "Last 1 h") {
    return [new Date(Math.max(lo.getTime(), hi.getTime() - 3600 * 1000)), hi];
  }
  if (state.rangePreset === "Last 15 min") {
    return [new Date(Math.max(lo.getTime(), hi.getTime() - 15 * 60 * 1000)), hi];
  }
  if (state.rangePreset === "Custom" && state.customRange) {
    const [a, b] = state.customRange;
    return [new Date(Math.max(lo.getTime(), a.getTime())), new Date(Math.min(hi.getTime(), b.getTime()))];
  }
  return [lo, hi];
}

function filterAnomalies(list = state.anomalies) {
  const [t0, t1] = getRange();
  const svcs = state.selectedServices;
  return list.filter((a) => {
    if (t0 && t1) {
      const s = parseTs(a.window_start);
      const e = parseTs(a.window_end || a.window_start);
      if (e && e < t0) return false;
      if (s && s > t1) return false;
    }
    if (svcs.length && !svcs.includes(a.service)) return false;
    return true;
  });
}

function filterIncidents(list = state.incidents) {
  const [t0, t1] = getRange();
  const svcs = state.selectedServices;
  return list.filter((inc) => {
    if (t0 && t1) {
      const s = parseTs(inc.start_ts);
      const e = parseTs(inc.end_ts || inc.start_ts);
      if (e && e < t0) return false;
      if (s && s > t1) return false;
    }
    if (svcs.length) {
      const incSvcs = inc.services || [];
      if (!incSvcs.some((s) => svcs.includes(s))) return false;
    }
    return true;
  });
}

function filterPredictions(list = state.predictions) {
  const [t0, t1] = getRange();
  const svcs = state.selectedServices;
  const padMs = 3600 * 1000;
  return list.filter((p) => {
    const asOf = parseTs(p.drivers?.as_of);
    if (t0 && t1 && asOf) {
      if (asOf.getTime() < t0.getTime() - padMs || asOf.getTime() > t1.getTime() + padMs) return false;
    }
    if (svcs.length && !svcs.includes(p.service)) return false;
    return true;
  });
}

function filterWindows(list = state.windows) {
  const [t0, t1] = getRange();
  const svcs = state.selectedServices;
  return list.filter((w) => {
    if (t0 && t1) {
      const s = parseTs(w.window_start);
      const e = parseTs(w.window_end || w.window_start);
      if (e && e < t0) return false;
      if (s && s > t1) return false;
    }
    if (svcs.length && !svcs.includes(w.service)) return false;
    return true;
  });
}

function getContext() {
  return {
    state,
    getRange,
    filterAnomalies,
    filterIncidents,
    filterPredictions,
    filterWindows,
    navigate: (route) => router.navigate(route),
    openEvidence: (kind, ident) => openEvidence(kind, ident, getContext()),
    closeEvidence,
    setServices: (svcs) => {
      state.selectedServices = Array.isArray(svcs) ? [...svcs] : [];
      renderServiceFilter();
      renderScopeSummary();
      router.renderCurrent({ soft: true });
    },
    setCustomRange: (t0, t1) => {
      state.customRange = [t0, t1];
      state.rangePreset = "Custom";
      renderRangeControls();
      renderScopeSummary();
      router.renderCurrent({ soft: true });
    },
    startPipeline,
    startDemoMode,
    reloadRunData,
  };
}

// ---------------- Data Loader ----------------
async function reloadRunData({ rerender = true } = {}) {
  try {
    const meta = await api.meta();
    state.meta = meta;
    const rid = meta?.run?.run_id;
    if (rid) {
      const [profile, windows, windowScores, anomRes, incidents, predictions, trace] = await Promise.all([
        api.profile().catch(() => ({})),
        api.windows({ limit: 8000 }).catch(() => []),
        api.windowScores({ limit: 8000 }).catch(() => []),
        api.anomalies({ limit: 5000, includeNormal: true }).catch(() => ({ data: [] })),
        api.incidents({ limit: 200 }).catch(() => []),
        api.predictions({ limit: 200 }).catch(() => []),
        api.trace({ runId: rid }).catch(() => []),
      ]);
      state.profile = profile || {};
      state.windows = windows || [];
      state.windowScores = windowScores || [];
      state.anomalies = anomRes?.data || [];
      state.incidents = incidents || [];
      state.predictions = predictions || [];
      state.trace = trace || [];
    } else {
      state.profile = {};
      state.windows = [];
      state.windowScores = [];
      state.anomalies = [];
      state.incidents = [];
      state.predictions = [];
      state.trace = [];
    }
    // Keep selectedServices valid for this run
    const valid = new Set(meta?.services || []);
    state.selectedServices = state.selectedServices.filter((s) => valid.has(s));

    renderTopbar();
    if (rerender && router) await router.renderCurrent({ soft: true });
  } catch (err) {
    toast(`Backend connection error: ${err.message}`, "critical", 5000);
  }
}

// ---------------- Topbar Rendering ----------------
function renderTopbar() {
  renderDatasetSelector();
  renderLlmPill();
  renderRangeControls();
  renderServiceFilter();
  renderScopeSummary();
  refreshIcons(document.getElementById("topbar"));
}

function renderDatasetSelector() {
  const sel = document.getElementById("dataset-select");
  if (!sel) return;
  const datasets = state.meta?.datasets || [];
  const curPath = (state.meta?.run?.input_path || "").replace(/\\/g, "/").toLowerCase();
  const prevVal = sel.value;

  clear(sel);
  if (!datasets.length) {
    sel.appendChild(el("option", { value: "", text: "No datasets found" }));
    return;
  }
  let matched = "";
  for (const d of datasets) {
    const opt = el("option", { value: d.path, text: d.label });
    if (curPath && d.path.replace(/\\/g, "/").toLowerCase() === curPath) matched = d.path;
    sel.appendChild(opt);
  }
  sel.value = matched || (datasets.some((d) => d.path === prevVal) ? prevVal : datasets[0].path);
}

function renderLlmPill() {
  const slot = document.getElementById("llm-status-slot");
  if (!slot) return;
  clear(slot);
  const prov = (state.meta?.run?.llm_provider || state.meta?.llm_provider || "none").toLowerCase();
  const calls = (state.trace || []).filter((e) => e.event === "llm_call");
  if (!prov || prov === "none") {
    slot.appendChild(chip("Rules fallback · LLM off"));
  } else if (calls.some((c) => c.ok)) {
    slot.appendChild(statusBadge("good", "LLM online"));
  } else if (calls.length) {
    slot.appendChild(statusBadge("warning", "LLM offline: rules fallback"));
  } else {
    slot.appendChild(chip(`LLM ${prov}: no calls this run`));
  }
}

function renderRangeControls() {
  document.querySelectorAll("#range-presets button").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.preset === state.rangePreset);
  });
  const wrap = document.getElementById("custom-range-wrap");
  if (!wrap) return;
  const isCustom = state.rangePreset === "Custom";
  wrap.classList.toggle("hidden", !isCustom);
  if (isCustom) {
    const [t0, t1] = getRange();
    const sIn = document.getElementById("custom-start");
    const eIn = document.getElementById("custom-end");
    if (t0 && sIn) sIn.value = toLocalInputValue(t0);
    if (t1 && eIn) eIn.value = toLocalInputValue(t1);
  }
}

function renderServiceFilter() {
  const menu = document.getElementById("service-multiselect-menu");
  const lbl = document.getElementById("service-multiselect-label");
  if (!menu || !lbl) return;
  const svcs = state.meta?.services || [];

  if (!state.selectedServices.length) lbl.textContent = "All services";
  else if (state.selectedServices.length === 1) lbl.textContent = state.selectedServices[0];
  else lbl.textContent = `${state.selectedServices.length} services`;

  clear(menu);
  if (!svcs.length) {
    menu.appendChild(el("div", { class: "section-caption", style: { padding: "6px 8px" }, text: "No services in this run" }));
    return;
  }

  if (state.selectedServices.length) {
    menu.appendChild(el("button", {
      type: "button",
      class: "btn btn-sm btn-ghost",
      style: { width: "100%", marginBottom: "4px" },
      text: "Clear selection (All services)",
      onClick: () => {
        state.selectedServices = [];
        renderServiceFilter();
        renderScopeSummary();
        router.renderCurrent({ soft: true });
      },
    }));
  }

  for (const s of svcs) {
    const checked = state.selectedServices.includes(s);
    const cb = el("input", { type: "checkbox", checked });
    cb.addEventListener("change", () => {
      if (cb.checked) {
        if (!state.selectedServices.includes(s)) state.selectedServices.push(s);
      } else {
        state.selectedServices = state.selectedServices.filter((x) => x !== s);
      }
      renderServiceFilter();
      renderScopeSummary();
      router.renderCurrent({ soft: true });
    });
    menu.appendChild(el("label", { class: "multiselect-option" }, [
      cb,
      el("span", { class: "color-dot", style: { background: colorOf(s, svcs) } }),
      el("span", { text: s }),
    ]));
  }
}

function renderScopeSummary() {
  const elSum = document.getElementById("scope-summary");
  if (!elSum) return;
  const run = state.meta?.run;
  const [t0, t1] = getRange();
  if (!run?.run_id || !t0 || !t1) {
    elSum.textContent = "No analysed run yet. Pick a dataset and press Run pipeline.";
    return;
  }
  const svcText = state.selectedServices.length ? `${state.selectedServices.length} service(s)` : "all services";
  elSum.textContent = `Scope: ${fmtTs(t0.toISOString())} → ${fmtTs(t1.toISOString())} (${fmtDuration(t0, t1)}) · ${svcText}`;
}

// ---------------- Global Pipeline Runner & Demo Banners ----------------
async function startPipeline(path, workers = null) {
  if (!path || state.activeJobId) return;
  const runBtn = document.getElementById("run-pipeline-btn");
  if (runBtn) runBtn.disabled = true;
  try {
    const job = await api.runPipeline(path, workers);
    state.activeJobId = job.run_id;
    state.activeJob = { ...job, trace: [] };
    const wLabel = workers ? ` (${workers} worker${Number(workers) > 1 ? "s" : ""})` : " (auto workers)";
    toast(`Pipeline started on ${inputLabel(path)}${wLabel}`, "purple");
    renderBanners();
    startJobPolling();
  } catch (err) {
    if (runBtn) runBtn.disabled = false;
    toast(`Failed to start pipeline: ${err.message}`, "critical", 5000);
  }
}

function startJobPolling() {
  if (_jobTimer) clearInterval(_jobTimer);
  const poll = async () => {
    if (!state.activeJobId) return;
    try {
      const j = await api.pipelineJob(state.activeJobId);
      state.activeJob = j;
      renderBanners();
      if (j.status !== "running") {
        clearInterval(_jobTimer);
        _jobTimer = null;
        const finishedStatus = j.status;
        const runBtn = document.getElementById("run-pipeline-btn");
        if (runBtn) runBtn.disabled = false;
        if (finishedStatus === "done") toast(`Pipeline complete (${j.seconds}s)`, "good");
        else if (finishedStatus === "partial") toast(`Pipeline finished with warnings (${j.seconds}s)`, "warning");
        else toast(`Pipeline failed: ${j.error || "see banner"}`, "critical", 6000);

        state.activeJobId = null;
        await reloadRunData({ rerender: true });
        setTimeout(() => {
          if (!state.activeJobId) {
            state.activeJob = null;
            renderBanners();
          }
        }, 4500);
      }
    } catch (err) {
      clearInterval(_jobTimer);
      _jobTimer = null;
      state.activeJobId = null;
      const runBtn = document.getElementById("run-pipeline-btn");
      if (runBtn) runBtn.disabled = false;
      toast(`Job poll error: ${err.message}`, "critical");
    }
  };
  poll();
  _jobTimer = setInterval(poll, 1000);
}

function startDemoMode() {
  const datasets = state.meta?.datasets || [];
  const preferred = datasets.find((d) => d.label.includes("OpenStack full")) || datasets.find((d) => d.label.includes("OpenStack")) || datasets[0];
  if (preferred && state.meta?.run?.input_path !== preferred.path && !state.activeJobId && !state.meta?.run?.run_id) {
    startPipeline(preferred.path);
  }
  state.demoStep = 0;
  renderBanners();
  router.navigate(DEMO_STEPS[0].route);
}

function renderBanners() {
  const host = document.getElementById("global-banners");
  if (!host) return;
  clear(host);

  if (state.activeJob) {
    const j = state.activeJob;
    const stages = pipelineState(j.trace || []);
    const tone = j.status === "done" ? "good" : j.status === "running" ? "warning" : "critical";
    const banner = el("div", { class: "banner" }, [
      el("div", { class: "banner-row" }, [
        el("div", { style: { display: "flex", alignItems: "center", gap: "10px", flexWrap: "wrap" } }, [
          statusBadge(tone, j.status),
          el("strong", { text: `Run Pipeline · ${inputLabel(j.path)}` }),
          el("span", { class: "section-caption mono", text: `${j.run_id} · ${j.seconds ?? 0}s` }),
        ]),
        j.status !== "running"
          ? el("button", {
              type: "button",
              class: "btn btn-sm btn-ghost",
              text: "Dismiss",
              onClick: () => {
                state.activeJob = null;
                renderBanners();
              },
            })
          : null,
      ]),
      pipelineBar(stages),
      j.error ? el("div", { class: "error-state", text: j.error }) : null,
    ]);
    host.appendChild(banner);
  }

  if (state.demoStep !== null) {
    const step = state.demoStep;
    const pills = DEMO_STEPS.map((s, idx) =>
      el("span", {
        class: `demo-step-pill${idx === step ? " current" : ""}`,
        text: `${idx + 1}. ${idx === step ? s.label : s.label.split(":")[0]}`,
      })
    );
    const controls = el("div", { style: { display: "flex", gap: "8px", alignItems: "center" } });
    if (step + 1 < DEMO_STEPS.length) {
      controls.appendChild(el("button", {
        type: "button",
        class: "btn btn-sm btn-primary",
        onClick: () => {
          state.demoStep = step + 1;
          renderBanners();
          router.navigate(DEMO_STEPS[state.demoStep].route);
        },
      }, [el("span", { text: `Next: ${DEMO_STEPS[step + 1].label.split(":")[0]}` }), icon("arrow-right", 14)]));
    }
    controls.appendChild(el("button", {
      type: "button",
      class: "btn btn-sm btn-ghost",
      text: "End Demo",
      onClick: () => {
        state.demoStep = null;
        renderBanners();
      },
    }));

    host.appendChild(el("div", { class: "banner" }, [
      el("div", { class: "banner-row" }, [
        el("div", { class: "demo-steps" }, [el("strong", { text: "Demo Path" }), ...pills]),
        controls,
      ]),
    ]));
  }
  refreshIcons(host);
}

// ---------------- Theme & Projector Controls ----------------
function applyTheme(theme) {
  document.documentElement.setAttribute("data-theme", theme);
  localStorage.setItem("logpulse_theme", theme);
  const btn = document.getElementById("theme-toggle-btn");
  if (btn) {
    clear(btn);
    btn.appendChild(icon(theme === "dark" ? "sun" : "moon", 16));
    btn.title = theme === "dark" ? "Switch to Light theme" : "Switch to Dark theme";
    refreshIcons(btn);
  }
}

function applyProjector(enabled) {
  document.documentElement.setAttribute("data-projector", enabled ? "true" : "false");
  localStorage.setItem("logpulse_projector", enabled ? "1" : "0");
  const toggle = document.getElementById("projector-toggle");
  if (toggle) toggle.checked = Boolean(enabled);
}

// ---------------- Ctrl+K Command Palette ----------------
function buildCmdkItems(query) {
  const q = query.trim().toLowerCase();
  const items = [];

  for (const [route, info] of Object.entries(ROUTES)) {
    items.push({
      icon: "compass",
      label: `Go to ${info.title}`,
      hint: `page · #/${route}`,
      run: () => router.navigate(route),
    });
  }
  items.push({
    icon: "play",
    label: "Run Pipeline on selected dataset",
    hint: "action",
    run: () => {
      const sel = document.getElementById("dataset-select");
      if (sel?.value) startPipeline(sel.value);
    },
  });
  items.push({
    icon: "contrast",
    label: "Toggle Dark / Light Theme",
    hint: "preference",
    run: () => {
      const next = document.documentElement.getAttribute("data-theme") === "dark" ? "light" : "dark";
      applyTheme(next);
      router.renderCurrent({ soft: true });
    },
  });
  items.push({
    icon: "monitor",
    label: "Toggle Projector Mode",
    hint: "preference",
    run: () => {
      const next = document.documentElement.getAttribute("data-projector") !== "true";
      applyProjector(next);
      router.renderCurrent({ soft: true });
    },
  });

  for (const svc of (state.meta?.services || []).slice(0, 12)) {
    items.push({
      icon: "layers",
      label: `Filter service: ${svc}`,
      hint: "scope",
      run: () => getContext().setServices([svc]),
    });
  }
  for (const a of (state.anomalies || []).slice(0, 12)) {
    items.push({
      icon: "shield-alert",
      label: `Inspect anomaly ${a.anomaly_id} (${a.service})`,
      hint: `evidence · ${a.severity}`,
      run: () => openEvidence("anomaly", a.anomaly_id, getContext()),
    });
  }
  for (const inc of (state.incidents || []).slice(0, 8)) {
    items.push({
      icon: "git-branch",
      label: `Inspect incident ${inc.incident_id}: ${inc.title || ""}`,
      hint: "evidence",
      run: () => openEvidence("incident", inc.incident_id, getContext()),
    });
  }

  if (!q) return items.slice(0, 14);
  return items.filter((it) => `${it.label} ${it.hint}`.toLowerCase().includes(q)).slice(0, 14);
}

function renderCmdkList() {
  const list = document.getElementById("cmdk-list");
  const input = document.getElementById("cmdk-input");
  if (!list || !input) return;
  const items = buildCmdkItems(input.value);
  _cmdkIndex = Math.max(0, Math.min(_cmdkIndex, items.length - 1));
  clear(list);

  if (!items.length) {
    list.appendChild(el("div", { class: "section-caption", style: { padding: "14px" }, text: "No matching commands." }));
    return;
  }

  items.forEach((it, idx) => {
    const btn = el("button", {
      type: "button",
      class: `cmdk-item${idx === _cmdkIndex ? " active" : ""}`,
      onClick: () => {
        closeCmdk();
        it.run();
      },
    }, [
      el("span", { class: "cmdk-item-left" }, [icon(it.icon, 16), el("span", { text: it.label })]),
      el("span", { class: "section-caption mono", text: it.hint }),
    ]);
    list.appendChild(btn);
  });
  refreshIcons(list);
}

function openCmdk() {
  _cmdkOpen = true;
  _cmdkIndex = 0;
  const backdrop = document.getElementById("cmdk-backdrop");
  const input = document.getElementById("cmdk-input");
  backdrop?.classList.add("open");
  backdrop?.setAttribute("aria-hidden", "false");
  if (input) {
    input.value = "";
    input.focus();
  }
  renderCmdkList();
}

function closeCmdk() {
  _cmdkOpen = false;
  const backdrop = document.getElementById("cmdk-backdrop");
  backdrop?.classList.remove("open");
  backdrop?.setAttribute("aria-hidden", "true");
}

// ---------------- Event Wiring ----------------
function wireShellEvents() {
  // Sidebar collapse & mobile drawer
  const collapseBtn = document.getElementById("sidebar-collapse-btn");
  const collapsed = localStorage.getItem("logpulse_sidebar_collapsed") === "1";
  if (collapsed) document.body.classList.add("sidebar-collapsed");
  collapseBtn?.addEventListener("click", () => {
    const isNow = document.body.classList.toggle("sidebar-collapsed");
    localStorage.setItem("logpulse_sidebar_collapsed", isNow ? "1" : "0");
    clear(collapseBtn);
    collapseBtn.appendChild(icon(isNow ? "panel-left-open" : "panel-left-close", 16));
    refreshIcons(collapseBtn);
  });

  document.getElementById("mobile-menu-btn")?.addEventListener("click", () => {
    document.body.classList.toggle("mobile-nav-open");
  });
  document.getElementById("sidebar-backdrop")?.addEventListener("click", () => {
    document.body.classList.remove("mobile-nav-open");
  });

  // Theme & Projector
  applyTheme(localStorage.getItem("logpulse_theme") || "dark");
  applyProjector(localStorage.getItem("logpulse_projector") === "1");

  document.getElementById("theme-toggle-btn")?.addEventListener("click", () => {
    const next = document.documentElement.getAttribute("data-theme") === "dark" ? "light" : "dark";
    applyTheme(next);
    router.renderCurrent({ soft: true });
  });
  document.getElementById("projector-toggle")?.addEventListener("change", (ev) => {
    applyProjector(ev.target.checked);
    router.renderCurrent({ soft: true });
  });

  // Run pipeline button
  document.getElementById("run-pipeline-btn")?.addEventListener("click", () => {
    const sel = document.getElementById("dataset-select");
    const wSel = document.getElementById("workers-select");
    const workers = wSel?.value ? Number(wSel.value) : null;
    if (sel?.value) startPipeline(sel.value, workers);
    else toast("Select a dataset first", "warning");
  });

  // Time range presets
  document.getElementById("range-presets")?.addEventListener("click", (ev) => {
    const btn = ev.target.closest("button[data-preset]");
    if (!btn) return;
    state.rangePreset = btn.dataset.preset;
    if (state.rangePreset === "Custom" && !state.customRange) {
      const [lo, hi] = getRange();
      if (lo && hi) state.customRange = [lo, hi];
    }
    renderRangeControls();
    renderScopeSummary();
    router.renderCurrent({ soft: true });
  });

  document.getElementById("custom-apply-btn")?.addEventListener("click", () => {
    const s = parseTs(document.getElementById("custom-start")?.value);
    const e = parseTs(document.getElementById("custom-end")?.value);
    if (!s || !e || s >= e) {
      toast("Pick a valid start time earlier than the end time", "warning");
      return;
    }
    state.customRange = [s, e];
    renderScopeSummary();
    router.renderCurrent({ soft: true });
  });

  // Service multiselect open/close
  const msWrap = document.getElementById("service-multiselect");
  const msBtn = document.getElementById("service-multiselect-btn");
  msBtn?.addEventListener("click", (ev) => {
    ev.stopPropagation();
    const isOpen = msWrap.classList.toggle("open");
    msBtn.setAttribute("aria-expanded", String(isOpen));
  });
  document.addEventListener("click", (ev) => {
    if (msWrap && !msWrap.contains(ev.target)) {
      msWrap.classList.remove("open");
      msBtn?.setAttribute("aria-expanded", "false");
    }
  });

  // Command Palette
  document.getElementById("cmdk-open-btn")?.addEventListener("click", openCmdk);
  document.getElementById("cmdk-backdrop")?.addEventListener("click", (ev) => {
    if (ev.target.id === "cmdk-backdrop") closeCmdk();
  });
  document.getElementById("cmdk-input")?.addEventListener("input", () => {
    _cmdkIndex = 0;
    renderCmdkList();
  });

  // Global keyboard shortcuts (Ctrl+K and g + key)
  let gArmed = false;
  let gTimer = null;
  document.addEventListener("keydown", (ev) => {
    if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === "k") {
      ev.preventDefault();
      if (_cmdkOpen) closeCmdk();
      else openCmdk();
      return;
    }

    if (_cmdkOpen) {
      if (ev.key === "Escape") {
        closeCmdk();
        return;
      }
      const items = buildCmdkItems(document.getElementById("cmdk-input")?.value || "");
      if (ev.key === "ArrowDown") {
        ev.preventDefault();
        _cmdkIndex = (items.length ? (_cmdkIndex + 1) % items.length : 0);
        renderCmdkList();
      } else if (ev.key === "ArrowUp") {
        ev.preventDefault();
        _cmdkIndex = (items.length ? (_cmdkIndex - 1 + items.length) % items.length : 0);
        renderCmdkList();
      } else if (ev.key === "Enter" && items[_cmdkIndex]) {
        ev.preventDefault();
        const item = items[_cmdkIndex];
        closeCmdk();
        item.run();
      }
      return;
    }

    const tag = (ev.target?.tagName || "").toLowerCase();
    if (tag === "input" || tag === "textarea" || tag === "select" || ev.target?.isContentEditable || ev.ctrlKey || ev.metaKey || ev.altKey) {
      return;
    }
    const key = ev.key.toLowerCase();
    if (gArmed && SHORTCUT_MAP[key]) {
      gArmed = false;
      clearTimeout(gTimer);
      ev.preventDefault();
      router.navigate(SHORTCUT_MAP[key]);
      return;
    }
    if (key === "g") {
      gArmed = true;
      clearTimeout(gTimer);
      gTimer = setTimeout(() => { gArmed = false; }, 1200);
    }
  });
}

// ---------------- Bootstrap ----------------
async function bootstrap() {
  initEvidenceDrawer();
  wireShellEvents();
  refreshIcons(document.body);

  const canvas = document.getElementById("page-canvas");
  router = new Router(canvas, getContext);

  await reloadRunData({ rerender: false });
  await router.renderCurrent();
}

window.addEventListener("DOMContentLoaded", bootstrap);
