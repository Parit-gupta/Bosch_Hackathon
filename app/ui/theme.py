"""Visual tokens (docs/UI-PROMPT.md §6): one place for colours, type, the Plotly template and the page CSS.

The categorical palette is the validated colour-blind-safe reference palette (both modes checked with the dataviz
validator); status colours are reserved for state and always ship with an icon and a label.
"""
from __future__ import annotations

import plotly.graph_objects as go
import streamlit as st

DARK = {
    "mode": "dark", "bg": "#0b0b0b", "surface": "#191919", "ink": "#efefef", "ink2": "#9c9c9c", "grid": "#303030",
    "axis": "#474747", "border": "rgba(255,255,255,0.10)", "accent": "#338ced", "good_text": "#53c556",
    "bad_text": "#eb6263", "wash": "rgba(255,255,255,0.04)",
    "series": ["#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23", "#9887ef", "#eb6263"],
    # sequential, low -> high anomaly score; on dark, more anomalous = lighter (more contrast)
    "ramp": ["#1757ac", "#2370cd", "#338ced", "#6aabf1", "#9dc8f7", "#cce3fd"],
}
LIGHT = {
    "mode": "light", "bg": "#f9f9f9", "surface": "#ffffff", "ink": "#191919", "ink2": "#666666", "grid": "#e7e7e7",
    "axis": "#c2c2c2", "border": "rgba(11,11,11,0.10)", "accent": "#257de0", "good_text": "#006c10",
    "bad_text": "#c02f30", "wash": "rgba(11,11,11,0.03)",
    "series": ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"],
    "ramp": ["#cce3fd", "#9dc8f7", "#6aabf1", "#338ced", "#2370cd", "#1757ac", "#0e3d7e"],
}
OTHER = "#8a8a8a"  # services past the 8th slot fold into "Other"

# status role -> (colour, icon name, default label). Text on every status fill is #0b0b0b (AA on all four).
STATUS = {
    "good": ("#0aac23", "check", "Healthy"),
    "warning": ("#fbb315", "triangle", "Watch"),
    "serious": ("#f18a59", "trend", "Degraded"),
    "critical": ("#dc3c3d", "octagon", "Critical"),
}
# plain-text symbols for table cells (dataframes can't hold SVG); never emoji
SYMBOL = {"good": "✓", "warning": "▲", "serious": "↗", "critical": "⬣"}
RISK = {"H": ("critical", "High risk"), "M": ("warning", "Medium risk"), "L": ("good", "Low risk")}
SEVERITY = {"high": ("critical", "Critical"), "medium": ("serious", "Major"), "low": ("warning", "Minor")}
RANK = {"good": 0, "warning": 1, "serious": 2, "critical": 3}
DETECTORS = {"D1": "z-score", "D2": "new template", "D3": "PCA", "D4": "IForest", "D5": "sequence", "S5": "spike check"}
FONT = 'system-ui, -apple-system, "Segoe UI", sans-serif'
MONO = 'ui-monospace, "JetBrains Mono", Consolas, monospace'

# Lucide icon paths (ISC licence), stroked in currentColor
ICONS = {
    "check": '<circle cx="12" cy="12" r="10"/><path d="m9 12 2 2 4-4"/>',
    "triangle": '<path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3"/>'
                '<path d="M12 9v4"/><path d="M12 17h.01"/>',
    "trend": '<polyline points="22 7 13.5 15.5 8.5 10.5 2 17"/><polyline points="16 7 22 7 22 13"/>',
    "octagon": '<polygon points="7.86 2 16.14 2 22 7.86 22 16.14 16.14 22 7.86 22 2 16.14 2 7.86 7.86 2"/>'
               '<line x1="12" x2="12" y1="8" y2="12"/><line x1="12" x2="12.01" y1="16" y2="16"/>',
    "dot": '<circle cx="12" cy="12" r="4"/>',
    "clock": '<circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 16 14"/>',
    "x": '<circle cx="12" cy="12" r="10"/><path d="m15 9-6 6"/><path d="m9 9 6 6"/>',
    "play": '<circle cx="12" cy="12" r="10"/><polygon points="10 8 16 12 10 16 10 8"/>',
}


def tokens() -> dict:
    """The active theme's tokens. Dark is the default; Light follows the app menu (Settings -> Theme)."""
    try:
        return LIGHT if st.context.theme.type == "light" else DARK
    except Exception:
        return DARK


def icon(name: str, size: int = 14) -> str:
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" viewBox="0 0 24 24" fill="none" '
            f'stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" '
            f'aria-hidden="true">{ICONS[name]}</svg>')


def projector() -> bool:
    return bool(st.session_state.get("projector"))


