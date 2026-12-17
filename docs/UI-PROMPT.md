# UI-PROMPT.md: LogPulse dashboard redesign (prompt for Claude Code)

**Claude Code: read `CLAUDE.md` first, then this whole file, then do the work in §10 in order.** This file replaces the UI details in `CLAUDE.md` §7. It changes **only the frontend**: no detector, agent or data-model changes. Every number on screen must come from the existing tables/artifacts (DuckDB, `findings.json`, run traces), never from an LLM.

**Time box: 3 hours.** The demo path must keep working after every commit (`CLAUDE.md` §12). Commit after each page: `ui: <page> redesigned`.

---

## 0. First, inspect, don't rewrite
1. Find the current UI (Streamlit `app/dashboard.py`, or a React/Next app). **Keep that stack.** Use Track A (§8) for Streamlit and Track B (§9) for React. Do not switch frameworks the night before the final demo.
2. List the data each page needs and where it already lives. If a field is missing, show an empty state ("not computed yet"); don't fake it.
3. Then build page by page in the order of §10.

---

## 1. Design direction: "evidence-first ops console"
- **Who uses it:** an on-call engineer in a hurry, and judges watching a projector. In 5 seconds they must see: *is anything wrong, where, how bad, how soon, and why.*
- **Principle 1, evidence everywhere:** every anomaly, incident, prediction and Advisor answer links to the exact log lines (line numbers) and metric window behind it. One click opens the **Evidence drawer** (§5).
- **Principle 2, status is never color alone:** always icon + label + color.
- **Principle 3, calm by default:** a dark neutral surface and thin marks. Color is reserved for things that need attention. No gradients, glow, 3D or emoji.
- **Principle 4, honest states:** show "needs human review", "LLM offline: rules fallback", "low confidence" and "not verified" plainly.
- **Dark-first** (ops rooms, projectors), with a working light theme toggle.

### What we borrow, and from whom (researched 7 Dec 2026)
| Pattern | Source | Where we use it |
|---|---|---|
| **Log patterns list:** templates with `<*>` placeholders, a volume graph per pattern, expand to see matching lines, include/exclude filter | Grafana Logs Drilldown, Patterns tab | Explore page, Patterns table |
| **Anomaly swim lanes** (rows = entity, columns = time buckets, cell shade = anomaly score), plus an **actual line with a shaded expected-bounds band** and an anomalies table with *typical vs actual* | Elastic ML Anomaly Explorer / Single Metric Viewer | Anomalies page |
| **Forecast line with a widening bounds band** | Elastic ML forecast | Predictions page |
| **Baseline vs selection comparison**, each field's distribution side by side for the anomalous window vs the rest | Honeycomb BubbleUp | Evidence drawer, "What's different" tab |
| **Root cause → Critical failure → Impact** three-part story | Datadog Watchdog RCA | Incident page header strip |
| **Problem card:** status, duration, blast radius (affected entities), ranked root-cause contributors | Dynatrace Problems | Incident list + header |
| **Incident fact cards** (cause, start, duration) + a **curated event timeline** | Better Stack, incident.io | Incident page |
| **"Root cause, evidence, next steps"** within minutes; a hypothesis is tested, not asserted | incident.io AI SRE | Advisor answers, incident summary |

---

## 2. Information architecture (left sidebar, in demo order)
Global **top bar**: dataset/run selector · time-range presets (All, Last 1 h, Last 15 min, Custom) · **Run pipeline** button · LLM status pill (`LLM online` / `Rules fallback`) · theme toggle · **Projector mode** toggle (base font 18 px, hides secondary panels).
**Filters sit in one row above the content and scope everything below them**, so all numbers on a page agree. Changing the time range keeps the previous render at reduced opacity while it reloads (no layout jump).

