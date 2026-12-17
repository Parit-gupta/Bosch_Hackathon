/**
 * Hash router for LogPulse.
 * Loads static HTML templates from ./pages/<route>.html, mounts the corresponding
 * ES6 page module, and cleanly runs unmount() + chart disposal on route change.
 */
import { disposeAllCharts } from "./charts.js";
import { clear, errorState, loadingSkeleton, refreshIcons } from "./components.js";

export const ROUTES = {
  overview: { title: "Overview", template: "./pages/overview.html", loader: () => import("./pages/overview.js") },
  explore: { title: "Explore", template: "./pages/explore.html", loader: () => import("./pages/explore.js") },
  anomalies: { title: "Anomalies", template: "./pages/anomalies.html", loader: () => import("./pages/anomalies.js") },
  incidents: { title: "Incidents", template: "./pages/incidents.html", loader: () => import("./pages/incidents.js") },
  predictions: { title: "Predictions", template: "./pages/predictions.html", loader: () => import("./pages/predictions.js") },
  ask: { title: "Ask LogPulse", template: "./pages/ask.html", loader: () => import("./pages/ask.js") },
  agents: { title: "Agents", template: "./pages/agents.html", loader: () => import("./pages/agents.js") },
  validation: { title: "Validation", template: "./pages/validation.html", loader: () => import("./pages/validation.js") },
  live: { title: "Live Stream", template: "./pages/live.html", loader: () => import("./pages/live.js") },
};

const _tplCache = new Map();

export class Router {
  constructor(canvasEl, getContext) {
    this.canvas = canvasEl;
    this.getContext = getContext;
    this.currentRoute = null;
    this.unmountCurrent = null;
    this.navToken = 0;

    window.addEventListener("hashchange", () => this.renderCurrent());
  }

  getRouteFromHash() {
    const raw = (window.location.hash || "#/overview").replace(/^#\/?/, "").split("?")[0].trim().toLowerCase();
    return ROUTES[raw] ? raw : "overview";
  }

  navigate(route) {
    const target = ROUTES[route] ? route : "overview";
    if (window.location.hash === `#/${target}`) {
      this.renderCurrent();
    } else {
      window.location.hash = `#/${target}`;
    }
  }

  updateActiveNav(route) {
    document.querySelectorAll(".nav-item[data-route]").forEach((link) => {
      const isMatch = link.dataset.route === route;
      link.classList.toggle("active", isMatch);
      if (isMatch) link.setAttribute("aria-current", "page");
      else link.removeAttribute("aria-current");
    });
    document.title = `${ROUTES[route]?.title ? ROUTES[route].title + " · " : ""}LogPulse`;
    document.body.classList.remove("mobile-nav-open");
  }

  async loadTemplate(route) {
    if (_tplCache.has(route)) return _tplCache.get(route);
    const res = await fetch(ROUTES[route].template);
    if (!res.ok) throw new Error(`Failed to load template for ${route}`);
    const html = await res.text();
    _tplCache.set(route, html);
    return html;
  }

  async renderCurrent({ soft = false } = {}) {
    const route = this.getRouteFromHash();
    const token = ++this.navToken;
    this.updateActiveNav(route);

    if (this.unmountCurrent) {
      try {
        this.unmountCurrent();
      } catch (e) {
        console.warn("Page unmount error:", e);
      }
      this.unmountCurrent = null;
    }
    disposeAllCharts();

    if (soft) {
      this.canvas.classList.add("is-loading");
    } else {
      clear(this.canvas);
      this.canvas.appendChild(loadingSkeleton(200));
    }

    try {
      const [tplHtml, mod] = await Promise.all([
        this.loadTemplate(route),
        ROUTES[route].loader(),
      ]);
      if (token !== this.navToken) return;

      const parsed = new DOMParser().parseFromString(tplHtml, "text/html");
      clear(this.canvas);
      while (parsed.body.firstChild) {
        this.canvas.appendChild(document.adoptNode(parsed.body.firstChild));
      }
      this.currentRoute = route;
      this.canvas.classList.remove("is-loading");

      const ctx = this.getContext();
      const cleanup = await mod.mount(this.canvas, ctx);
      if (token !== this.navToken) {
        if (typeof cleanup === "function") cleanup();
        return;
      }
      this.unmountCurrent = typeof cleanup === "function" ? cleanup : null;
      refreshIcons(this.canvas);
    } catch (err) {
      if (token !== this.navToken) return;
      this.canvas.classList.remove("is-loading");
      clear(this.canvas);
      this.canvas.appendChild(errorState(`Page "${route}" hit an error`, err.message || String(err)));
      refreshIcons(this.canvas);
    }
  }
}