def plotly_layout(fig: go.Figure, height: int = 300, title: str | None = None, unified: bool = True) -> go.Figure:
    t = tokens()
    big = projector()
    fig.update_layout(
        height=int(height * (1.15 if big else 1)), margin=dict(l=8, r=8, t=42 if title else 12, b=8),
        title=dict(text=title, font=dict(size=16 if big else 14, color=t["ink"]), x=0, xanchor="left") if title else None,
        paper_bgcolor=t["surface"], plot_bgcolor=t["surface"], colorway=t["series"],
        font=dict(family=FONT, color=t["ink2"], size=15 if big else 12),
        legend=dict(orientation="h", y=1.0, yanchor="bottom", x=0, font=dict(color=t["ink2"]), bgcolor="rgba(0,0,0,0)"),
        hovermode="x unified" if unified else "closest",
        hoverlabel=dict(bgcolor=t["surface"], font=dict(color=t["ink"], family=FONT), bordercolor=t["axis"]))
    fig.update_xaxes(showgrid=False, linecolor=t["axis"], tickcolor=t["axis"], ticks="outside", zeroline=False,
                     automargin=True, showspikes=unified, spikecolor=t["axis"], spikethickness=1, spikedash="solid",
                     spikemode="across")
    fig.update_yaxes(gridcolor=t["grid"], linecolor=t["axis"], zeroline=False, automargin=True)
    return fig


