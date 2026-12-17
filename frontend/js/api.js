/**
 * LogPulse FastAPI Fetch Client.
 * Talks exclusively to the real FastAPI backend (zero fake production data).
 */

const API_BASE = (() => {
  const meta = document.querySelector('meta[name="logpulse-api-base"]');
  if (meta?.content) return meta.content.replace(/\/+$/, "");
  return "";
})();

export function getApiToken() {
  return localStorage.getItem("logpulse_api_token") || "";
}

export function setApiToken(token) {
  if (token) localStorage.setItem("logpulse_api_token", token);
  else localStorage.removeItem("logpulse_api_token");
}

function buildUrl(path, params) {
  const url = new URL(API_BASE + path, window.location.origin);
  if (params) {
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== "") {
        url.searchParams.set(k, String(v));
      }
    });
  }
  return url.toString();
}

async function request(method, path, { params, body, rawText, signal, withHeaders = false } = {}) {
  const headers = {};
  const token = getApiToken();
  if (token) headers["X-API-Key"] = token;

  let payload;
  if (rawText !== undefined) {
    headers["Content-Type"] = "text/plain; charset=utf-8";
    payload = rawText;
  } else if (body !== undefined) {
    headers["Content-Type"] = "application/json";
    payload = JSON.stringify(body);
  }

  const res = await fetch(buildUrl(path, params), {
    method,
    headers,
    body: payload,
    signal,
  });

  const ct = res.headers.get("content-type") || "";
  const data = ct.includes("application/json")
    ? await res.json().catch(() => null)
    : await res.text().catch(() => "");

  if (!res.ok) {
    const detail = (data && typeof data === "object" && (data.detail || data.error)) || res.statusText || `HTTP ${res.status}`;
    const err = new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
    err.status = res.status;
    err.data = data;
    throw err;
  }

  if (withHeaders) {
    return {
      data,
      total: Number(res.headers.get("X-Total-Count") ?? (Array.isArray(data) ? data.length : 0)),
      headers: res.headers,
    };
  }
  return data;
}

export const api = {
  // Health & Meta
  health: (signal) => request("GET", "/api/health", { signal }),
  meta: (signal) => request("GET", "/api/meta", { signal }),
  run: (signal) => request("GET", "/api/run", { signal }),
  profile: (signal) => request("GET", "/api/profile", { signal }),
  status: (signal) => request("GET", "/api/status", { signal }),

  // Core analytics data
  windows: ({ service, limit = 5000, signal } = {}) =>
    request("GET", "/api/windows", { params: { service, limit }, signal }),

  windowScores: ({ service, limit = 5000, signal } = {}) =>
    request("GET", "/api/window-scores", { params: { service, limit }, signal }),

  templates: ({ limit = 500, offset = 0, signal } = {}) =>
    request("GET", "/api/templates", { params: { limit, offset }, signal, withHeaders: true }),

  anomalies: ({ limit = 5000, offset = 0, service, includeNormal = true, signal } = {}) =>
    request("GET", "/api/anomalies", {
      params: { limit, offset, service, include_normal: includeNormal },
      signal,
      withHeaders: true,
    }),

  anomalyDetail: (id, signal) =>
    request("GET", `/api/anomalies/${encodeURIComponent(id)}`, { signal }),

  incidents: ({ limit = 200, signal } = {}) =>
    request("GET", "/api/incidents", { params: { limit }, signal }),

  incidentDetail: (id, signal) =>
    request("GET", `/api/incidents/${encodeURIComponent(id)}`, { signal }),

  predictions: ({ limit = 200, signal } = {}) =>
    request("GET", "/api/predictions", { params: { limit }, signal }),

  trace: ({ runId, signal } = {}) =>
    request("GET", "/api/trace", { params: { run_id: runId }, signal }),

  // Explore & Evidence helpers
  levelVolume: ({ windowS, signal } = {}) =>
    request("GET", "/api/explore/level-volume", { params: { window_s: windowS }, signal }),

  templateSeries: (signal) =>
    request("GET", "/api/explore/template-series", { signal }),

  linesByTemplate: (templateId, limit = 5, signal) =>
    request("GET", "/api/lines", { params: { template_id: templateId, limit }, signal }),

  contextLines: (file, line, around = 5, signal) =>
    request("GET", "/api/lines", { params: { file, line, around }, signal }),

  linesBatch: (refs, limit = 12, signal) =>
    request("POST", "/api/lines/batch", { body: { refs, limit }, signal }),

  evidenceDiff: ({ t0, t1, service, top = 8, signal } = {}) =>
    request("GET", "/api/evidence/diff", { params: { t0, t1, service, top }, signal }),

  // Pipeline runner
  runPipeline: (path, workers = null) =>
    request("POST", "/api/pipeline/run", {
      body: workers ? { path, workers: Number(workers) } : { path },
    }),

  pipelineJob: (jobId, signal) =>
    request("GET", `/api/pipeline/jobs/${encodeURIComponent(jobId)}`, { signal }),

  // Ask Advisor
  ask: (question, signal) =>
    request("POST", "/api/ask", { body: { question }, signal }),

  // Human-in-the-loop Approvals
  approvals: (runId, signal) =>
    request("GET", "/api/approvals", { params: { run_id: runId }, signal }),

  saveApproval: ({ runId, predictionId, action, decision }) =>
    request("POST", "/api/approvals", {
      body: { run_id: runId, prediction_id: predictionId, action, decision },
    }),

  // Validation
  validation: (signal) =>
    request("GET", "/api/validation", { signal }),

  runEval: () =>
    request("POST", "/api/validation/eval", { body: {} }),

  // Live ingestion
  postLogs: ({ source, lines, events }) =>
    request("POST", "/api/logs", { body: { source, lines, events } }),

  postRawLogs: (source, text) =>
    request("POST", `/api/logs/${encodeURIComponent(source)}`, { rawText: text }),

  analyzeNow: () =>
    request("POST", "/api/analyze", { body: {} }),
};