| # | Page | Slide it proves | Contents |
|---|---|---|---|
| 1 | **Overview** | Day 2 dashboard (events, risk, actions) | KPI row · service health grid · "Top risks now" · anomaly timeline strip |
| 2 | **Explore** | Day 1 Milestone 1 | dataset profile · volume-by-level histogram · Patterns table · key events |
| 3 | **Anomalies** | Day 1 Milestone 2 | swim lanes · metric with baseline band · anomalies table · Evidence drawer |
| 4 | **Incidents** | Day 2 correlation + RCA (stretch: evidence graph) | incident list · RCA strip · evidence graph · timeline |
| 5 | **Predictions** | Day 2 prediction + recommendations | risk cards · forecast chart · why · what next (approve) |
| 6 | **Ask LogPulse** | Day 2 Advisor (NL query) | chat with cited evidence |
| 7 | **Agents** | multi-agent requirement | live pipeline of the agents with status, timing, LLM calls |
| 8 | **Validation** | known failure scenario | precision/recall/F1, lead time, S1–S5 results |

---

## 3. Page specs

### 3.1 Overview
- **KPI row** (stat tiles: label, big number, delta vs baseline, sparkline): Lines analysed · Services · Anomalies (split critical/major/minor) · Active incidents · Highest risk (service + level + ETA range). Large numbers use the system sans font; the delta text is green only when the change is good.
- **Service health grid:** one tile per service: name, status badge (icon + label), error-rate sparkline over the selected range, latency p95 if available, and the count of open anomalies. Sort by severity, then name. Click → Anomalies filtered to that service.
- **Top risks now:** up to 3 prediction cards (risk badge, ETA range, one-line why, first recommended action). Click → Predictions.
- **Anomaly timeline strip:** a thin full-width log-volume chart with anomaly markers (status icon at the time). Dragging on it sets the global time range (brush).

### 3.2 Explore (Milestone 1)
- **Dataset profile card:** files, detected format per file, parse rate (with a bar), malformed lines, time range and span, services, hosts. Show the BGL label column as "evaluation only" if present.
- **Volume by level:** stacked bars per time window (INFO / WARN / ERROR / FATAL as categorical slots 1–4 in fixed order). Legend + crosshair tooltip with every level at that time.
- **Patterns table** (Grafana-style): template text in monospace with `<*>` highlighted · level badge · count · % of lines · **sparkline of volume over time** · first seen · last seen · a `NEW` chip if first seen in the last 40 % of the timeline. Search box, and sorting by count / newest / errors first. Expanding a row shows 5 matching raw lines with line numbers.
- **Key events:** counts and sparklines for errors, warnings, restarts, timeouts, slow requests, resource and connection events; each opens the matching patterns.

### 3.3 Anomalies (Milestone 2)
- **Swim lanes:** rows = services, columns = time windows. Cell shade = max anomaly score (0–100), using a **single-hue sequential ramp** (§6, darker = more anomalous), with a scale legend. Hover shows service, window, score, severity label and detectors fired. Click a cell → selects that anomaly.
- **Metric with baseline band** (for the selected service): actual line (2 px) + shaded expected band (baseline median ± k·MAD) + anomaly markers (status icon + color). Metric switcher: error rate / volume / latency p95 / RAM %. One y-axis only.
- **Anomalies table:** ID · time window · service · severity badge · score · detectors (chips: `z-score`, `new template`, `PCA`, `IForest`, `sequence`) · **typical vs actual** · normal-spike verdict (`normal spike` / `real anomaly`, with the reason) · evidence count. Row click → Evidence drawer.

### 3.4 Incidents (Day 2)
- **Incident list** (left): cards with title, status, severity badge, start, duration, blast radius ("3 services, 12 anomalies").
- **Incident detail** (right):
  - **RCA strip:** `Root cause` (component + first anomaly + confidence) → `Critical failure` (where it first hurt: error/latency jump) → `Impact` (downstream services). Each box links to evidence.
  - **Evidence graph** (stretch goal): nodes = services (rounded rectangles, status ring), anomalies (small circles) and log evidence (document icon); edges = shared request/instance/block id or time order, labelled with the key. Root-cause node highlighted with a 2 px ring + "root cause" label. Left-to-right layout in time order.
  - **Timeline:** vertical, newest at the bottom; each item has time, agent that produced it (Log Analysis / Correlation / Prediction), one-line summary, evidence link.
  - **Summary:** "Root cause · Evidence · Next steps" in 3 short blocks (LLM prose, validator-checked; show `rules fallback` if used).

