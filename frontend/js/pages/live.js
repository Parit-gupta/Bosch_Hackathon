import { api } from "../api.js";
import { renderLiveReplayChart } from "../charts.js";
import {
  clear,
  dataTable,
  el,
  emptyState,
  errorState,
  fmtInt,
  fmtTs,
  refreshIcons,
  statTile,
  statusBadge,
  toast,
} from "../components.js";

export async function mount(root, ctx) {
  const ac = new AbortController();
  let timer = null;
  let replayTimer = null;
  let lastAnalyzedTotal = null;

  const errHost = root.querySelector("#live-error");
  const kpiHost = root.querySelector("#live-kpis");
  const srcHost = root.querySelector("#live-sources-table");
  const runsHost = root.querySelector("#live-runs-table");
  const analyzeBtn = root.querySelector("#live-analyze-btn");
  const sendForm = root.querySelector("#live-send-form");
  const srcInput = root.querySelector("#live-source-input");
  const linesInput = root.querySelector("#live-lines-input");
  const sendBtn = root.querySelector("#live-send-btn");
  const feedback = root.querySelector("#live-send-feedback");
  const replayHost = root.querySelector("#live-replay-chart");
  const replayCap = root.querySelector("#live-replay-caption");
  const playBtn = root.querySelector("#live-replay-play");
  const resetBtn = root.querySelector("#live-replay-reset");

  // ---------------- Live Replay Score Stream ----------------
  let replayRows = [];
  let replayCursor = 0;

  const buildReplayRows = () => {
    const ws = [...(ctx.state.windowScores || [])]
      .sort((a, b) => String(a.window_start).localeCompare(String(b.window_start)));
    if (ws.length) {
      // Aggregate max vote share per timestamp across services
      const byTs = new Map();
      for (const r of ws) {
        const k = fmtTs(r.window_start).slice(5, 19);
        const score = Number((Number(r.n_votes || 0) / 4).toFixed(3));
        const prev = byTs.get(k);
        if (!prev || score > prev.score || (r.is_anomaly && !prev.is_anomaly)) {
          byTs.set(k, { label: k, score, is_anomaly: Boolean(r.is_anomaly), service: r.service });
        }
      }
      return Array.from(byTs.values());
    }
    return [];
  };

  const drawReplay = (limitCount) => {
    replayRows = buildReplayRows();
    if (!replayRows.length) {
      clear(replayHost);
      replayHost.appendChild(emptyState("No scored windows yet. Run the pipeline or send logs and click Analyse Now to stream scores.", "radio"));
      replayCap.textContent = "Waiting for analysed windows to replay.";
      return;
    }
    const n = Math.max(1, Math.min(limitCount ?? replayRows.length, replayRows.length));
    const slice = replayRows.slice(0, n);
    const labels = slice.map((r) => r.label);
    const scores = slice.map((r) => r.score);
    const alerts = slice
      .map((r, i) => (r.is_anomaly ? [i, r.score] : null))
      .filter(Boolean);
    renderLiveReplayChart(replayHost, { labels, scores, anomalies: alerts });
    const alertCount = alerts.length;
    replayCap.textContent = `Showing ${n} / ${replayRows.length} chronological time windows · ${alertCount} flagged alert(s) crossing operating threshold`;
  };

  const stopReplay = () => {
    if (replayTimer) {
      clearInterval(replayTimer);
      replayTimer = null;
    }
    playBtn.querySelector("span").textContent = "Play Replay";
  };

  playBtn.addEventListener("click", () => {
    if (replayTimer) {
      stopReplay();
      return;
    }
    replayRows = buildReplayRows();
    if (!replayRows.length) {
      toast("No windows available to replay yet", "warning");
      return;
    }
    if (replayCursor >= replayRows.length || replayCursor === 0) replayCursor = 1;
    playBtn.querySelector("span").textContent = "Pause Replay";
    drawReplay(replayCursor);
    replayTimer = setInterval(() => {
      replayCursor += Math.max(1, Math.ceil(replayRows.length / 60));
      if (replayCursor >= replayRows.length) {
        replayCursor = replayRows.length;
        drawReplay(replayCursor);
        stopReplay();
        toast("Chronological replay finished", "good");
      } else {
        drawReplay(replayCursor);
      }
    }, 220);
  });

  resetBtn.addEventListener("click", () => {
    stopReplay();
    replayCursor = 0;
    drawReplay(replayRows.length);
  });

  drawReplay();

  const pollStatus = async () => {
    try {
      const s = await api.status(ac.signal);
      clear(errHost);
      clear(kpiHost);
      clear(srcHost);
      clear(runsHost);

      if (s.last_error) {
        errHost.appendChild(errorState("Last live analysis failed", s.last_error));
      }

      const isRunning = Boolean(s.analysis_running);
      kpiHost.appendChild(statTile({ label: "Lines Received", value: fmtInt(s.received_total) }));
      kpiHost.appendChild(statTile({
        label: "Waiting for Analysis",
        value: fmtInt(s.pending_lines),
        tone: Number(s.pending_lines || 0) > 0 ? "warning" : undefined,
      }));
      kpiHost.appendChild(statTile({ label: "Analysed", value: fmtInt(s.analyzed_lines), tone: "good" }));
      kpiHost.appendChild(statTile({
        label: "Analysis Status",
        value: statusBadge(isRunning ? "warning" : "good", isRunning ? "analysing" : "idle"),
        sub: `Interval ${s.interval_s ?? "–"} s · peak ${s.peak_memory_mb ?? "–"} MB`,
        isText: true,
      }));

      const srcRows = Object.entries(s.sources || {}).map(([source, lines]) => ({ source, lines }));
      srcHost.appendChild(dataTable({
        columns: [
          { key: "source", label: "Source", render: (r) => el("span", { class: "mono", text: r.source }) },
          { key: "lines", label: "Lines", align: "right", render: (r) => fmtInt(r.lines) },
        ],
        rows: srcRows,
        emptyText: "No log streams received yet.",
      }));

      const recent = s.recent_runs || [];
      runsHost.appendChild(dataTable({
        columns: [
          { key: "finished_at", label: "Finished", render: (r) => el("span", { class: "mono section-caption", text: fmtTs(r.finished_at) }) },
          { key: "lines_analyzed", label: "Lines", align: "right", render: (r) => fmtInt(r.lines_analyzed) },
          { key: "anomalies", label: "Anomalies", align: "right", render: (r) => fmtInt(r.anomalies) },
          { key: "incidents", label: "Incidents", align: "right", render: (r) => fmtInt(r.incidents) },
          { key: "seconds", label: "Seconds", align: "right" },
          {
            key: "status",
            label: "Status",
            render: (r) => statusBadge(r.status === "ok" ? "good" : r.status === "partial" ? "warning" : "critical", r.status),
          },
        ],
        rows: recent,
        emptyText: "No live analyses completed yet.",
      }));

      // If a background live analysis completed new lines, refresh global state silently
      if (lastAnalyzedTotal !== null && Number(s.analyzed_lines || 0) > lastAnalyzedTotal) {
        await ctx.reloadRunData({ rerender: false });
        if (!replayTimer) drawReplay();
      }
      lastAnalyzedTotal = Number(s.analyzed_lines || 0);
      refreshIcons(root);
    } catch (err) {
      if (err.name === "AbortError") return;
      clear(errHost);
      errHost.appendChild(errorState(
        "Live API unreachable",
        `Start the API with \`python -m logpulse serve\`, then stream logs with \`python scripts/ship_logs.py data/sample/OpenStack_2k.log --rate 5000\`. (${err.message})`
      ));
      clear(kpiHost);
      kpiHost.appendChild(emptyState("Waiting for live API status…", "radio"));
      refreshIcons(root);
    }
  };

  analyzeBtn.addEventListener("click", async () => {
    analyzeBtn.disabled = true;
    try {
      const res = await api.analyzeNow();
      if (res.analyzed) {
        toast(`Analysed ${fmtInt(res.run?.lines_analyzed)} lines (${res.run?.status || "ok"})`, "good");
        await ctx.reloadRunData({ rerender: false });
        stopReplay();
        drawReplay();
      } else {
        toast("Nothing new to analyse yet", "warning");
      }
      await pollStatus();
    } catch (err) {
      toast(`Analyse failed: ${err.message}`, "critical");
    } finally {
      analyzeBtn.disabled = false;
    }
  });

  sendForm.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const source = (srcInput.value || "").trim() || "manual.log";
    const lines = (linesInput.value || "").split(/\r?\n/).filter((l) => l.trim().length > 0);
    if (!lines.length) {
      toast("Paste at least one log line first", "warning");
      return;
    }
    sendBtn.disabled = true;
    try {
      const res = await api.postLogs({ source, lines });
      feedback.textContent = `Accepted ${res.accepted} line(s) into ${res.source}`;
      toast(`Accepted ${res.accepted} lines into ${res.source}`, "good");
      linesInput.value = "";
      await pollStatus();
    } catch (err) {
      feedback.textContent = "";
      toast(`Failed to send logs: ${err.message}`, "critical");
    } finally {
      sendBtn.disabled = false;
    }
  });

  await pollStatus();
  timer = setInterval(pollStatus, 3000);

  return () => {
    ac.abort();
    if (timer) clearInterval(timer);
    stopReplay();
  };
}