def css() -> str:
    t = tokens()
    base = 18 if projector() else 14
    return f"""<style>
:root {{ --lp-bg:{t['bg']}; --lp-surface:{t['surface']}; --lp-ink:{t['ink']}; --lp-ink2:{t['ink2']};
  --lp-grid:{t['grid']}; --lp-axis:{t['axis']}; --lp-border:{t['border']}; --lp-accent:{t['accent']};
  --lp-good:{t['good_text']}; --lp-bad:{t['bad_text']}; --lp-wash:{t['wash']}; }}
html, body, [data-testid="stAppViewContainer"] {{ font-size:{base}px; }}
.block-container {{ padding: 2.4rem 2.4rem 3rem 2.4rem; max-width: 1560px; }}
*:focus-visible {{ outline: 2px solid var(--lp-accent) !important; outline-offset: 2px; }}
@media (prefers-reduced-motion: reduce) {{ * {{ animation: none !important; transition: none !important; }} }}
.lp-card {{ background: var(--lp-surface); border: 1px solid var(--lp-border); border-radius: 8px; padding: 14px 16px;
  {'' if t['mode'] == 'dark' else 'box-shadow: 0 1px 2px rgba(0,0,0,0.04);'} }}
.lp-tile .lp-label {{ font-size: {base - 1}px; color: var(--lp-ink2); }}
.lp-tile .lp-value {{ font-size: clamp({base * 1.45:.0f}px, 2.1vw, {base * 2.3:.0f}px); color: var(--lp-ink);
  line-height: 1.15; font-weight: 600; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
.lp-tile .lp-sub {{ font-size: {base - 1}px; color: var(--lp-ink2); }}
.lp-delta-good {{ color: var(--lp-good); }} .lp-delta-bad {{ color: var(--lp-bad); }}
.lp-badge {{ display:inline-flex; align-items:center; gap:5px; padding:2px 10px 2px 8px; border-radius:999px;
  font-size:{base - 1}px; font-weight:600; color:#0b0b0b; white-space:nowrap; line-height:1.5; }}
.lp-chip {{ display:inline-block; padding:1px 8px; border-radius:999px; border:1px solid var(--lp-border);
  color: var(--lp-ink2); font-size:{base - 2}px; margin: 0 4px 4px 0; white-space:nowrap; }}
.lp-chip-new {{ border-color: var(--lp-accent); color: var(--lp-accent); font-weight:600; }}
.lp-muted {{ color: var(--lp-ink2); font-size:{base - 1}px; }}
.lp-note {{ color: var(--lp-ink2); font-size:{base - 1}px; border-left: 3px solid var(--lp-accent);
  padding: 2px 0 2px 10px; margin: 4px 0 2px 0; }}
.lp-note b {{ color: var(--lp-ink); font-weight: 600; }}
.lp-mono, .lp-log {{ font-family: {MONO}; }}
.lp-log {{ background: var(--lp-surface); border:1px solid var(--lp-border); border-radius:8px; padding:6px 0;
  font-size:{base - 2}px; overflow-x:auto; }}
.lp-log .row {{ display:grid; grid-template-columns: max-content 4.6em 1fr; gap: 0 10px; padding: 1px 10px; }}
.lp-log .row:hover {{ background: var(--lp-wash); }}
.lp-log .row.focus {{ background: var(--lp-wash); box-shadow: inset 2px 0 0 var(--lp-accent); }}
.lp-log .gut {{ color: var(--lp-ink2); text-align:right; user-select:none; }}
.lp-log .lvl {{ color: var(--lp-ink2); font-weight:600; }}
.lp-log .txt {{ color: var(--lp-ink); white-space: pre-wrap; word-break: break-word; padding-left: 1.2em; text-indent: -1.2em; }}
.lp-log .var {{ background: var(--lp-wash); border-radius:3px; outline: 1px solid var(--lp-border); }}
.lp-tpl .var {{ color: var(--lp-accent); font-weight:600; }}
.lp-rca {{ display:grid; grid-template-columns: 1fr auto 1fr auto 1fr; gap: 10px; align-items: stretch; }}
.lp-rca .arrow {{ align-self:center; color: var(--lp-ink2); font-size: {base + 6}px; }}
.lp-rca h4 {{ margin:0 0 4px 0; font-size:{base - 1}px; color: var(--lp-ink2); font-weight:600; text-transform: uppercase;
  letter-spacing: .04em; }}
.lp-node {{ text-align:center; }}
.lp-meter {{ height: 8px; border-radius: 999px; background: var(--lp-grid); overflow:hidden; margin: 6px 0 2px 0; }}
.lp-meter > div {{ height: 100%; border-radius: 999px; }}
.lp-pipe {{ display:flex; align-items:stretch; gap: 8px; flex-wrap: wrap; }}
.lp-pipe .stage {{ flex: 1 1 150px; }}
.lp-pipe .link {{ align-self:center; color: var(--lp-ink2); }}
.lp-kv td {{ padding: 2px 10px 2px 0; vertical-align: top; }} .lp-kv td:first-child {{ color: var(--lp-ink2); white-space:nowrap; }}
[data-testid="stDataFrame"] {{ font-variant-numeric: tabular-nums; }}
.stApp h1 {{ font-size: {base * 2.15:.0f}px !important; line-height: 1.2 !important; padding: 0.6rem 0 0.1rem 0 !important; }}
.stApp h2, .stApp h3 {{ font-size: {base * 1.35:.0f}px !important; padding-top: 0.9rem !important; }}
.st-key-controls {{ background: var(--lp-surface); }}
.lp-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: 12px; margin: 2px 0 10px 0;
  align-items: stretch; }}
.lp-grid > .lp-card {{ height: 100%; box-sizing: border-box; }}
/* fixed column counts so rows never end ragged: 6 -> 6 | 3+3 | 2+2+2, 4 -> 4 | 2+2, 5 -> 5 | 3+2 */
.lp-grid.n6 {{ grid-template-columns: repeat(6, minmax(0, 1fr)); }}
.lp-grid.n5 {{ grid-template-columns: repeat(5, minmax(0, 1fr)); }}
.lp-grid.n4 {{ grid-template-columns: repeat(4, minmax(0, 1fr)); }}
.lp-grid.n7 {{ grid-template-columns: repeat(7, minmax(0, 1fr)); }}
@media (max-width: 1500px) {{ .lp-grid.n6 {{ grid-template-columns: repeat(3, minmax(0, 1fr)); }}
  .lp-grid.n7 {{ grid-template-columns: repeat(4, minmax(0, 1fr)); }} }}
@media (max-width: 1000px) {{ .lp-grid.n6, .lp-grid.n4, .lp-grid.n7 {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }}
  .lp-grid.n5 {{ grid-template-columns: repeat(3, minmax(0, 1fr)); }} }}
@media (max-width: 640px) {{ .lp-grid.n6, .lp-grid.n5, .lp-grid.n4, .lp-grid.n7 {{ grid-template-columns: 1fr; }} }}
.lp-tile {{ display: flex; flex-direction: column; gap: 2px; min-height: {base * 9:.0f}px; }}
.lp-tile .lp-spark {{ margin-top: auto; padding-top: 8px; }}
.lp-subhead {{ color: var(--lp-ink2); margin: -0.4rem 0 1rem 0; max-width: 1000px; }}
div[class*="st-key-card_"] {{ background: var(--lp-surface); }}
.lp-split {{ display: grid; gap: 12px; align-items: stretch; margin: 2px 0 12px 0; }}
.lp-split > .lp-card {{ height: 100%; box-sizing: border-box; }}
@media (max-width: 1000px) {{ .lp-split {{ grid-template-columns: 1fr !important; }} }}
.lp-grid.n3 {{ grid-template-columns: repeat(3, minmax(0, 1fr)); }}
@media (max-width: 1000px) {{ .lp-grid.n3 {{ grid-template-columns: 1fr; }} }}
.lp-card-title {{ font-weight: 600; color: var(--lp-ink); margin-bottom: 2px; }}
.lp-rca-title {{ font-size: {base - 2}px; color: var(--lp-ink2); font-weight: 700; text-transform: uppercase;
  letter-spacing: .05em; margin-bottom: 4px; }}
.lp-arrow {{ text-align: center; color: var(--lp-ink2); font-size: {base + 8}px; }}
.lp-pipe .stage {{ display: flex; flex-direction: column; align-items: center; justify-content: flex-start; gap: 4px;
  min-height: {base * 8.5:.0f}px; }}
</style>"""
