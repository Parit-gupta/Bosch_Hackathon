"""Milestone 1 (Setup & Exploration): `python -m logpulse explore <file or folder> [--out out]`.

Writes, all from code:
  out/events.parquet    one row per log line: ts, service, host, level, message, template, ids, latency, status, RAM/CPU
  out/windows.parquet   per service x window: volume, error rate, latency p50/p95, resources, baseline flag
  out/PROFILE.md        dataset profile, baselines and early signals (3 real log lines each)
  out/charts/*.png      volume, error rate, levels, top templates, latency/resources if present
"""
from __future__ import annotations

from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

from . import store
from .settings import db_path

MAD_K = 1.4826
EVENTS_SQL = """
SELECT e.line_no, e.source_file, e.ts, e.service, e.host, e.level, e.component, e.template_id, t.template,
       e.message, e.request_id, e.instance_id,
       CASE WHEN e.session_id LIKE 'blk_%' THEN e.session_id END AS block_id,
       e.latency_ms, e.status_code, m.ram_pct, m.cpu_pct, m.disk_pct
FROM events e
LEFT JOIN templates t ON t.template_id = e.template_id
LEFT JOIN (SELECT source_file, line_no,
                  max(value) FILTER (WHERE name = 'ram_pct') AS ram_pct,
                  max(value) FILTER (WHERE name = 'vcpu_pct') AS cpu_pct,
                  max(value) FILTER (WHERE name = 'disk_pct') AS disk_pct
           FROM metrics GROUP BY 1, 2) m ON m.source_file = e.source_file AND m.line_no = e.line_no
ORDER BY e.source_file, e.line_no
"""
WINDOWS_SQL = """
SELECT service, window_start, window_end, n_logs, n_error, n_warn, error_rate, warn_rate, p50_latency_ms,
       p95_latency_ms, rate_5xx, ram_pct, disk_pct, vcpu_pct AS cpu_pct, in_baseline
FROM windows ORDER BY service, window_start
"""


def _fmt(v, nd: int = 4) -> str:
    if v is None or (isinstance(v, float) and np.isnan(v)):
        return "-"
    if isinstance(v, (int, np.integer)):
        return f"{int(v):,}"
    return f"{float(v):.{nd}g}"


def _table(df: pd.DataFrame) -> str:
    if df.empty:
        return "_none_\n"
    cols = list(df.columns)
    lines = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for _, r in df.iterrows():
        cells = [_fmt(v) if not isinstance(v, str) else v.replace("|", "\\|") for v in r.tolist()]
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines) + "\n"


def _lines_block(rows: pd.DataFrame) -> str:
    out = ["```text"]
    for r in rows.itertuples():
        text = r.message.split("\n")[0]
        if len(text) > 300:  # keep the start (time, service) and the end (the message itself)
            text = f"{text[:90]} … {text[-200:]}"
        out.append(f"{r.source_file}:{r.line_no}  {text}")
    out.append("```")
    return "\n".join(out)


# ---------------------------------------------------------------- early signals
def error_spikes(q, w: pd.DataFrame, cfg: dict, k: int = 3) -> list[dict]:
    """Top k windows by robust z-score of the error rate vs that service's baseline windows."""
    min_logs = int(cfg["detectors"]["min_logs_for_rate"])
    rows = []
    for svc, part in w.groupby("service"):
        base = part[part["in_baseline"] & (part["n_logs"] >= min_logs)]["error_rate"].dropna()
        if len(base) < 3:
            continue
        med = float(base.median())
        scale = max(MAD_K * float((base - med).abs().median()), 0.01)
        cand = part[(part["n_error"] >= 2) & (part["n_logs"] >= min_logs)]
        for _, r in cand.iterrows():
            z = (r["error_rate"] - med) / scale
            rows.append({"service": svc, "window_start": r["window_start"], "window_end": r["window_end"],
                         "n_error": int(r["n_error"]), "n_logs": int(r["n_logs"]), "error_rate": float(r["error_rate"]),
                         "baseline": med, "z": float(z),
                         "seen_in_baseline": int((base >= 0.8 * r["error_rate"]).sum())})
    rows.sort(key=lambda r: -r["z"])
    for r in rows[:k]:
        r["lines"] = q("""SELECT source_file, line_no, message FROM events
                          WHERE service = ? AND ts >= ? AND ts < ? AND level IN ('ERROR', 'FATAL')
                          ORDER BY ts, line_no LIMIT 3""",
                       [r["service"], r["window_start"].to_pydatetime(), r["window_end"].to_pydatetime()])
    return rows[:k]


