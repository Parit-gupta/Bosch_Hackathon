import { api } from "../api.js";
import { renderForecastChart, renderIndicativeEwmaChart } from "../charts.js";
import {
  chip,
  clear,
  colorOf,
  disclosure,
  el,
  emptyState,
  etaText,
  fmtTs,
  icon,
  METRIC_LABEL,
  meter,
  niceSignal,
  refreshIcons,
  RISK_MAP,
  riskBadge,
  sourceBadge,
  statusBadge,
  toast,
} from "../components.js";

export async function mount(root, ctx) {
  const { state } = ctx;
  const run = state.meta?.run;
  const emptyHost = root.querySelector("#pr-empty");
  const content = root.querySelector("#pr-content");

  if (!run?.run_id) {
    content.classList.add("hidden");
    emptyHost.appendChild(emptyState("No analysed run yet. Pick a dataset in the top bar and click Run Pipeline.", "trending-up"));
    return;
  }

  const preds = [...ctx.filterPredictions()].sort((a, b) => Number(b.risk_score || 0) - Number(a.risk_score || 0));
  if (!preds.length) {
    content.classList.add("hidden");
    emptyHost.appendChild(emptyState("No predictions in this range.", "trending-up"));
    return;
  }

  const ac = new AbortController();
  const { signal } = ac;
  const orderedServices = state.meta?.services || [];

  // Fetch recorded human approvals for this run
  let approvalMap = new Map();
  const loadApprovals = async () => {
    try {
      const list = await api.approvals(run.run_id, signal);
      approvalMap = new Map((list || []).map((r) => [`${r.prediction_id}::${r.action}`, r]));
    } catch {
      approvalMap = new Map();
    }
  };
  await loadApprovals();

  let selectedId = state.activePredictionId && preds.some((p) => p.prediction_id === state.activePredictionId)
    ? state.activePredictionId
    : preds[0].prediction_id;

  // ---------------- 1. Risk Cards per Service ----------------
  const cardsHost = root.querySelector("#pr-cards");
  clear(cardsHost);
  const bestBySvc = new Map();
  for (const p of preds) {
    const cur = bestBySvc.get(p.service);
    if (!cur || Number(p.risk_score || 0) > Number(cur.risk_score || 0)) bestBySvc.set(p.service, p);
  }
  const svcCards = [...bestBySvc.values()].sort((a, b) => Number(b.risk_score || 0) - Number(a.risk_score || 0)).slice(0, 8);

  const selectEl = root.querySelector("#pr-select");
  clear(selectEl);
  for (const p of preds) {
    const label = `${p.prediction_id} · ${p.service} · ${RISK_MAP[p.risk]?.label || p.risk} ${Math.round(Number(p.risk_score || 0))} · ${p.drivers?.label || "latest"}`;
    selectEl.appendChild(el("option", { value: p.prediction_id, text: label }));
  }

  const renderCards = () => {
    clear(cardsHost);
    for (const p of svcCards) {
      const role = RISK_MAP[p.risk]?.role || "warning";
      const d = p.drivers || {};
      const isSel = p.prediction_id === selectedId;
      const svcColor = colorOf(p.service, orderedServices);

      cardsHost.appendChild(el("div", {
        class: `card card-interactive${isSel ? " selected" : ""}`,
        style: isSel ? { borderColor: "var(--purple)", boxShadow: "var(--glow-purple)" } : undefined,
      }, [
        el("div", { style: { display: "flex", justifyContent: "space-between", alignItems: "center", gap: "8px", marginBottom: "8px" } }, [
          el("div", { class: "service-name" }, [
            el("span", { class: "color-dot", style: { background: svcColor } }),
            el("span", { text: p.service }),
          ]),
          el("span", { class: "mono section-caption", text: p.prediction_id }),
        ]),
        riskBadge(p.risk),
        el("div", { style: { display: "flex", justifyContent: "space-between", alignItems: "baseline", marginTop: "10px", marginBottom: "4px" } }, [
          el("span", { class: "section-caption", text: "Risk score" }),
          el("strong", { class: "mono", text: `${Math.round(Number(p.risk_score || 0))} / 100` }),
        ]),
        meter(p.risk_score, role),
        el("div", { class: "section-caption", style: { marginTop: "8px" }, text: etaText(p) }),
        el("div", { class: "section-caption", text: `As of ${d.as_of || "–"} (${d.label || "latest"})` }),
        el("div", { style: { marginTop: "10px" } }, [
          el("button", {
            type: "button",
            class: "btn btn-sm btn-ghost",
            onClick: () => {
              selectedId = p.prediction_id;
              selectEl.value = selectedId;
              renderCards();
              renderDetail();
            },
          }, [el("span", { text: isSel ? "Inspecting" : "Details" }), icon("arrow-down", 13)]),
        ]),
      ]));
    }
    refreshIcons(cardsHost);
  };

  // ---------------- 2. Selected Prediction Detail ----------------
  const detailHead = root.querySelector("#pr-detail-head");
  const evBtn = root.querySelector("#pr-evidence-btn");
  const fcHost = root.querySelector("#pr-forecasts");
  const whyHost = root.querySelector("#pr-why");
  const actHost = root.querySelector("#pr-actions");

  evBtn.addEventListener("click", () => ctx.openEvidence("prediction", selectedId));
  selectEl.addEventListener("change", () => {
    selectedId = selectEl.value;
    renderCards();
    renderDetail();
  });

  const renderDetail = () => {
    state.activePredictionId = selectedId;
    selectEl.value = selectedId;
    const p = preds.find((x) => x.prediction_id === selectedId) || preds[0];
    const d = p.drivers || {};

    clear(detailHead);
    detailHead.appendChild(riskBadge(p.risk, ` · ${Math.round(Number(p.risk_score || 0))}`));
    detailHead.appendChild(el("strong", { text: p.service }));
    detailHead.appendChild(el("span", { class: "section-caption", text: `as of ${d.as_of || "–"} · ${etaText(p)}` }));
    for (const pat of d.risk_patterns || []) detailHead.appendChild(chip(pat));
    if (p.needs_review) detailHead.appendChild(statusBadge("warning", "needs human review"));

    // Forecasts (Linear trends or Indicative EWMA fallback)
    clear(fcHost);
    const fcCaption = root.querySelector("#pr-forecast-caption");
    const trends = (d.trends || []).filter((tr) => tr && typeof tr === "object" && tr.alarm !== null && tr.alarm !== undefined);
    const allW = state.windows || [];
    const asOfStr = fmtTs(d.as_of);

    if (trends.length) {
      fcCaption.textContent = "Linear extrapolation from recent windows (actual solid · forecast dashed · widening ±1 s.e. band · failure threshold). Labelled indicative, not validated.";
      fcHost.style.gridTemplateColumns = trends.length === 1 ? "1fr" : "";

      for (const tr of trends.slice(0, 2)) {
        const m = tr.metric;
        const sw = allW
          .filter((w) => w.service === p.service && fmtTs(w.window_start) <= asOfStr)
          .sort((a, b) => String(a.window_start).localeCompare(String(b.window_start)))
          .slice(-36);
        const actualPoints = sw
          .filter((w) => w[m] !== null && w[m] !== undefined)
          .map((w) => [fmtTs(w.window_start), Number(w[m])]);

        const card = el("div", { class: "card" }, [
          el("div", { class: "card-title", text: `${METRIC_LABEL[m] || m} (R² ${tr.r2 ?? "–"}, ${tr.confidence || "low"} confidence)` }),
        ]);
        const chartDiv = el("div", { class: "chart-box" });
        card.appendChild(chartDiv);
        fcHost.appendChild(card);

        renderForecastChart(chartDiv, {
          service: p.service,
          trend: { ...tr, asOf: d.as_of },
          actualPoints,
          orderedServices,
        });
      }
    } else {
      // Indicative EWMA projection on service volume so operators always see a short-term projection with confidence band
      const sw = allW
        .filter((w) => w.service === p.service && Number(w.n_logs || 0) > 0)
        .sort((a, b) => String(a.window_start).localeCompare(String(b.window_start)))
        .slice(-36);
      if (sw.length < 4) {
        fcHost.style.gridTemplateColumns = "1fr";
        fcHost.appendChild(emptyState("Too few windows to compute an indicative EWMA forecast for this service.", "trending-up"));
      } else {
        fcCaption.textContent = "No steep linear failure ramp detected — showing indicative EWMA projection (α = 0.35, ±1.5σ confidence band vs Mean+2σ warning threshold). Explicitly indicative, not validated.";
        fcHost.style.gridTemplateColumns = "1fr";
        const alpha = 0.35;
        const ys = sw.map((w) => Number(w.n_logs || 0));
        let level = ys[0];
        let trend = ys[1] - ys[0];
        const residuals = [];
        for (let i = 1; i < ys.length; i++) {
          const prev = level;
          level = alpha * ys[i] + (1 - alpha) * (level + trend);
          trend = 0.15 * (level - prev) + 0.85 * trend;
          residuals.push(ys[i] - level);
        }
        const meanY = ys.reduce((s, v) => s + v, 0) / ys.length;
        const stdY = Math.sqrt(ys.reduce((s, v) => s + (v - meanY) ** 2, 0) / ys.length);
        const resStd = Math.sqrt(residuals.reduce((s, v) => s + v * v, 0) / Math.max(1, residuals.length));
        const stepMs = Math.max(10000, (Number(state.meta?.run?.window_s) || 600) * 1000);
        const lastMs = new Date(String(sw[sw.length - 1].window_start).replace(" ", "T")).getTime();

        const actualPoints = sw.map((w) => [fmtTs(w.window_start), Number(w.n_logs || 0)]);
        const forecastPoints = [[lastMs, Number(level.toFixed(1))]];
        const bandLow = [[lastMs, Number(level.toFixed(1))]];
        const bandSpan = [[lastMs, 0]];
        for (let h = 1; h <= 6; h++) {
          const t = lastMs + h * stepMs;
          const pred = Math.max(0, level + trend * h * 0.5);
          const half = 1.5 * resStd * Math.sqrt(h);
          const lo = Math.max(0, pred - half);
          forecastPoints.push([t, Number(pred.toFixed(1))]);
          bandLow.push([t, Number(lo.toFixed(1))]);
          bandSpan.push([t, Number((pred + half - lo).toFixed(1))]);
        }

        const card = el("div", { class: "card" }, [
          el("div", { class: "card-title", text: `${p.service}: Indicative EWMA Log Volume Projection` }),
        ]);
        const chartDiv = el("div", { class: "chart-box" });
        card.appendChild(chartDiv);
        fcHost.appendChild(card);

        renderIndicativeEwmaChart(chartDiv, {
          metricLabel: "log volume",
          actualPoints,
          forecastPoints,
          bandLow,
          bandSpan,
          threshold: meanY + 2 * stdY,
        });
      }
    }

    // Why (top 3 factors + explanation)
    clear(whyHost);
    const facs = [...(d.factors || [])].sort((a, b) => Number(b.points || 0) - Number(a.points || 0));
    if (!facs.length) {
      whyHost.appendChild(emptyState("No scoring factors listed.", "info"));
    } else {
      for (const f of facs.slice(0, 3)) {
        whyHost.appendChild(el("div", { class: "card" }, [
          el("div", { style: { display: "flex", alignItems: "center", gap: "8px", marginBottom: "4px" } }, [
            el("span", { class: "badge badge-purple mono", text: `+${Math.round(Number(f.points || 0))} pts` }),
            el("strong", { text: String(f.factor || "Driver") }),
          ]),
          el("div", { class: "section-caption", text: niceSignal(f.detail) }),
        ]));
      }
      if (facs.length > 3) {
        whyHost.appendChild(el("div", { class: "section-caption", text: `${facs.length - 3} smaller factor(s) available in the Evidence Drawer.` }));
      }
    }

    if (p.explanation) {
      const expBody = el("div", { style: { display: "flex", flexDirection: "column", gap: "8px" } }, [
        el("div", { style: { whiteSpace: "pre-wrap", fontSize: "0.88rem" }, text: p.explanation }),
        el("div", {}, [sourceBadge(p.explanation_source)]),
      ]);
      whyHost.appendChild(disclosure("Explanation", expBody, { open: document.documentElement.getAttribute("data-projector") !== "true" }));
    }

    // What Next (Playbook Actions + Human Approval)
    clear(actHost);
    const actions = p.actions || [];
    if (!actions.length) {
      actHost.appendChild(emptyState("No playbook action matched: needs human review.", "clipboard-list"));
    } else {
      for (const act of actions) {
        const rec = approvalMap.get(`${p.prediction_id}::${act.action}`);
        const controls = el("div", { class: "action-buttons" });

        if (rec) {
          controls.appendChild(statusBadge(rec.decision === "approved" ? "good" : "warning", rec.decision));
          controls.appendChild(el("span", { class: "mono section-caption", text: String(rec.ts || "").slice(11, 19) }));
        } else {
          const submit = async (decision) => {
            try {
              const saved = await api.saveApproval({
                runId: run.run_id,
                predictionId: p.prediction_id,
                action: act.action,
                decision,
              });
              approvalMap.set(`${p.prediction_id}::${act.action}`, saved);
              toast(`Recorded decision: ${decision} (not executed)`, decision === "approved" ? "good" : "warning");
              renderDetail();
            } catch (err) {
              toast(`Could not record decision: ${err.message}`, "critical");
            }
          };

          controls.appendChild(el("button", {
            type: "button",
            class: "btn btn-sm btn-approve",
            onClick: () => submit("approved"),
          }, [icon("check", 14), el("span", { text: "Approve" })]));

          controls.appendChild(el("button", {
            type: "button",
            class: "btn btn-sm btn-dismiss",
            onClick: () => submit("dismissed"),
          }, [icon("x", 14), el("span", { text: "Dismiss" })]));
        }

        actHost.appendChild(el("div", { class: "card action-row" }, [
          el("div", { style: { flex: "1 1 260px" } }, [
            el("div", { class: "card-title", text: act.action }),
            el("div", {
              class: "section-caption",
              text: `Confidence ${act.confidence ?? "–"} · Impact: ${act.impact ?? "–"} · Recovery: ${act.recovery_time ?? "–"}`,
            }),
          ]),
          controls,
        ]));
      }
    }
    refreshIcons(root);
  };

  renderCards();
  renderDetail();
  return () => ac.abort();
}
