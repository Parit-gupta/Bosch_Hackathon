import { api } from "../api.js";
import {
  chip,
  clear,
  dataTable,
  disclosure,
  el,
  emptyState,
  fmtInt,
  pipelineBar,
  pipelineState,
  refreshIcons,
  statusBadge,
} from "../components.js";

function summarizeOutput(agent, o = {}) {
  if (o.error) return `error: ${o.error}`;
  if (agent === "log_analysis") return `${o.n_anomalies ?? "–"} anomalies · ${o.window_s ?? "–"} s windows`;
  if (agent === "correlation") return `${o.n_incidents ?? "–"} incidents · ${(o.zoom_requests || []).length} zoom request(s)`;
  if (agent === "zoom") return `looked again at ${o.zoomed ?? 0} incident(s) with ${o.fine_window_s ?? "–"} s windows`;
  if (agent === "prediction") return `${o.n_predictions ?? "–"} predictions`;
  if (agent === "advisor") return String(o.whats_wrong || "briefing written").slice(0, 160);
  return Object.entries(o)
    .filter(([, v]) => typeof v !== "object" || v === null)
    .slice(0, 4)
    .map(([k, v]) => `${k}: ${v}`)
    .join(" · ") || "ok";
}

export async function mount(root, ctx) {
  const { state } = ctx;
  const ac = new AbortController();
  let pollTimer = null;
  let selectedStageKey = null;

  const emptyHost = root.querySelector("#ag-empty");
  const content = root.querySelector("#ag-content");
  const refreshBtn = root.querySelector("#ag-refresh-btn");

  const renderTrace = (rid, events, isRunning = false) => {
    if (!rid) {
      content.classList.add("hidden");
      clear(emptyHost);
      emptyHost.appendChild(emptyState("No run trace yet. Pick a dataset in the top bar and click Run Pipeline.", "cpu"));
      refreshIcons(root);
      return;
    }

    content.classList.remove("hidden");
    clear(emptyHost);

    const stages = pipelineState(events);
    root.querySelector("#ag-run-title").textContent =
      `Run ${rid}${isRunning ? " · Live Execution In Progress" : ""}`;

    const pipeHost = root.querySelector("#ag-pipeline-host");
    const stageOutHost = root.querySelector("#ag-stage-output");
    clear(pipeHost);
    pipeHost.appendChild(pipelineBar(stages, {
      onStageClick: (st) => {
        selectedStageKey = selectedStageKey === st.key ? null : st.key;
        renderStageOutput(stages);
      },
    }));

    const renderStageOutput = (curStages) => {
      clear(stageOutHost);
      const st = curStages.find((s) => s.key === selectedStageKey);
      if (!st) return;
      stageOutHost.appendChild(el("div", { class: "card", style: { background: "var(--bg-secondary)" } }, [
        el("div", { class: "card-header" }, [
          el("strong", { text: `${st.label}: stage output` }),
          el("button", {
            type: "button",
            class: "btn btn-sm btn-ghost",
            text: "Close",
            onClick: () => {
              selectedStageKey = null;
              clear(stageOutHost);
            },
          }),
        ]),
        el("pre", { class: "json-pre", text: JSON.stringify(st.outputs || {}, null, 2) }),
      ]));
    };
    renderStageOutput(stages);

    // Parallel Log Processing Engine (PLPE) visual pipeline & worker pool cards
    const plpeSec = root.querySelector("#ag-plpe-section");
    const plpeSub = root.querySelector("#ag-plpe-subtitle");
    const plpeBadge = root.querySelector("#ag-plpe-badge");
    const plpeFlow = root.querySelector("#ag-plpe-flow");
    const plpeWorkers = root.querySelector("#ag-plpe-workers");
    const plpeChunks = root.querySelector("#ag-plpe-chunks");
    const ingestEv = [...events].reverse().find((e) => e.event === "tool" && e.tool === "ingest");
    const ingOut = ingestEv?.outputs || null;
    const profPlpe = state.profile?.plpe || null;

    if (ingOut || profPlpe) {
      plpeSec.classList.remove("hidden");
      const mode = ingOut?.plpe_mode || profPlpe?.metrics?.mode || "sequential";
      const nWorkers = Number(ingOut?.workers ?? profPlpe?.metrics?.workers ?? 1);
      const nChunks = Number(ingOut?.chunks ?? profPlpe?.metrics?.total_chunks ?? 1);
      const totalEvents = Number(ingOut?.events ?? profPlpe?.metrics?.total_events ?? 0);
      const recPerS = ingOut?.records_per_s ?? profPlpe?.metrics?.records_per_second ?? 0;
      const analyzeS = Number(ingOut?.analyze_s ?? profPlpe?.metrics?.analyze_seconds ?? 0);
      const distS = Number(ingOut?.distribute_s ?? profPlpe?.metrics?.distribute_seconds ?? 0);
      const parseS = Number(ingOut?.parse_s ?? profPlpe?.metrics?.parse_seconds ?? 0);
      const drainS = Number(ingOut?.drain_s ?? profPlpe?.metrics?.drain_seconds ?? 0);
      const aggS = Number(ingOut?.aggregation_s ?? profPlpe?.metrics?.aggregation_seconds ?? 0);
      const valS = Number(ingOut?.validation_s ?? profPlpe?.metrics?.validation_seconds ?? 0);
      const peakMb = ingOut?.peak_mb ?? profPlpe?.metrics?.peak_memory_mb;
      const reason = ingOut?.plan_reason || profPlpe?.plan?.reason || "";

      plpeSub.textContent = reason
        ? `Inside Log Analysis Agent · ${reason}`
        : "Inside Log Analysis Agent · Dataset Analyzer → Chunk Distributor → Worker Pool → Aggregator & Drain3 → Validation";

      clear(plpeBadge);
      plpeBadge.appendChild(statusBadge(mode === "parallel" ? "good" : "info", mode === "parallel" ? `parallel · ${nWorkers} workers` : "sequential · 1 worker"));
      plpeBadge.appendChild(chip(`${fmtInt(nChunks)} chunk${nChunks === 1 ? "" : "s"}`));
      if (recPerS) plpeBadge.appendChild(chip(`${fmtInt(Math.round(recPerS))} rec/s`));
      if (peakMb) plpeBadge.appendChild(chip(`${peakMb} MB RAM`));

      // 5-stage PLPE flow strip
      const plpeStages = [
        { step: "1", title: "Dataset Analyzer", detail: `${analyzeS.toFixed(3)}s · ${mode}`, active: true },
        { step: "2", title: "Chunk Distributor", detail: `${distS.toFixed(3)}s · ${nChunks} chunk(s)`, active: mode === "parallel" },
        { step: "3", title: `Worker Pool (${nWorkers})`, detail: `${parseS.toFixed(2)}s · ${fmtInt(totalEvents)} events`, active: true, accent: mode === "parallel" },
        { step: "4", title: "Aggregator + Drain3", detail: `${aggS.toFixed(2)}s (Drain ${drainS.toFixed(2)}s)`, active: mode === "parallel" },
        { step: "5", title: "Validation Layer", detail: `${valS.toFixed(3)}s · verified`, active: true },
      ];
      clear(plpeFlow);
      plpeStages.forEach((s, idx) => {
        plpeFlow.appendChild(el("div", { class: `plpe-stage${s.accent ? " plpe-stage-accent" : ""}${s.active ? "" : " plpe-stage-muted"}` }, [
          el("div", { class: "plpe-stage-head" }, [
            el("span", { class: "plpe-step-num mono", text: s.step }),
            el("span", { class: "plpe-stage-title", text: s.title }),
          ]),
          el("div", { class: "plpe-stage-meta mono", text: s.detail }),
        ]));
        if (idx < plpeStages.length - 1) {
          plpeFlow.appendChild(el("span", { class: "plpe-arrow", text: "→" }));
        }
      });

      // Individual Worker Cards (Worker 1 .. Worker N)
      let workersList = (ingOut?.workers_detail?.length ? ingOut.workers_detail : profPlpe?.workers_detail) || [];
      if (!workersList.length) {
        // Fallback for older traces recorded before workers_detail was added
        const perWorkerChunks = Math.max(1, Math.ceil(nChunks / Math.max(1, nWorkers)));
        const perWorkerEvents = Math.round(totalEvents / Math.max(1, nWorkers));
        workersList = Array.from({ length: Math.max(1, nWorkers) }, (_, i) => ({
          worker_id: `Worker ${i + 1}`,
          pid: null,
          chunks: Math.min(perWorkerChunks, Math.max(0, nChunks - i * perWorkerChunks)),
          chunk_ids: [],
          events: i === nWorkers - 1 ? Math.max(0, totalEvents - perWorkerEvents * i) : perWorkerEvents,
          parse_seconds: parseS,
          records_per_second: null,
          mode,
          estimated: true,
        }));
      }

      clear(plpeWorkers);
      workersList.forEach((w) => {
        const sharePct = totalEvents > 0 ? Math.min(100, Math.round((Number(w.events || 0) / totalEvents) * 100)) : 0;
        const chunkPreview = (w.chunk_ids && w.chunk_ids.length)
          ? ` (#${w.chunk_ids.slice(0, 6).join(", #")}${w.chunk_ids.length > 6 ? "…" : ""})`
          : "";
        plpeWorkers.appendChild(el("div", { class: `plpe-worker-card${mode === "parallel" ? " plpe-worker-parallel" : ""}` }, [
          el("div", { class: "plpe-worker-top" }, [
            el("span", { class: "plpe-worker-name", text: w.worker_id || "Worker" }),
            w.pid ? chip(`PID ${w.pid}`) : chip(w.estimated ? "re-run for PID" : mode),
          ]),
          el("div", { class: "plpe-worker-stats" }, [
            el("div", { class: "plpe-stat-row" }, [
              el("span", { class: "section-caption", text: "Events parsed" }),
              el("strong", { class: "mono", text: `${fmtInt(w.events || 0)} (${sharePct}%)` }),
            ]),
            el("div", { class: "plpe-bar-track" }, [
              el("div", { class: "plpe-bar-fill", style: { width: `${Math.max(4, sharePct)}%` } }),
            ]),
            el("div", { class: "plpe-stat-row" }, [
              el("span", { class: "section-caption", text: "Chunks" }),
              el("span", { class: "mono", text: `${fmtInt(w.chunks || 0)}${chunkPreview}` }),
            ]),
            el("div", { class: "plpe-stat-row" }, [
              el("span", { class: "section-caption", text: "Parse time" }),
              el("span", {
                class: "mono",
                text: `${Number(w.parse_seconds || 0).toFixed(3)}s${w.records_per_second ? ` · ${fmtInt(Math.round(w.records_per_second))} rec/s` : ""}`,
              }),
            ]),
          ]),
        ]));
      });

      // Expandable per-chunk breakdown table
      const chunksList = (ingOut?.chunks_detail?.length ? ingOut.chunks_detail : profPlpe?.chunks_detail) || [];
      clear(plpeChunks);
      if (chunksList.length) {
        plpeChunks.appendChild(disclosure(`Chunk Distribution (${chunksList.length} chunks across ${workersList.length} workers)`, dataTable({
          columns: [
            { key: "chunk_id", label: "Chunk", render: (c) => el("span", { class: "mono", text: `#${c.chunk_id}` }) },
            { key: "worker_id", label: "Worker", render: (c) => el("strong", { class: "mono", text: c.worker_id || "–" }) },
            { key: "pid", label: "OS PID", align: "right", render: (c) => el("span", { class: "mono section-caption", text: c.pid ?? "–" }) },
            { key: "source_file", label: "Source File", render: (c) => el("span", { class: "mono", text: c.source_file || "–" }) },
            { key: "format", label: "Format", render: (c) => chip(c.format || "generic") },
            { key: "events", label: "Events", align: "right", render: (c) => fmtInt(c.events || 0) },
            { key: "parse_seconds", label: "Parse (s)", align: "right", render: (c) => Number(c.parse_seconds || 0).toFixed(3) },
            {
              key: "status",
              label: "Status",
              render: (c) => c.from_checkpoint ? statusBadge("info", "checkpoint") : statusBadge("good", "parsed"),
            },
          ],
          rows: chunksList,
        })));
      }
    } else {
      plpeSec.classList.add("hidden");
    }

    // Agent execution summary table
    const ends = events.filter((e) => e.event === "end" && e.agent !== "orchestrator");
    const stepsHost = root.querySelector("#ag-steps-table");
    clear(stepsHost);
    stepsHost.appendChild(dataTable({
      columns: [
        { key: "agent", label: "Agent", render: (e) => el("span", { class: "mono", style: { fontWeight: 600 }, text: e.agent }) },
        { key: "duration_ms", label: "Seconds", align: "right", render: (e) => (Number(e.duration_ms || 0) / 1000).toFixed(2) },
        { key: "llm_calls", label: "LLM Calls", align: "right", render: (e) => fmtInt(e.llm_calls || 0) },
        { key: "result", label: "Result", render: (e) => summarizeOutput(e.agent, e.outputs || {}) },
      ],
      rows: ends,
      emptyText: isRunning ? "Waiting for first agent stage to finish…" : "No completed agent steps recorded.",
    }));

    // Log analysis tool steps
    const toolEvs = events.filter((e) => e.event === "tool");
    const toolsSec = root.querySelector("#ag-tools-section");
    const toolsHost = root.querySelector("#ag-tools-table");
    clear(toolsHost);
    toolsSec.classList.toggle("hidden", !toolEvs.length);
    if (toolEvs.length) {
      toolsHost.appendChild(dataTable({
        columns: [
          { key: "tool", label: "Tool", render: (e) => el("span", { class: "mono", text: e.tool || "–" }) },
          { key: "duration_ms", label: "Seconds", align: "right", render: (e) => (Number(e.duration_ms || 0) / 1000).toFixed(2) },
          { key: "result", label: "Result", render: (e) => summarizeOutput(e.tool || "", e.outputs || {}) },
        ],
        rows: toolEvs,
      }));
    }

    // Zoom handoffs
    const zooms = ends
      .filter((e) => e.agent === "correlation")
      .flatMap((e) => e.outputs?.zoom_requests || []);
    const zoomSec = root.querySelector("#ag-zoom-section");
    const zoomHost = root.querySelector("#ag-zoom-table");
    clear(zoomHost);
    zoomSec.classList.toggle("hidden", !zooms.length);
    if (zooms.length) {
      const cols = Object.keys(zooms[0]).map((k) => ({ key: k, label: k }));
      zoomHost.appendChild(dataTable({ columns: cols, rows: zooms }));
    }

    // Verifier verdicts
    const verdicts = events.filter((e) => e.event === "verdict");
    const verdHost = root.querySelector("#ag-verdicts-table");
    clear(verdHost);
    verdHost.appendChild(dataTable({
      columns: [
        { key: "checked_for", label: "For Agent", render: (e) => el("span", { class: "mono", text: e.checked_for || "–" }) },
        { key: "kind", label: "Kind" },
        {
          key: "verdict",
          label: "Verdict",
          render: (e) => {
            const v = String(e.verdict || "");
            if (v === "approved") return statusBadge("good", "approved");
            if (v === "fallback") return statusBadge("warning", "fallback");
            return chip(v || "rules");
          },
        },
        { key: "source", label: "Text From", render: (e) => chip(e.source || "rules") },
        { key: "rejected", label: "Rejected Claims", render: (e) => (e.rejected || []).join(", ") || "–" },
      ],
      rows: verdicts,
      emptyText: "No verifier verdicts recorded for this run.",
    }));

    // LLM calls
    const llmCalls = events.filter((e) => e.event === "llm_call");
    const llmSec = root.querySelector("#ag-llm-section");
    const llmHost = root.querySelector("#ag-llm-table");
    clear(llmHost);
    llmSec.classList.toggle("hidden", !llmCalls.length);
    if (llmCalls.length) {
      llmHost.appendChild(dataTable({
        columns: [
          { key: "agent", label: "Agent", render: (e) => el("span", { class: "mono", text: e.agent }) },
          { key: "kind", label: "Kind" },
          { key: "model", label: "Model", render: (e) => el("span", { class: "mono section-caption", text: e.model || "–" }) },
          { key: "ok", label: "Status", render: (e) => (e.ok ? statusBadge("good", "ok") : statusBadge("critical", "failed")) },
          { key: "input_tokens", label: "In Tok", align: "right", render: (e) => fmtInt(e.input_tokens) },
          { key: "output_tokens", label: "Out Tok", align: "right", render: (e) => fmtInt(e.output_tokens) },
          { key: "latency_ms", label: "Latency (ms)", align: "right", render: (e) => fmtInt(e.latency_ms) },
          { key: "error", label: "Error" },
        ],
        rows: llmCalls,
      }));
    }

    // Raw trace
    const rawHost = root.querySelector("#ag-raw-trace");
    clear(rawHost);
    rawHost.appendChild(disclosure(`Raw Trace (${events.length} JSON events)`, el("pre", {
      class: "json-pre",
      text: JSON.stringify(events, null, 2),
    })));

    refreshIcons(root);
  };

  const fetchAndRender = async () => {
    const activeJobId = state.activeJobId;
    const rid = activeJobId || state.meta?.run?.run_id;
    if (!rid) {
      renderTrace(null, [], false);
      return;
    }
    try {
      const events = await api.trace({ runId: rid, signal: ac.signal });
      if (!activeJobId) state.trace = events;
      renderTrace(rid, events, Boolean(activeJobId));
    } catch (err) {
      if (err.name === "AbortError") return;
      renderTrace(rid, state.trace || [], Boolean(activeJobId));
    }
  };

  refreshBtn.addEventListener("click", fetchAndRender);
  await fetchAndRender();

  // Poll only while a pipeline job is actively running
  pollTimer = setInterval(() => {
    if (state.activeJobId) fetchAndRender();
  }, 1500);

  return () => {
    ac.abort();
    if (pollTimer) clearInterval(pollTimer);
  };
}
