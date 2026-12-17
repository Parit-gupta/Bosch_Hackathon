import { api } from "../api.js";
import {
  chip,
  clear,
  disclosure,
  el,
  emptyState,
  errorState,
  icon,
  loadingSkeleton,
  logViewer,
  niceSignal,
  refreshIcons,
  sourceBadge,
  statusBadge,
} from "../components.js";

const LINE_RE = /([\w.\-]+\.(?:log|txt|jsonl|csv|out)):(\d+)/g;
const FRAC_RE = /(\d{2}:\d{2}:\d{2})\.\d+/g;

function readableAnswer(text) {
  return niceSignal(text).replace(FRAC_RE, "$1");
}

function extractCitations(resp) {
  const out = [];
  const seen = new Set();
  for (const cid of resp.citations || []) {
    const s = String(cid);
    const kind = { A: "anomaly", I: "incident", P: "prediction" }[s[0]];
    if (kind && !seen.has(s)) {
      seen.add(s);
      out.push({ label: s, kind, ident: s });
    }
  }
  for (const m of String(resp.answer || "").matchAll(LINE_RE)) {
    const ident = `${m[1]}:${m[2]}`;
    if (!seen.has(ident)) {
      seen.add(ident);
      out.push({ label: `L-${m[2]}`, kind: "line", ident });
    }
  }
  return out.slice(0, 8);
}