def late_templates(q, k: int = 5) -> list[dict]:
    """WARN/ERROR/FATAL templates whose first appearance is in the last third of the timeline."""
    t0, t1 = q("SELECT min(ts) AS t0, max(ts) AS t1 FROM events").iloc[0]
    if pd.isna(t0):
        return []
    cut = t0 + (t1 - t0) * (2 / 3)
    df = q("""SELECT t.template_id, t.template, t.max_level, t.first_ts, t.last_ts,
                     count(*) FILTER (WHERE e.level IN ('WARN', 'ERROR', 'FATAL')) AS n_warn_error
              FROM templates t JOIN events e ON e.template_id = t.template_id
              WHERE t.max_level IN ('WARN', 'ERROR', 'FATAL') AND t.first_ts >= ?
              GROUP BY ALL HAVING n_warn_error > 0
              ORDER BY n_warn_error DESC LIMIT ?""", [cut.to_pydatetime(), k])
    out = []
    for r in df.to_dict("records"):
        r["cut"] = cut
        r["lines"] = q("""SELECT source_file, line_no, message FROM events
                          WHERE template_id = ? AND level IN ('WARN', 'ERROR', 'FATAL')
                          ORDER BY ts, line_no LIMIT 3""", [r["template_id"]])
        out.append(r)
    return out


# ---------------------------------------------------------------- charts
def _series(part: pd.DataFrame, col: str, window: pd.Timedelta) -> tuple:
    """x/y with NaN breaks across gaps longer than one window, so lines don't bridge missing time."""
    part = part.sort_values("window_start")
    xs, ys, prev = [], [], None
    for x, y in zip(part["window_start"], part[col]):
        if prev is not None and x - prev > window:
            xs.append(prev + window)
            ys.append(np.nan)
        xs.append(x)
        ys.append(y)
        prev = x
    return xs, ys


def charts(q, w: pd.DataFrame, run: pd.Series, out: Path) -> list[str]:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    out.mkdir(parents=True, exist_ok=True)
    made: list[str] = []
    window = pd.Timedelta(seconds=float(run["window_s"] or 60))
    b0, b1 = pd.to_datetime(run["baseline_start"]), pd.to_datetime(run["baseline_end"])
    top_services = w.groupby("service")["n_logs"].sum().sort_values(ascending=False).head(6).index.tolist()

    def time_chart(name: str, col: str, title: str, ylabel: str, data: pd.DataFrame, groups=None):
        groups = groups or top_services
        fig, ax = plt.subplots(figsize=(11, 4))
        drawn = False
        for svc in groups:
            part = data[data["service"] == svc].dropna(subset=[col])
            if part.empty:
                continue
            xs, ys = _series(part, col, window)
            ax.plot(xs, ys, marker=".", markersize=3, linewidth=1, label=svc)
            drawn = True
        if not drawn:
            plt.close(fig)
            return
        if pd.notna(b0) and pd.notna(b1):
            ax.axvspan(b0, b1, color="tab:green", alpha=0.08, label="baseline")
        ax.set_title(title)
        ax.set_ylabel(ylabel)
        ax.legend(fontsize=8, loc="upper left")
        fig.autofmt_xdate()
        fig.tight_layout()
        fig.savefig(out / name, dpi=110)
        plt.close(fig)
        made.append(name)

    min_logs = 5
    time_chart("volume_per_service.png", "n_logs", f"Log volume per {int(window.total_seconds())} s window",
               "lines per window", w)
    time_chart("error_rate.png", "error_rate", "Error rate (ERROR+FATAL share) per window, windows with >= 5 lines",
               "error rate", w[w["n_logs"] >= min_logs])

    lv = q("SELECT level, count(*) AS n FROM events GROUP BY 1 ORDER BY 2 DESC")
    fig, ax = plt.subplots(figsize=(6, 3.5))
    ax.bar(lv["level"].fillna("?"), lv["n"], color="tab:blue")
    ax.set_yscale("log")
    ax.set_title("Lines per level (log scale)")
    for i, n in enumerate(lv["n"]):
        ax.text(i, n, f"{n:,}", ha="center", va="bottom", fontsize=8)
    fig.tight_layout()
    fig.savefig(out / "levels.png", dpi=110)
    plt.close(fig)
    made.append("levels.png")

    tp = q("SELECT template_id, max_level, template, n FROM templates ORDER BY n DESC, template_id LIMIT 15")
    fig, ax = plt.subplots(figsize=(11, 6))
    labels = [f"{r.template_id} [{r.max_level}] {str(r.template)[:60]}" for r in tp.itertuples()][::-1]
    ax.barh(labels, tp["n"][::-1], color="tab:purple")
    ax.set_title("Top 15 templates (Drain3)")
    ax.tick_params(axis="y", labelsize=7)
    fig.tight_layout()
    fig.savefig(out / "top_templates.png", dpi=110)
    plt.close(fig)
    made.append("top_templates.png")

    if w["p95_latency_ms"].notna().any():
        lat_services = w.dropna(subset=["p95_latency_ms"])["service"].unique().tolist()
        time_chart("latency_p95.png", "p95_latency_ms", "Latency p95 per window (ms)", "ms", w, lat_services)
    for col, title in (("ram_pct", "RAM used (%)"), ("vcpu_pct", "CPU / vCPU used (%)"), ("disk_pct", "Disk used (%)")):
        if col in w and w[col].notna().any():
            svcs = w.dropna(subset=[col])["service"].unique().tolist()
            time_chart(f"{col}.png", col, f"{title} per window", "%", w, svcs)
    return made


