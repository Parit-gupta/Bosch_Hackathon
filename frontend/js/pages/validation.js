import { api } from "../api.js";
import { renderModelBenchmarkChart } from "../charts.js";
import {
  chip,
  clear,
  dataTable,
  el,
  emptyState,
  errorState,
  fmtInt,
  inputLabel,
  loadingSkeleton,
  parseTs,
  refreshIcons,
  statTile,
  statusBadge,
  toast,
} from "../components.js";

const SCENARIOS = {
  S1: "Errors ramp up before a failure",
  S2: "RAM climbs before a slowdown",
  S3: "Errors in several services, root cause in one",
  S4: "Latency spike before an outage",
  S5: "A normal 5× traffic spike must stay silent",
};

function buildMetricsRow(m, faPerH, lead, leadNote = "") {
  const grid = el("div", { class: "grid grid-kpis" });
  grid.appendChild(statTile({ label: "Precision", value: m.precision ?? "–", sub: "Of alarms, how many were real" }));
  grid.appendChild(statTile({ label: "Recall", value: m.recall ?? "–", sub: "Of real failures, how many caught" }));
  grid.appendChild(statTile({ label: "F1 Score", value: m.f1 ?? "–", sub: "Harmonic balance of precision & recall", tone: Number(m.f1) >= 0.8 ? "good" : undefined }));
  grid.appendChild(statTile({
    label: "False Alarms / Hour",
    value: faPerH === null || faPerH === undefined ? "–" : Number(faPerH).toPrecision(3),
    sub: "Alarms with no labelled failure",
  }));
  if (lead === null || lead === undefined) {
    grid.appendChild(statTile({ label: "Lead Time", value: "–", sub: "Not computed for this dataset" }));
  } else {
    const val = Number(lead);
    const txt = val > 0 ? `Warned ${val.toFixed(1)} min before failure` : `Detected ${Math.abs(val).toFixed(1)} min after start`;
    grid.appendChild(statTile({
      label: "Lead Time",
      value: `${val >= 0 ? "+" : ""}${val.toFixed(1)} min`,
      sub: txt,
      tone: val > 0 ? "good" : "warning",
      help: leadNote,
    }));
  }
  return grid;
}

function buildConfusionMatrix(tp, fp, fn, tn, unit) {
  const total = (tp || 0) + (fp || 0) + (fn || 0) + (tn || 0);
  const cell = (label, n, accent, note) => {
    const pct = total && n !== null && n !== undefined ? `${((100 * n) / total).toFixed(1)}%` : "";
    return el("div", { class: `card ${accent || ""}` }, [
      el("div", { class: "stat-label", text: label }),
      el("div", { class: "stat-value", text: n === null || n === undefined ? "–" : fmtInt(n) }),
      el("div", { class: "section-caption", text: `${pct}${pct ? " · " : ""}${note}` }),
    ]);
  };

  return el("div", { class: "confusion-grid" }, [
    el("div"),
    el("div", { class: "confusion-axis", text: "Labelled Failure" }),
    el("div", { class: "confusion-axis", text: "Labelled Normal" }),
    el("div", { class: "confusion-axis", text: "Flagged" }),
    cell("True Positive", tp, "card-accent-lime", `${unit} caught`),
    cell("False Positive", fp, "card-accent-amber", "false alarms"),
    el("div", { class: "confusion-axis", text: "Not Flagged" }),
    cell("False Negative", fn, "card-accent-coral", "missed"),
    cell("True Negative", tn, "", "correctly quiet"),
  ]);
}