export async function mount(root, ctx) {
  const { state } = ctx;
  const run = state.meta?.run;
  const emptyHost = root.querySelector("#ask-empty");
  const content = root.querySelector("#ask-content");
  const modeSlot = root.querySelector("#ask-mode-slot");

  if (!run?.run_id) {
    content.classList.add("hidden");
    emptyHost.appendChild(emptyState("No analysed run yet. Pick a dataset in the top bar and click Run Pipeline.", "sparkles"));
    return;
  }

  const ac = new AbortController();
  const { signal } = ac;

  const prov = (state.meta?.llm_provider || "none").toLowerCase();
  clear(modeSlot);
  modeSlot.appendChild(
    prov === "anthropic"
      ? statusBadge("good", "Claude answers open questions with read-only tools")
      : prov === "ollama"
      ? statusBadge("good", "Local model (Ollama) words the answers; the Verifier checks every number and ID")
      : prov === "gemini"
      ? statusBadge("good", "Gemini words the answers; the Verifier checks every number and ID")
      : chip("Rules answers (LLM off): same verified facts, worded by rules")
  );

  const topSvc = state.predictions?.[0]?.service || state.meta?.services?.[0] || "the system";
  const STARTERS = [
    { q: `Why is ${topSvc} at risk?`, note: "Risk score, key drivers behind it, and supporting evidence" },
    { q: "What should I do now?", note: "Recommended playbook actions for a human to approve" },
    { q: "What changed before the spike?", note: "Message types that surged right before the sharpest spike" },
    { q: "What's with your logs?", note: "Anomalies, service risk, and evidence in one briefing" },
    { q: "What is the root cause?", note: "Earliest anomalous component and its first raw log line" },
    { q: "When did it start?", note: "Timestamp when the first anomaly stood out from baseline" },
  ];

  const suggestedBar = root.querySelector("#ask-suggested-bar");
  const suggestedChips = root.querySelector("#ask-suggested-chips");
  const startersHost = root.querySelector("#ask-starters");
  const streamHost = root.querySelector("#ask-stream");
  const form = root.querySelector("#ask-form");
  const input = root.querySelector("#ask-input");
  const sendBtn = root.querySelector("#ask-send-btn");
  const clearBtn = root.querySelector("#ask-clear-btn");

  let busy = false;

  const sendQuestion = async (questionText) => {
    const q = questionText.trim();
    if (!q || busy) return;
    busy = true;
    sendBtn.disabled = true;
    input.value = "";

    const turn = {
      q,
      at: new Date().toTimeString().slice(0, 8),
      loading: true,
      resp: null,
      error: null,
      evidenceLines: null,
    };
    state.chatHistory.push(turn);
    renderChat();

    try {
      const resp = await api.ask(q, signal);
      turn.resp = resp;
      turn.loading = false;

      // If answer has " Evidence: ..." with file:line refs, prefetch those lines for inline log viewer
      const idx = String(resp.answer || "").indexOf(" Evidence: ");
      if (idx >= 0) {
        const evPart = resp.answer.slice(idx + " Evidence: ".length);
        const refs = [];
        for (const m of evPart.matchAll(LINE_RE)) {
          refs.push({ file: m[1], line: Number(m[2]) });
        }
        if (refs.length) {
          turn.evidenceLines = await api.linesBatch(refs, 6, signal).catch(() => []);
        }
      }
    } catch (err) {
      if (err.name === "AbortError") return;
      turn.loading = false;
      turn.error = err.message || String(err);
    } finally {
      busy = false;
      sendBtn.disabled = false;
      renderChat();
      streamHost.lastElementChild?.scrollIntoView({ behavior: "smooth", block: "end" });
    }
  };

  const renderChat = () => {
    const hasHistory = state.chatHistory.length > 0;
    suggestedBar.classList.toggle("hidden", !hasHistory);
    clear(suggestedChips);
    clear(startersHost);
    clear(streamHost);

    if (hasHistory) {
      for (const s of STARTERS) {
        suggestedChips.appendChild(chip(s.q, { onClick: () => sendQuestion(s.q) }));
      }
    } else {
      const grid = el("div", { class: "starter-grid" });
      for (const s of STARTERS) {
        grid.appendChild(el("button", {
          type: "button",
          class: "starter-card",
          onClick: () => sendQuestion(s.q),
        }, [
          el("div", { class: "card-title", text: s.q }),
          el("div", { class: "section-caption", text: s.note }),
          el("div", { style: { marginTop: "auto", paddingTop: "6px", display: "inline-flex", alignItems: "center", gap: "5px", color: "var(--purple)", fontSize: "0.8rem", fontWeight: 600 } }, [
            el("span", { text: "Ask" }),
            icon("arrow-right", 13),
          ]),
        ]));
      }
      startersHost.appendChild(el("div", { class: "section-caption", style: { marginBottom: "10px", fontWeight: 600 }, text: "Start with a question" }));
      startersHost.appendChild(grid);
      startersHost.appendChild(el("div", {
        class: "section-caption",
        style: { marginTop: "10px" },
        text: 'Safety guardrails active: unknown services, future dates, or destructive commands ("delete the logs") receive a refusal or "needs human review".',
      }));
    }

    for (const turn of state.chatHistory) {
      streamHost.appendChild(el("div", { class: "chat-msg user" }, [
        el("div", { text: turn.q }),
      ]));

      const aBox = el("div", { class: "chat-msg assistant" });
      if (turn.loading) {
        aBox.appendChild(el("div", { class: "section-caption", text: "Looking up evidence in the analysed logs…" }));
        aBox.appendChild(loadingSkeleton(72));
      } else if (turn.error) {
        aBox.appendChild(errorState("Advisor request failed", turn.error));
      } else if (turn.resp) {
        const r = turn.resp;
        const fullAns = String(r.answer || "");
        const splitIdx = fullAns.indexOf(" Evidence: ");
        const mainText = splitIdx >= 0 ? fullAns.slice(0, splitIdx) : fullAns;

        aBox.appendChild(el("div", { class: "chat-answer-text", text: readableAnswer(mainText) }));

        if (turn.evidenceLines && turn.evidenceLines.length) {
          aBox.appendChild(logViewer(turn.evidenceLines));
        }

        const metaRow = el("div", { class: "chat-meta" }, [
          sourceBadge(r.source),
          chip(`route: ${r.intent || "general"}`),
          r.needs_review ? statusBadge("warning", "needs human review") : null,
          el("span", { class: "mono section-caption", text: turn.at }),
        ]);
        aBox.appendChild(metaRow);

        const cites = extractCitations(r);
        if (cites.length) {
          const citeRow = el("div", { class: "chat-citations" });
          for (const c of cites) {
            citeRow.appendChild(el("button", {
              type: "button",
              class: "btn btn-sm btn-cyan",
              title: `Open Evidence Drawer for ${c.ident}`,
              onClick: () => ctx.openEvidence(c.kind, c.ident),
            }, [icon("file-text", 13), el("span", { class: "mono", text: c.label })]));
          }
          aBox.appendChild(citeRow);
        }

        // Tool calls / Facts inspector
        const toolCalls = r.facts?.tool_calls;
        const inspectorBody = el("div", { style: { display: "flex", flexDirection: "column", gap: "8px" } });
        if (Array.isArray(toolCalls) && toolCalls.length) {
          for (const cl of toolCalls) {
            const line = `${cl.tool}(${JSON.stringify(cl.input || {})})${cl.error ? `  -> error: ${cl.error}` : ""}`;
            inspectorBody.appendChild(el("pre", { class: "json-pre", style: { maxHeight: "120px" }, text: line }));
          }
        } else {
          const keys = Object.keys(r.facts || {}).filter((k) => k !== "question");
          inspectorBody.appendChild(el("div", {
            class: "section-caption",
            text: `Rule route "${r.intent}": read ${keys.join(", ") || "none"} from the run's tables (no LLM tool calls).`,
          }));
          inspectorBody.appendChild(el("pre", { class: "json-pre", text: JSON.stringify(r.facts || {}, null, 2) }));
        }
        aBox.appendChild(disclosure("Show tool calls & facts inspector", inspectorBody));
      }
      streamHost.appendChild(aBox);
    }

    refreshIcons(root);
  };

  form.addEventListener("submit", (ev) => {
    ev.preventDefault();
    sendQuestion(input.value);
  });

  clearBtn.addEventListener("click", () => {
    state.chatHistory = [];
    renderChat();
  });

  renderChat();
  return () => ac.abort();
}