### 3.5 Predictions (Day 2)
- **Risk cards per service:** risk badge (Low/Medium/High), risk score 0–100 as a horizontal meter, **ETA range** ("15–25 min to threshold"), or "no trend" when there isn't one.
- **Forecast chart:** actual (solid 2 px) + forecast (dashed 2 px) + widening confidence band + threshold line labelled "failure threshold". One metric per chart; use small multiples if several.
- **Why:** top 3 drivers with observed vs baseline values ("error rate 4.2 % vs 0.3 % baseline", "used_ram 91 %, +18 % in 10 min", "new template `<*> timed out`").
- **What next:** actions from the playbook as rows: action · confidence · expected impact · expected recovery time · **Approve** / **Dismiss** buttons. Approve only records the human decision with a timestamp; it never executes anything. Label it "recommendation, human approval required".

### 3.6 Ask LogPulse (Advisor)
- Chat with **suggested prompt chips**: "Why is nova-compute at risk?", "What should I do now?", "What changed before the spike?", "What's with your logs?".
- Answers render **citation chips** inline (`A-0003`, `I-001`, `L-1234`). Clicking one opens the Evidence drawer. Under each answer: a `grounded ✓` badge (validator passed) or `rules fallback`, plus a "show tool calls" expander listing the queries the agent ran.
- Trap questions (unknown service, future date, destructive asks) get a polite refusal or "needs human review".

### 3.7 Agents
- Horizontal pipeline of the agents (Ingest → Log Analysis → Correlation → Prediction → Advisor). Each node shows status (pending / running / done / failed, as icon + label), duration, LLM calls and tokens, rows in → rows out, and a "view output" link.
- During **Run pipeline**, nodes update live (Streamlit: `st.status`; React: polling or SSE). This is the screen that shows judges the multi-agent workflow.

### 3.8 Validation
- Stat tiles: precision, recall, F1, false alarms per hour, **lead time** on the known failure ("warned 18 min before failure").
- Confusion matrix (4 labelled cells, counts + %), and a S1–S5 scenario checklist (pass/fail with icon + label and a link to the run).

---

## 4. Components (build once, reuse)
- **Stat tile:** label (secondary ink, 13 px) · value (28–36 px, primary ink) · delta (`▲ 4.1 pts vs baseline`, success or critical ink plus arrow) · optional 2 px sparkline.
- **Status badge:** pill with icon + label + status color. A **fixed mapping** applies everywhere (§6).
- **Severity chip / detector chip:** small neutral pills; severity uses status colors, detectors stay neutral.
- **Log line viewer:** monospace, line-number gutter, level as text tag, template variables highlighted (subtle background), copy button, "show 5 lines of context" toggle. Wrap long lines with a soft indent; never truncate silently.
- **Evidence drawer** (right side panel, 480 px). Tabs:
  - *Signals:* metric, observed, baseline, z-score;
  - *Log lines:* the viewer;
  - *What's different:* BubbleUp-style paired bars per field (template, host, level), baseline (slot 1) vs anomaly window (slot 2), sorted by biggest difference;
  - *Raw JSON*.
- **Empty / loading / error states:**
  - empty: "No anomalies in this range. The baseline looks normal.";
  - loading: keep the previous render at 50 % opacity;
  - error: "LLM offline, showing rules-based text" (warning badge).
- **Tables:** sticky header, tabular numbers for numeric columns, right-aligned numbers, zebra striping off, row hover wash, 40 px row height (48 px in projector mode).

---

## 5. Microcopy rules
Plain language, numbers with units, times in local time plus relative ("10:42:07, 6 min before failure"). No jargon without a tooltip ("p95 latency: 95 % of requests were faster than this"). Use "needs human review", never "unknown". Put the number first, then the explanation.

---