export async function mount(root, ctx) {
  const { state } = ctx;
  const ac = new AbortController();
  const { signal } = ac;

  const evalBtn = root.querySelector("#val-eval-btn");
  const evalSel = root.querySelector("#val-eval-select");
  const evalHost = root.querySelector("#val-eval-host");
  const benchHost = root.querySelector("#val-bench-chart");
  const benchCap = root.querySelector("#val-bench-caption");
  const benchNote = root.querySelector("#val-bench-note");
  const scenHost = root.querySelector("#val-scenarios-host");
  const scenCap = root.querySelector("#val-scen-caption");
  const stressCounts = root.querySelector("#val-stress-counts");
  const stressTable = root.querySelector("#val-stress-table");
  const stressCap = root.querySelector("#val-stress-caption");

  const rid = state.meta?.run?.run_id;
  evalBtn.disabled = !rid;

  let valData = { evals: [], stress: {} };

  const renderBenchmark = (selectedEval) => {
    // 1. Prefer real labelled detector_benchmark if present on the selected evaluation
    const labelledBench =
      (selectedEval?.line_labels || []).find((ln) => ln.detector_benchmark)?.detector_benchmark ||
      (selectedEval?.session_labels || []).find((s) => s.detector_benchmark)?.detector_benchmark;

    if (labelledBench && Object.keys(labelledBench).length) {
      const names = Object.keys(labelledBench);
      benchCap.textContent = "Labelled evaluation: F1, Precision, and Recall per detector vs LogPulse fused ensemble";
      renderModelBenchmarkChart(benchHost, {
        names,
        xMax: 1.0,
        xLabel: "score (0–1)",
        metrics: [
          { name: "F1", values: names.map((n) => Number((labelledBench[n].f1 || 0).toFixed(3))) },
          { name: "Precision", values: names.map((n) => Number((labelledBench[n].precision || 0).toFixed(3))) },
          { name: "Recall", values: names.map((n) => Number((labelledBench[n].recall || 0).toFixed(3))) },
        ],
      });
      const fused = labelledBench["fused (LogPulse)"];
      const alone = Object.entries(labelledBench).filter(([k]) => k !== "fused (LogPulse)");
      const best = alone.sort((a, b) => (b[1].f1 || 0) - (a[1].f1 || 0))[0];
      benchNote.textContent = fused && best
        ? `Fused ensemble F1 = ${Number(fused.f1 || 0).toFixed(3)} vs best single detector ${best[0]} (F1 = ${Number(best[1].f1 || 0).toFixed(3)}).`
        : "Each detector evaluated individually against ground-truth labels alongside the fused rule.";
      return;
    }

    // 2. Unlabeled run: transparently compare detector vote rate & normalized mean score (never fake F1)
    const ws = state.windowScores || [];
    if (!ws.length) {
      clear(benchHost);
      benchHost.appendChild(emptyState("Run the pipeline or evaluate a labelled dataset to populate the detector comparison benchmark.", "bar-chart-2"));
      benchNote.textContent = "";
      return;
    }

    const total = Math.max(1, ws.length);
    const dets = [
      { key: "d1", name: "D1 z-score (Stat)" },
      { key: "d2", name: "D2 new template (Pattern)" },
      { key: "d3", name: "D3 PCA (ML)" },
      { key: "d4", name: "D4 IForest (ML)" },
    ];
    const voteRates = dets.map((d) => Number(((100 * ws.filter((r) => r[`${d.key}_fired`]).length) / total).toFixed(2)));
    const fusedRate = Number(((100 * ws.filter((r) => r.is_anomaly).length) / total).toFixed(2));
    const names = [...dets.map((d) => d.name), "Fused ensemble (LogPulse)"];
    const rates = [...voteRates, fusedRate];
    const maxRate = Math.max(5, Math.ceil(Math.max(...rates) * 1.2));

    benchCap.textContent = "Unlabeled run: transparent detector vote & flagged rate comparison (no fake F1 scores)";
    renderModelBenchmarkChart(benchHost, {
      names,
      xMax: Math.min(100, maxRate),
      xLabel: "% of windows flagged",
      metrics: [{ name: "Flagged / Voted %", values: rates }],
    });
    benchNote.textContent = `Because this run has no ground-truth labels, we never fabricate F1 scores — we transparently compare how often each detector voted vs the fused ensemble (${fusedRate.toFixed(1)}% of ${ws.length} windows).`;
  };

  const renderEvaluation = (stem) => {
    clear(evalHost);
    const e = (valData.evals || []).find((x) => x.stem === stem) || valData.evals?.[0];
    renderBenchmark(e);
    if (!e) {
      evalHost.appendChild(emptyState(
        'No saved evaluations yet. Run the pipeline on a labelled dataset (e.g. OpenStack full), then click "Evaluate Current Run" or run `python -m logpulse eval`.',
        "target"
      ));
      return;
    }

    if (rid && e.stem !== rid) {
      evalHost.appendChild(el("div", {
        class: "section-caption",
        text: `Showing saved evaluation from run ${e.stem}. Click "Evaluate Current Run" to score the active run.`,
      }));
    }

    const bounds = state.meta?.time_bounds || [];
    const lo = parseTs(bounds[0]);
    const hi = parseTs(bounds[1]);
    const hours = lo && hi && e.stem === rid ? Math.max(0.001, (hi.getTime() - lo.getTime()) / 3600000) : null;

    let renderedAny = false;
    for (const s of e.session_labels || []) {
      renderedAny = true;
      const m = s.session_level || {};
      const tn = (s.sessions || 0) - (s.labelled_in_data || 0) - (m.fp || 0);
      evalHost.appendChild(buildMetricsRow(m, hours ? (m.fp || 0) / hours : null, s.lead_time_minutes, s.lead_time_note));
      evalHost.appendChild(el("div", { class: "card" }, [
        el("div", { class: "card-title", text: `Per Session (${inputLabel(s.label_file)})` }),
        el("div", { class: "section-caption", text: `${s.labelled_in_data} labelled failures among ${fmtInt(s.sessions)} sessions` }),
        buildConfusionMatrix(m.tp || 0, m.fp || 0, m.fn || 0, tn, "sessions"),
      ]));
    }

    for (const ln of e.line_labels || []) {
      renderedAny = true;
      const wl = ln.window_level || {};
      const tn = (ln.windows_with_lines || 0) - (ln.alert_windows || 0) - (wl.fp || 0);
      evalHost.appendChild(buildMetricsRow(wl, ln.false_alarms_per_hour, null));
      evalHost.appendChild(el("div", { class: "card" }, [
        el("div", { class: "card-title", text: `Per Window (${ln.file})` }),
        el("div", {
          class: "section-caption",
          text: `${ln.alert_windows} windows with alert lines among ${fmtInt(ln.windows_with_lines)} · alert-line recall ${ln.alert_line_recall}`,
        }),
        buildConfusionMatrix(wl.tp || 0, wl.fp || 0, wl.fn || 0, tn, "windows"),
      ]));
    }

    if (!renderedAny) {
      evalHost.appendChild(emptyState(e.note || "No ground-truth labels found for this run.", "info"));
    }
    refreshIcons(evalHost);
  };

  const renderStressAndScenarios = () => {
    const stress = valData.stress || {};
    const tests = stress.tests || [];
    const t3 = tests.find((x) => x.test === "T3");

    clear(scenHost);
    if (!t3) {
      scenHost.appendChild(emptyState("Failure scenarios S1–S5 not computed yet. Run `python -m logpulse scenarios` or `python -m logpulse stress`.", "flask-conical"));
    } else {
      scenCap.textContent = `From stress run of ${stress.started_at || "–"} · synthetic 6h OpenStack injections`;
      for (const [k, desc] of Object.entries(SCENARIOS)) {
        const r = t3.details?.[k] || {};
        const ok = Boolean(r.passed);
        const lead = r.lead_minutes;
        const what = k === "S5" && ok
          ? "silent: no false alert"
          : k === "S3"
            ? `root cause: ${r.root_cause || "–"}`
            : lead !== null && lead !== undefined
              ? (lead > 0 ? `found ${lead} min before failure` : `found ${Math.abs(lead)} min after onset`)
              : "not detected";

        scenHost.appendChild(el("div", { class: "card scenario-row" }, [
          statusBadge(ok ? "good" : "critical", ok ? "pass" : "fail"),
          el("strong", { class: "mono", text: k }),
          el("span", { text: desc }),
          el("span", { class: "section-caption mono", style: { marginLeft: "auto" }, text: what }),
        ]));
      }
    }

    clear(stressCounts);
    clear(stressTable);
    if (!tests.length) {
      stressTable.appendChild(emptyState("Stress test T1–T12 not computed yet. Run `python -m logpulse stress`.", "shield"));
    } else {
      stressCap.textContent = `python -m logpulse stress · ${stress.started_at || "–"} · ${stress.seconds ?? "–"} s`;
      const passN = tests.filter((x) => x.status === "PASS").length;
      const partN = tests.filter((x) => x.status === "PARTIAL").length;
      const failN = tests.filter((x) => x.status === "FAIL").length;
      const infoN = tests.length - passN - partN - failN;

      stressCounts.appendChild(statTile({ label: "Pass", value: fmtInt(passN), sub: `of ${tests.length} checks`, tone: "good" }));
      stressCounts.appendChild(statTile({ label: "Partial", value: fmtInt(partN), sub: `of ${tests.length} checks`, tone: partN ? "warning" : undefined }));
      stressCounts.appendChild(statTile({ label: "Fail", value: fmtInt(failN), sub: `of ${tests.length} checks`, tone: failN ? "critical" : undefined }));
      stressCounts.appendChild(statTile({ label: "Info / N/A", value: fmtInt(infoN), sub: `of ${tests.length} checks` }));

      stressTable.appendChild(dataTable({
        columns: [
          { key: "test", label: "Test", render: (r) => el("span", { class: "mono", style: { fontWeight: 650 }, text: r.test }) },
          { key: "name", label: "Name" },
          { key: "target", label: "Target" },
          { key: "result", label: "Result" },
          {
            key: "status",
            label: "Status",
            render: (r) => {
              if (r.status === "PASS") return statusBadge("good", "pass");
              if (r.status === "FAIL") return statusBadge("critical", "fail");
              if (r.status === "PARTIAL") return statusBadge("warning", "partial");
              return chip(String(r.status || "info").toLowerCase());
            },
          },
        ],
        rows: tests,
      }));
    }
    refreshIcons(root);
  };

  const loadAll = async () => {
    clear(evalHost);
    evalHost.appendChild(loadingSkeleton(150));
    try {
      valData = await api.validation(signal);
      const evals = valData.evals || [];
      clear(evalSel);
      if (evals.length) {
        evalSel.classList.remove("hidden");
        for (const e of evals) {
          evalSel.appendChild(el("option", {
            value: e.stem,
            text: `${e.stem} · ${inputLabel(e.input)}${e.stem === rid ? " (current run)" : ""}`,
          }));
        }
        const preferred = evals.find((e) => e.stem === rid)?.stem || evals[0].stem;
        evalSel.value = preferred;
        renderEvaluation(preferred);
      } else {
        evalSel.classList.add("hidden");
        renderEvaluation(null);
      }
      renderStressAndScenarios();
    } catch (err) {
      if (err.name === "AbortError") return;
      clear(evalHost);
      evalHost.appendChild(errorState("Unable to load validation data", err.message));
    }
  };

  evalSel.addEventListener("change", () => renderEvaluation(evalSel.value));
  evalBtn.addEventListener("click", async () => {
    evalBtn.disabled = true;
    try {
      const res = await api.runEval();
      toast(`Evaluation complete: ${res.status || "ok"}`, "good");
      await loadAll();
    } catch (err) {
      toast(`Evaluation failed: ${err.message}`, "critical");
    } finally {
      evalBtn.disabled = !rid;
    }
  });

  await loadAll();
  return () => ac.abort();
}