# ---------------------------------------------------------------- profile
def write_profile(q, res: dict, w: pd.DataFrame, run: pd.Series, chart_names: list[str], cfg: dict,
                  out: Path) -> Path:
    p = res["profile"]
    n_events = p["n_events"]
    md: list[str] = [f"# Dataset profile: `{p['input']}`", "",
                     f"Generated from run `{res['run_id']}` by `python -m logpulse explore`. Every number below "
                     "comes from code.", ""]

    md += ["## Files and parsing", "",
           f"- Lines (non-blank): **{p['n_lines']:,}** · events: **{n_events:,}** · stack-trace continuation lines: "
           f"{p['n_continuation']:,} · skipped lines/files: {p['n_skipped']:,}",
           f"- Parse rate: **{100 * p['parse_rate']:.2f}%** · lines with a timestamp: {100 * p['ts_rate']:.2f}%"
           f" · levels guessed from words (no level field): {100 * p.get('n_levels_guessed', 0) / max(n_events, 1):.2f}%",
           f"- Time range: **{p['time_start']} → {p['time_end']}** ({p['span_seconds'] / 3600:.1f} h)", ""]
    files = pd.DataFrame(p["files"])[["file", "format", "lines", "events", "continuation", "skipped", "truncated",
                                      "note"]].fillna("")
    md += [_table(files), ""]
    if p["notes"]:
        md += ["Notes: " + "; ".join(p["notes"]), ""]

    svc = q("""SELECT service, count(*) AS lines,
                      round(100.0 * count(*) / sum(count(*)) OVER (), 2) AS share_pct,
                      count(*) FILTER (WHERE level IN ('ERROR', 'FATAL')) AS errors,
                      round(100.0 * count(*) FILTER (WHERE level IN ('ERROR', 'FATAL')) / count(*), 3) AS error_rate_pct,
                      count(*) FILTER (WHERE level = 'WARN') AS warnings
               FROM events GROUP BY 1 ORDER BY 2 DESC""")
    md += ["## Services", "", _table(svc)]
    lv = q("""SELECT level, count(*) AS lines, round(100.0 * count(*) / sum(count(*)) OVER (), 2) AS share_pct
              FROM events GROUP BY 1 ORDER BY 2 DESC""")
    md += ["## Levels", "", _table(lv)]

    top = q("SELECT template_id, n AS lines, max_level, template FROM templates ORDER BY n DESC, template_id LIMIT 15")
    md += [f"## Top 15 templates (of {p['n_templates']:,}; Drain3, masking on, sim_th 0.7, depth 5)", "",
           _table(top)]
    def by_level(levels: tuple, label: str, k: int):
        marks = ", ".join(f"'{lv}'" for lv in levels)
        return q(f"""SELECT e.template_id, count(*) AS {label}, any_value(t.template) AS template
                     FROM events e JOIN templates t ON t.template_id = e.template_id
                     WHERE e.level IN ({marks}) GROUP BY 1 ORDER BY 2 DESC, 1 LIMIT {k}""")

    md += ["## Top ERROR/WARN templates", "", "ERROR and FATAL lines:", "",
           _table(by_level(("ERROR", "FATAL"), "error_lines", 10)), "", "WARN lines:", "",
           _table(by_level(("WARN",), "warn_lines", 5))]

    ke = p["key_events"]
    md += ["## Key events", "",
           "| event | lines | how it is counted |", "|---|---|---|",
           f"| errors | {ke['errors']:,} | level ERROR or FATAL ({ke.get('errors_from_words', 0):,} of them guessed "
           "from words: these never vote in detection) |",
           f"| warnings | {ke['warnings']:,} | level WARN |",
           f"| restarts | {ke['restarts']:,} | restart / reboot / starting up / shutting down in the line |",
           f"| timeouts | {ke['timeouts']:,} | timeout / timed out in the line |",
           f"| slow requests | {ke['slow_requests']:,} | latency ≥ 3 × the median latency |",
           f"| connection refused | {ke['conn_refused']:,} | connection refused / reset / unreachable |",
           f"| out of memory | {ke['oom']:,} | out of memory / OOM |",
           f"| disk errors | {ke['disk']:,} | no space left / disk full / I/O error |", ""]

    md += [f"## Baselines per service (window {int(run['window_s'])} s, {len(w):,} service-windows)", "",
           f"Window size is picked from the time span (about 150–400 windows, 10 s – 1 h; with long gaps, from the "
           f"time that has logs). Baseline = the quietest contiguous 35 % of the timeline: "
           f"**{run['baseline_start']} → {run['baseline_end']}**. Values are medians over baseline windows.", ""]
    base = w[w["in_baseline"]]

    def med(s: pd.Series) -> float:
        s = s.dropna()
        return float(s.median()) if len(s) else np.nan

    rows = []
    for s, part in base.groupby("service"):
        rows.append({"service": s, "baseline windows": len(part), "volume / window": med(part["n_logs"]),
                     "error rate": med(part["error_rate"]), "latency p50 ms": med(part["p50_latency_ms"]),
                     "latency p95 ms": med(part["p95_latency_ms"]), "RAM %": med(part["ram_pct"]),
                     "CPU %": med(part["vcpu_pct"]), "disk %": med(part["disk_pct"])})
    bt = pd.DataFrame(rows)
    if not bt.empty:
        bt = bt.loc[:, [c for c in bt.columns if c in ("service", "baseline windows") or bt[c].notna().any()]]
    md += [_table(bt), ""]
    over = [c for c in ("ram_pct", "vcpu_pct", "disk_pct") if c in w and (w[c] > 100).any()]
    if over:
        md += [f"Note: {', '.join(over)} goes above 100 % because the logs report more used than physical "
               "capacity (e.g. OpenStack's `used_disk` > `phys_disk` when storage is overcommitted).", ""]

    md += ["## Charts", ""] + [f"![{c}](charts/{c})" for c in chart_names] + [""]

    md += ["## Early signals", "", "### Top 3 error spikes (robust z-score of the window error rate vs the "
           "service's baseline median/MAD)", ""]
    spikes = error_spikes(q, w, cfg)
    if not spikes:
        md += ["No window had 2 or more ERROR/FATAL lines among at least 5 lines, so there is no error spike.", ""]
    for i, s in enumerate(spikes, 1):
        md += [f"**{i}. {s['service']}, {s['window_start']} → {s['window_end']}**: {s['n_error']} errors in "
               f"{s['n_logs']:,} lines (error rate {s['error_rate']:.4f} vs baseline {s['baseline']:.4f}, "
               f"z {s['z']:.1f}). Similar error rates in {s['seen_in_baseline']} baseline window(s)"
               + (" — a recurring pattern, not new." if s["seen_in_baseline"] else " — not seen in the baseline."),
               "", _lines_block(s["lines"]), ""]
    late = late_templates(q)
    cut = late[0]["cut"] if late else None
    md += ["### WARN/ERROR templates that appear only late in the timeline", "",
           ("First seen in the last third of the timeline (after " + str(cut) + ")." if cut is not None else
            "No WARN/ERROR template first appears in the last third of the timeline."), ""]
    for r in late:
        md += [f"- **{r['template_id']}** [{r['max_level']}] `{str(r['template'])[:160]}`: {r['n_warn_error']:,} "
               f"WARN/ERROR lines, first {r['first_ts']}, last {r['last_ts']}", "", _lines_block(r["lines"]), ""]

    path = out / "PROFILE.md"
    path.write_text("\n".join(md), encoding="utf-8")
    return path


def _copy(db: Path, sql: str, dest: Path) -> None:
    con = duckdb.connect(str(db), read_only=True)
    try:
        con.execute(f"COPY ({sql}) TO '{dest.as_posix()}' (FORMAT PARQUET)")
    finally:
        con.close()


def run(input_path: str | Path, out_dir: str | Path = "out", db: str | Path | None = None,
        window_s: float | None = None) -> dict:
    from .agents.graph import run_pipeline
    from .settings import load_settings

    res = run_pipeline(input_path, db=db, window_s=window_s)
    dbp = Path(db) if db else db_path()
    q = lambda sql, params=None: store.read_df(sql, params, dbp)  # noqa: E731
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    _copy(dbp, EVENTS_SQL, out / "events.parquet")
    _copy(dbp, WINDOWS_SQL, out / "windows.parquet")
    w = q("SELECT * FROM windows")
    run_row = q("SELECT * FROM runs").iloc[0]
    names = charts(q, w, run_row, out / "charts") if not w.empty else []
    prof = write_profile(q, res, w, run_row, names, load_settings(), out)
    return {"run": res, "profile_md": str(prof), "charts": names,
            "parquet": [str(out / "events.parquet"), str(out / "windows.parquet")]}