## 6. Visual tokens (validated, colorblind-safe palette)
Define them once as CSS variables (React) or a theme module + `.streamlit/config.toml` (Streamlit), and reference them by role.

| Role | Dark (default) | Light |
|---|---|---|
| Page background | `#0b0b0b` | `#f9f9f9` |
| Card / chart surface | `#191919` | `#ffffff` |
| Primary ink | `#efefef` | `#191919` |
| Secondary ink (axes, legends, labels) | `#9c9c9c` | `#666666` |
| Gridline (hairline) | `#303030` | `#e7e7e7` |
| Axis / baseline | `#474747` | `#c2c2c2` |
| Border (hairline) | `rgba(255,255,255,0.10)` | `rgba(11,11,11,0.10)` |
| Accent (links, primary button, focus ring) | `#338ced` | `#257de0` |
| Delta good text | `#53c556` | `#006c10` |

**Categorical slots, in fixed order, never cycled:**

| | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 |
|---|---|---|---|---|---|---|---|---|
| Dark | `#338ced` | `#e76624` | `#00a888` | `#d28e05` | `#e24d8b` | `#0aac23` | `#9887ef` | `#eb6263` |
| Light | `#257de0` | `#f47230` | `#00b894` | `#f2a600` | `#ee7fac` | `#008a17` | `#6a4ce2` | `#ec4647` |

- **Color follows the entity:** give each service a slot by its order in the dataset profile and keep it on every page. A filter must never repaint the remaining services. More than 8 series fold into "Other". Scatter/bubble charts use at most 3 series.

**Status palette (reserved, never used for series), always paired with icon + label:**
| Status role | Hex | Used for |
|---|---|---|
| good | `#0aac23` | Healthy · Low risk · check icon |
| warning | `#fbb315` | Watch · Medium risk · minor anomaly · triangle icon (text on it: `#0b0b0b`) |
| serious | `#f18a59` | Degraded · major anomaly · up-trend icon |
| critical | `#dc3c3d` | Critical · High risk · critical anomaly · failure predicted · octagon icon |
Service health = the worst of (risk level, open anomaly severity).

**Sequential ramp (anomaly score, swim lanes), one hue, light → dark:** `#cce3fd` `#9dc8f7` `#6aabf1` `#338ced` `#2370cd` `#1757ac` `#0e3d7e`. On the dark theme, start the ramp at `#1757ac` for low scores and go **lighter** for higher scores (so "more anomalous" means more contrast on dark), with a labelled scale legend.

**Type:** UI `system-ui, -apple-system, "Segoe UI", sans-serif`. Logs and templates `ui-monospace, "JetBrains Mono", Consolas, monospace`. Sizes 12 / 13 / 14 / 16 / 20 / 28 / 36. Tabular numbers only in tables and axes.
**Spacing** 4 / 8 / 12 / 16 / 24 / 32 · **Radius** 8 (cards), 6 (inputs), 999 (pills) · **Shadows** none on dark (use borders), subtle on light.
**Icons:** Lucide (React) or Streamlit Material icons (`:material/warning:` etc.). Never emoji.

### Chart rules (non-negotiable)
- **One y-axis per chart; never dual axes.** Two measures means two charts or small multiples.
- Lines 2 px; bars thin, 4 px rounded data-end, 2 px gap between adjacent bars and stacked segments; markers ≥ 8 px.
- Recessive grid (hairline), no chart borders, no 3D, no pie charts with more than 3 slices.
- **Legend whenever there are ≥ 2 series; direct labels for ≤ 4**; never a number on every point.
- Hover: crosshair tooltip on line/area (lists every series at that time, value first); per-mark tooltip on bars and heat cells; hit areas larger than the marks.
- Every chart has a "table view" toggle (accessibility + judges asking for exact numbers).
- Values and labels use text inks, never the series color.

---

## 7. Accessibility and demo polish
- Status never by color alone; WCAG AA contrast for text; keyboard focus visible (2 px accent ring); `prefers-reduced-motion` respected.
- **Demo mode** button (Overview): loads the known failure scenario and highlights the next click in the demo path (Overview → top anomaly → incident → prediction → Ask). Keyboard: `g o / g a / g i / g p / g q` to jump between pages.
- **Projector mode:** 18 px base font, 48 px rows, hides the secondary panels.
- The first paint must be under 2 s on the demo dataset (cache data loads).

---

## 8. Track A: Streamlit implementation (if the current UI is Streamlit)
- `st.set_page_config(layout="wide", page_title="LogPulse", page_icon=":material/monitoring:")`, plus `st.navigation` with one file per page under `app/pages/`.
- `.streamlit/config.toml`:
  ```toml
  [theme]
  base = "dark"
  primaryColor = "#338ced"
  backgroundColor = "#0b0b0b"
  secondaryBackgroundColor = "#191919"
  textColor = "#efefef"
  font = "sans serif"
  ```
- One `app/theme.py` with the §6 tokens, a Plotly template (`paper_bgcolor`/`plot_bgcolor` `#191919`, grid `#303030`, font `#efefef`/`#9c9c9c`, `colorway` = dark categorical slots, `hovermode="x unified"` for lines), and a light variant.
- Small CSS via `st.markdown(..., unsafe_allow_html=True)`: card class, stat tile, status badge pills, monospace log viewer. Escape all log text (`html.escape`) before inserting it into HTML.
- Patterns table: `st.dataframe` with `column_config.LineChartColumn` (sparklines), `ProgressColumn` (share / score) and `TextColumn`; `on_select="rerun"` for row selection.
- Evidence drawer: `st.dialog` (or a right `st.columns` panel). Chat: `st.chat_message` + `st.chat_input`. Live agents: `st.status` + `st.empty` containers. Graphs: `streamlit-flow-component` (a React Flow wrapper) for the evidence graph and the agent pipeline.
- Cache loads with `st.cache_data` keyed on run id. No business logic in the UI files: call existing functions or read DuckDB.

## 9. Track B: React implementation (only if the UI is already React/Next)
Next.js App Router + Tailwind + shadcn/ui (Card, Badge, Table, Tabs, Sheet for the drawer, Command for search) + Recharts via shadcn charts (or Tremor components) + `@xyflow/react` for graphs + TanStack Table. Backend: FastAPI JSON endpoints `/profile`, `/windows`, `/anomalies`, `/incidents`, `/predictions`, `/ask`, `/trace`. Tokens as CSS variables with `data-theme` toggle. Insert log text with React text nodes only (no `dangerouslySetInnerHTML`).

---

## 10. Build order and acceptance
1. Theme tokens + layout shell (sidebar, top bar, filters row, theme + projector toggles). **(30 min)**
2. Overview (KPI row, health grid, top risks, timeline strip). **(30 min)**
3. Anomalies (swim lanes, baseline-band chart, table) + Evidence drawer. **(45 min)**
4. Explore (profile, volume by level, Patterns table). **(25 min)**
5. Incidents (list, RCA strip, timeline; graph only if time allows). **(30 min)**
6. Predictions (risk cards, forecast, why, what next + approve). **(25 min)**
7. Ask (chat, chips, citation chips, grounded badge) + Agents page. **(25 min)**
8. Validation page + polish (empty/error states, projector mode, demo mode). **(20 min)**

**Done means:**
- [ ] Every page renders on the demo dataset with no errors in the console/terminal.
- [ ] Every anomaly, incident, prediction and answer opens real log lines in the Evidence drawer.
- [ ] No dual axes; legends present for ≥ 2 series; status = icon + label + color everywhere.
- [ ] Service colors stay the same on every page and after filtering.
- [ ] Works in dark and light; projector mode readable from the back of a room.
- [ ] LLM switched off → the whole UI still works, showing "rules fallback" badges.
- [ ] Screenshots of each page saved to `artifacts/ui/` for the pitch deck, and `CLAUDE.md` §0 updated.

**Avoid:** rainbow colormaps, a hue per bar, neon/glow/gradients, emoji icons, dual axes, walls of text, cramped tables, numbers that don't come from the tables, and silently truncated log lines.
