"""LogPulse Day 1 Read-Only Streamlit Dashboard.

Reads strictly from precomputed Parquet and JSON artifacts under data/processed/.
Never runs models, never parses raw logs, and never compares uncalibrated scores across datasets.

Run:
  streamlit run e:\Bosch\logpulse\app\dashboard.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import joblib
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import pyarrow.parquet as pq
import streamlit as st

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = PROJECT_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from logpulse.agents import (
    IncidentAdvisorAgent,
    compute_entity_risk_scores,
    evaluate_hdfs_risk_and_earliness,
    forecast_metric_threshold,
    investigate_anomaly,
    recommend_actions,
)
from logpulse.inference.auto import (
    CALIBRATION_NOTE,
    CATEGORY_LABELS,
    deduplicated_fired_signals,
    is_low_reliability_unit,
    lines_for_unit,
    score_auto,
)
from logpulse.inference.bundle import score_raw_lines
from logpulse.inference.router import load_router_config, route_file

PROCESSED_DIR = PROJECT_ROOT / "data" / "processed"
DATASETS = ["hdfs", "openstack", "apache", "linux"]
DS_LABELS = {
    "hdfs": "HDFS (HDFS_v1 — Block Sessions)",
    "openstack": "OpenStack (VM Instances + 5m Windows)",
    "apache": "Apache (Error Log — 1h Windows)",
    "linux": "Linux (Syslog — 1h Windows)",
}

st.set_page_config(
    page_title="LogPulse — DAHAD Day 1 Dashboard",
    page_icon="📊",
    layout="wide",
)


@st.cache_data
def load_json(path_str: str) -> dict:
    return json.loads(Path(path_str).read_text(encoding="utf-8"))


@st.cache_data
def load_parquet(path_str: str) -> pd.DataFrame:
    return pq.read_table(path_str).to_pandas()


@st.cache_resource
def load_inference_bundle(ds: str) -> dict:
    return joblib.load(PROCESSED_DIR / ds / "inference_bundle.joblib")


LIVE_EXAMPLES: dict[str, dict[str, str]] = {
    "hdfs": {
        "normal": "\n".join([
            "081109 203518 143 INFO dfs.DataNode$DataXceiver: Receiving block blk_-1608999687919862906 src: /10.250.19.102:54106 dest: /10.250.19.102:50010",
            "081109 203518 35 INFO dfs.FSNamesystem: BLOCK* NameSystem.allocateBlock: /mnt/hadoop/mapred/system/job_200811092030_0001/job.jar. blk_-1608999687919862906",
            "081109 203519 143 INFO dfs.DataNode$DataXceiver: Receiving block blk_-1608999687919862906 src: /10.250.10.6:40524 dest: /10.250.10.6:50010",
            "081109 203519 145 INFO dfs.DataNode$DataXceiver: Receiving block blk_-1608999687919862906 src: /10.250.14.224:42420 dest: /10.250.14.224:50010",
            "081109 203519 145 INFO dfs.DataNode$PacketResponder: PacketResponder 1 for block blk_-1608999687919862906 terminating",
            "081109 203519 145 INFO dfs.DataNode$PacketResponder: PacketResponder 2 for block blk_-1608999687919862906 terminating",
            "081109 203519 145 INFO dfs.DataNode$PacketResponder: Received block blk_-1608999687919862906 of size 91178 from /10.250.10.6",
            "081109 203519 145 INFO dfs.DataNode$PacketResponder: Received block blk_-1608999687919862906 of size 91178 from /10.250.19.102",
            "081109 203519 147 INFO dfs.DataNode$PacketResponder: PacketResponder 0 for block blk_-1608999687919862906 terminating",
            "081109 203519 147 INFO dfs.DataNode$PacketResponder: Received block blk_-1608999687919862906 of size 91178 from /10.250.14.224",
            "081109 203519 29 INFO dfs.FSNamesystem: BLOCK* NameSystem.addStoredBlock: blockMap updated: 10.250.10.6:50010 is added to blk_-1608999687919862906 size 91178",
            "081109 203519 30 INFO dfs.FSNamesystem: BLOCK* NameSystem.addStoredBlock: blockMap updated: 10.251.111.209:50010 is added to blk_-1608999687919862906 size 91178",
            "081109 203519 31 INFO dfs.FSNamesystem: BLOCK* NameSystem.addStoredBlock: blockMap updated: 10.250.14.224:50010 is added to blk_-1608999687919862906 size 91178",
            "081109 204524 19 INFO dfs.FSNamesystem: BLOCK* NameSystem.delete: blk_-1608999687919862906 is added to invalidSet of 10.250.10.6:50010",
            "081109 204524 19 INFO dfs.FSDataset: Deleting block blk_-1608999687919862906 file /mnt/hadoop/dfs/data/current/subdir39/blk_-1608999687919862906",
        ]),
        "anomaly": "\n".join([
            "081110 103512 145 INFO dfs.DataNode$DataXceiver: Receiving block blk_-3544583377289625738 src: /10.250.19.102:39325 dest: /10.250.19.102:50010",
            "081110 103513 29 INFO dfs.FSNamesystem: BLOCK* NameSystem.allocateBlock: /user/root/rand/_temporary/part-00001. blk_-3544583377289625738",
            "081110 103514 145 INFO dfs.DataNode$DataXceiver: writeBlock blk_-3544583377289625738 received exception java.io.IOException: Could not read from stream",
            "081110 103515 145 INFO dfs.DataNode$PacketResponder: PacketResponder 1 for block blk_-3544583377289625738 Interrupted.",
            "081110 103519 19 WARN dfs.FSDataset: Unexpected error trying to delete block blk_-3544583377289625738. BlockInfo not found in volumeMap.",
        ]),
    },
    "openstack": {
        "normal": "\n".join([
            "nova-compute.log.1.2017-05-16_13:55:31 2017-05-16 00:00:03.215 2931 INFO nova.compute.claims [req-ebab86b4-70ec-4d4f-bad3-a50e0afa0ff8 113d3a99c3da401fbd62cc2caa5b96d2 54fadb412c4e40cdbaed9335e4c35a9e - - -] [instance: 719832a5-1b99-41ab-81a2-4c9bc9c84e39] Claim successful",
            "nova-compute.log.1.2017-05-16_13:55:31 2017-05-16 00:00:04.500 2931 INFO nova.virt.libvirt.driver [req-ebab86b4-70ec-4d4f-bad3-a50e0afa0ff8 113d3a99c3da401fbd62cc2caa5b96d2 54fadb412c4e40cdbaed9335e4c35a9e - - -] [instance: 719832a5-1b99-41ab-81a2-4c9bc9c84e39] Creating image",
            "nova-compute.log.1.2017-05-16_13:55:31 2017-05-16 00:00:10.302 2931 INFO nova.virt.libvirt.driver [-] [instance: 719832a5-1b99-41ab-81a2-4c9bc9c84e39] Instance spawned successfully.",
            "nova-compute.log.1.2017-05-16_13:55:31 2017-05-16 00:00:10.303 2931 INFO nova.compute.manager [req-ebab86b4-70ec-4d4f-bad3-a50e0afa0ff8 113d3a99c3da401fbd62cc2caa5b96d2 54fadb412c4e40cdbaed9335e4c35a9e - - -] [instance: 719832a5-1b99-41ab-81a2-4c9bc9c84e39] Took 18.50 seconds to spawn the instance on the hypervisor.",
            "nova-compute.log.1.2017-05-16_13:55:31 2017-05-16 00:00:10.470 2931 INFO nova.compute.manager [req-ebab86b4-70ec-4d4f-bad3-a50e0afa0ff8 113d3a99c3da401fbd62cc2caa5b96d2 54fadb412c4e40cdbaed9335e4c35a9e - - -] [instance: 719832a5-1b99-41ab-81a2-4c9bc9c84e39] Took 19.20 seconds to build instance.",
            "nova-compute.log.1.2017-05-16_13:55:31 2017-05-16 00:00:17.541 2931 INFO nova.compute.manager [req-c53a921a-16c7-422e-8c9d-c922a720d047 113d3a99c3da401fbd62cc2caa5b96d2 54fadb412c4e40cdbaed9335e4c35a9e - - -] [instance: 719832a5-1b99-41ab-81a2-4c9bc9c84e39] Terminating instance",
            "nova-compute.log.1.2017-05-16_13:55:31 2017-05-16 00:00:17.754 2931 INFO nova.virt.libvirt.driver [-] [instance: 719832a5-1b99-41ab-81a2-4c9bc9c84e39] Instance destroyed successfully.",
        ]),
        "anomaly": "\n".join([
            "nova-compute.log.2017-05-14_21:27:09 2017-05-14 20:10:01.000 2931 INFO nova.virt.libvirt.driver [req-e285b551-587f-4c1d-8eba-dceb2673637f 113d3a99c3da401fbd62cc2caa5b96d2 54fadb412c4e40cdbaed9335e4c35a9e - - -] [instance: a445709b-6ad0-40ec-8860-bec60b6ca0c2] Creating image",
            "nova-compute.log.2017-05-14_21:27:09 2017-05-14 20:10:55.000 2931 ERROR nova.compute.manager [req-e285b551-587f-4c1d-8eba-dceb2673637f 113d3a99c3da401fbd62cc2caa5b96d2 54fadb412c4e40cdbaed9335e4c35a9e - - -] [instance: a445709b-6ad0-40ec-8860-bec60b6ca0c2] Took 51.59 seconds to spawn the instance on the hypervisor.",
            "nova-compute.log.2017-05-14_21:27:09 2017-05-14 20:11:15.560 2931 ERROR nova.compute.manager [req-e285b551-587f-4c1d-8eba-dceb2673637f 113d3a99c3da401fbd62cc2caa5b96d2 54fadb412c4e40cdbaed9335e4c35a9e - - -] [instance: a445709b-6ad0-40ec-8860-bec60b6ca0c2] Instance build timeout failure on hypervisor.",
        ]),
    },
    "apache": {
        "normal": "\n".join([
            "[Thu Jun 09 12:08:57 2005] [error] [client 207.203.80.15] Directory index forbidden by rule: /var/www/html/",
            "[Thu Jun 09 12:17:49 2005] [error] [client 216.68.171.39] File does not exist: /var/www/html/favicon.ico",
        ]),
        "anomaly": "\n".join([
            "[Wed Nov 16 12:01:01 2005] [error] mod_jk child workerEnv in error state 6",
            "[Wed Nov 16 12:01:02 2005] [error] mod_jk child workerEnv in error state 7",
            "[Wed Nov 16 12:01:03 2005] [error] mod_jk child workerEnv in error state 8",
            "[Wed Nov 16 12:01:04 2005] [error] mod_jk child workerEnv in error state 9",
            "[Wed Nov 16 12:01:05 2005] [error] mod_jk child workerEnv in error state 10",
            "[Wed Nov 16 12:01:06 2005] [warn] child process 4321 still did not exit, sending a SIGTERM",
            "[Wed Nov 16 12:01:07 2005] [warn] child process 4322 still did not exit, sending a SIGTERM",
            "[Wed Nov 16 12:01:08 2005] [warn] child process 4323 still did not exit, sending a SIGTERM",
            "[Wed Nov 16 12:01:09 2005] [error] mod_jk child workerEnv in error state 11",
            "[Wed Nov 16 12:01:10 2005] [error] Critical upstream socket pool completely exhausted",
        ]),
    },
    "linux": {
        "normal": "\n".join([
            "Jun 12 04:02:01 combo su(pam_unix)[3101]: session opened for user cyrus by (uid=0)",
            "Jun 12 04:02:02 combo su(pam_unix)[3101]: session closed for user cyrus",
        ]),
        "anomaly": "\n".join([
            "Jan 24 10:12:01 combo rpc.statd[1234]: gethostbyname error for ^X\\xff\\xff\\xff%8x%8x%8x%hn\\220\\220\\220",
            "Jan 24 10:12:02 combo sshd(pam_unix)[9921]: authentication failure; logname= uid=0 euid=0 tty=NODEVssh ruser= rhost=218.188.2.4 user=root",
            "Jan 24 10:12:03 combo sshd(pam_unix)[9922]: check pass; user unknown",
            "Jan 24 10:12:04 combo kernel: Unexpected fatal hardware bus parity corruption detected",
        ]),
    },
}


def page_overview() -> None:
    st.title("LogPulse — Domain-Adaptive Hybrid Anomaly Detection (Day 1)")
    st.caption(
        "Read-only dashboard backed exclusively by precomputed Parquet & JSON artifacts. "
        "Each dataset runs an independent pipeline; anomaly scores are calibrated per dataset and never compared uncalibrated across datasets."
    )

    summary = load_json(str(PROCESSED_DIR / "day1_summary.json"))
    ds_map = summary["datasets"]

    total_logs = sum(v["total_logs"] for v in ds_map.values())
    total_errors = sum(v["error_count"] for v in ds_map.values())
    total_warns = sum(v["warn_count"] for v in ds_map.values())
    total_flagged = sum(v["flagged_anomalies_total"] for v in ds_map.values())
    total_ev = sum(v["evidence_records_total"] for v in ds_map.values())

    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("Total Logs Parsed", f"{total_logs:,}")
    c2.metric("Total Errors (Original)", f"{total_errors:,}")
    c3.metric("Total Warnings (Original)", f"{total_warns:,}")
    c4.metric("Flagged Anomalies", f"{total_flagged:,}")
    c5.metric("Evidence Records", f"{total_ev:,}")

    st.subheader("Per-Dataset Summary (Isolated Pipelines)")
    rows = []
    for ds in DATASETS:
        d = ds_map[ds]
        he = d["headline_evaluation"]
        if ds == "hdfs":
            eval_str = f"Test F1={he['f1']:.3f} | PR-AUC={he['pr_auc']:.3f} | P={he['precision']:.3f} | R={he['recall']:.3f}"
        elif ds == "openstack":
            eval_str = f"Test Entities (n=4 pos): PR-AUC={he['pr_auc']:.3f} | Ranks={he['injected_ranks']}"
        else:
            syn = he.get("synthetic_injection", {})
            eval_str = f"Unlabelled proxy | Syn burst={syn.get('volume_burst_5x_p99_recovery_rate', 'n/a')}, unseen={syn.get('unseen_template_injection_recovery_rate', 'n/a')}"
        rows.append(
            {
                "Dataset": ds.upper(),
                "Total Logs": d["total_logs"],
                "Parse Rate": f"{100 * d['parse_success_rate']:.2f}%",
                "Errors": d["error_count"],
                "Warnings": d["warn_count"],
                "Templates": d["template_count"],
                "Flagged Units": d["flagged_anomalies_total"],
                "Evidence Rows": d["evidence_records_total"],
                "Headline Evaluation (Per-Dataset)": eval_str,
            }
        )
    st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)

    st.subheader("Risk Level Distribution per Dataset")
    risk_rows = []
    for ds in DATASETS:
        for rlvl, cnt in ds_map[ds]["anomaly_counts_by_risk"].items():
            risk_rows.append({"Dataset": ds.upper(), "Risk Level": rlvl, "Units": cnt})
    rdf = pd.DataFrame(risk_rows)
    fig = px.bar(
        rdf,
        x="Dataset",
        y="Units",
        color="Risk Level",
        barmode="group",
        log_y=True,
        color_discrete_map={"low": "#6baed6", "medium": "#fdae6b", "high": "#fd8d3c", "critical": "#d62728"},
        title="Unit Counts by Calibrated Risk Level (Log Scale)",
    )
    st.plotly_chart(fig, width="stretch")

    st.subheader("Non-Negotiable Assumptions & Limitations")
    for ds in DATASETS:
        with st.expander(f"{DS_LABELS[ds]} — Caveats & Limitations"):
            for cav in ds_map[ds]["caveats"]:
                st.write(f"- {cav}")


def page_service_distribution(ds: str) -> None:
    st.header(f"Service & Component Distribution — {DS_LABELS[ds]}")
    eda = load_json(str(PROCESSED_DIR / ds / "eda_summary.json"))
    prep = load_json(str(PROCESSED_DIR / ds / "parse_report.json"))

    col1, col2 = st.columns(2)
    with col1:
        svc_df = pd.DataFrame(
            list(eda["service_distribution_top20"].items()),
            columns=["Service / Component", "Log Lines"],
        )
        fig = px.bar(
            svc_df,
            x="Log Lines",
            y="Service / Component",
            orientation="h",
            title=f"Top Components ({eda['service_cardinality']} total)",
        )
        fig.update_layout(yaxis={"categoryorder": "total ascending"})
        st.plotly_chart(fig, width="stretch")

    with col2:
        lvl_df = pd.DataFrame(list(eda["level_counts"].items()), columns=["Severity Level", "Log Lines"])
        fig2 = px.pie(lvl_df, names="Severity Level", values="Log Lines", title="Normalized Severity Distribution")
        st.plotly_chart(fig2, width="stretch")

    st.subheader("Top 20 Mined Templates (Drain3)")
    tdf = pd.DataFrame(prep["top_20_templates"])
    st.dataframe(tdf, width="stretch", hide_index=True)


def page_metric_trends(ds: str) -> None:
    st.header(f"Metric Trends & Early-Warning Bursts — {DS_LABELS[ds]}")
    eda = load_json(str(PROCESSED_DIR / ds / "eda_summary.json"))
    tdf = load_parquet(str(PROCESSED_DIR / ds / "metric_trends.parquet"))

    vs = eda["volume_stats"]
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Bucket Size", f"{eda['bucket_seconds']}s ({eda['n_buckets']} buckets)")
    c2.metric("Median Volume", f"{vs['median']:,.1f}")
    c3.metric("P99 Volume", f"{vs['p99']:,.1f}")
    c4.metric("Max Burst", f"{vs['max']:,}")

    fig_vol = px.line(tdf, x="bucket_start", y="n_logs", title="Log Volume Over Time")
    fig_vol.add_hline(y=vs["burst_threshold"], line_dash="dash", line_color="red", annotation_text="Burst threshold")
    st.plotly_chart(fig_vol, width="stretch")

    if ds != "linux":
        y_col = "warn_rate" if ds == "hdfs" else "error_rate"
        title = "WARN Rate Over Time (HDFS has no ERROR lines)" if ds == "hdfs" else "ERROR Rate Over Time"
        fig_err = px.line(tdf, x="bucket_start", y=y_col, title=title)
        st.plotly_chart(fig_err, width="stretch")
    else:
        st.info("Linux syslog carries no original severity field (`severity_source = none`); error rate is intentionally omitted rather than invented.")

    # Top 5 templates over time
    top5_meta = eda["top5_templates"]
    rename_map = {m["slot"]: f"T{m['template_id']}: {m['template'][:48]}" for m in top5_meta if m["slot"] in tdf.columns}
    plot_cols = list(rename_map.keys())
    if plot_cols:
        melted = tdf[["bucket_start"] + plot_cols].rename(columns=rename_map).melt(
            id_vars=["bucket_start"], var_name="Template", value_name="Count"
        )
        fig_t = px.line(melted, x="bucket_start", y="Count", color="Template", title="Top 5 Templates Over Time")
        st.plotly_chart(fig_t, width="stretch")

    st.subheader("Early-Warning Volume Burst Candidates")
    bursts = eda["early_warning_burst_candidates"]
    if bursts:
        st.dataframe(pd.DataFrame(bursts), width="stretch", hide_index=True)
    else:
        st.info("No extreme volume bursts above threshold (e.g., OpenStack polling rate is steady; anomalies are latency/lifecycle-driven).")


def page_anomaly_timeline(ds: str) -> None:
    st.header(f"Anomaly Timeline — {DS_LABELS[ds]}")
    tl = load_parquet(str(PROCESSED_DIR / ds / "anomaly_timeline.parquet"))
    ev_rep = load_json(str(PROCESSED_DIR / ds / "evaluation_report.json"))

    st.caption(
        f"Fusion mode: `{ev_rep['fusion_mode']}` | Weights: `{ev_rep['fusion_weights']}` | Operating threshold: `{ev_rep['operating_threshold']}`"
    )

    fig = go.Figure()
    for sp, color in [("train", "#6baed6"), ("val", "#fdae6b"), ("test", "#d62728")]:
        sub = tl[tl["split"] == sp]
        if sub.empty:
            continue
        fig.add_trace(
            go.Scatter(
                x=sub["bucket"],
                y=sub["score_max"],
                mode="lines+markers",
                name=f"Max Score ({sp})",
                line={"color": color},
                marker={"size": 4},
            )
        )
    fig.add_hline(y=ev_rep["operating_threshold"], line_dash="dash", line_color="black", annotation_text="Operating Threshold")
    fig.update_layout(title="Max Calibrated Anomaly Score Over Time (Colored by Split)", yaxis_title="Calibrated Score [0..1]", xaxis_title="Time")
    st.plotly_chart(fig, width="stretch")

    fig2 = px.bar(tl, x="bucket", y="n_flagged", color="split", title="Flagged Anomalous Units per Time Bucket")
    st.plotly_chart(fig2, width="stretch")

    fam_cols = [c for c in ["s_statistical_max", "s_ml_max", "s_pattern_max", "s_rule_max"] if c in tl.columns]
    melted = tl[["bucket"] + fam_cols].melt(id_vars=["bucket"], var_name="Family", value_name="Max Score")
    fig3 = px.line(melted, x="bucket", y="Max Score", color="Family", title="Per-Detector-Family Max Calibrated Score Over Time")
    st.plotly_chart(fig3, width="stretch")


def page_anomaly_detail(ds: str) -> None:
    st.header(f"Anomaly Detail & Evidence Viewer — {DS_LABELS[ds]}")
    anom_df = load_parquet(str(PROCESSED_DIR / ds / "anomaly_results.parquet"))
    ev_df = load_parquet(str(PROCESSED_DIR / ds / "evidence_records.parquet"))

    c1, c2, c3, c4 = st.columns(4)
    splits = ["ALL"] + sorted(anom_df["split"].astype(str).unique().tolist())
    risks = ["ALL"] + sorted(anom_df["risk_level"].astype(str).unique().tolist())
    cats = ["ALL"] + sorted(anom_df["anomaly_category"].astype(str).unique().tolist())

    sel_split = c1.selectbox("Split", splits, index=splits.index("test") if "test" in splits else 0)
    sel_risk = c2.selectbox("Risk Level", risks)
    sel_cat = c3.selectbox("Category", cats)
    only_override = c4.checkbox("Rule Override Only", value=False)

    filt = anom_df.copy()
    if sel_split != "ALL":
        filt = filt[filt["split"].astype(str) == sel_split]
    if sel_risk != "ALL":
        filt = filt[filt["risk_level"].astype(str) == sel_risk]
    if sel_cat != "ALL":
        filt = filt[filt["anomaly_category"].astype(str) == sel_cat]
    if only_override:
        filt = filt[filt["rule_override"] == True]

    st.write(f"Showing **{len(filt):,}** flagged anomalies (top 200 displayed in selector).")
    top_view = filt.sort_values("anomaly_score", ascending=False).head(200)
    display_cols = [
        "anomaly_id", "split", "timestamp", "entity_id", "anomaly_category",
        "anomaly_score", "risk_level", "s_statistical", "s_ml", "s_pattern", "s_rule", "rule_override", "ground_truth",
    ]
    st.dataframe(top_view[display_cols], width="stretch", hide_index=True)

    if top_view.empty:
        st.warning("No anomalies match the current filters.")
        return

    chosen_aid = st.selectbox("Inspect Anomaly Evidence", top_view["anomaly_id"].tolist())
    row = top_view[top_view["anomaly_id"] == chosen_aid].iloc[0]

    st.subheader("Explanation (Evidence-Grounded)")
    st.info(row["explanation"])

    m1, m2, m3, m4, m5 = st.columns(5)
    m1.metric("Final Score", f"{row['anomaly_score']:.4f}")
    m2.metric("Statistical", f"{row['s_statistical']:.3f}" if pd.notna(row["s_statistical"]) else "N/A")
    m3.metric("ML", f"{row['s_ml']:.3f}" if pd.notna(row["s_ml"]) else "N/A")
    m4.metric("Pattern", f"{row['s_pattern']:.3f}" if pd.notna(row["s_pattern"]) else "N/A")
    m5.metric("Rule", f"{row['s_rule']:.3f}" if pd.notna(row["s_rule"]) else "N/A")

    st.subheader("Supporting Evidence Log Lines (`evidence_records.parquet`)")
    ev_sub = ev_df[ev_df["anomaly_id"] == chosen_aid].sort_values("rank")
    st.dataframe(
        ev_sub[["rank", "log_id", "timestamp", "template_id", "detector_name", "observed_value", "baseline_value", "reason", "message"]],
        width="stretch",
        hide_index=True,
    )


def page_evaluation(ds: str) -> None:
    st.header(f"Evaluation & Documented Rules — {DS_LABELS[ds]}")
    ev = load_json(str(PROCESSED_DIR / ds / "evaluation_report.json"))

    st.write(f"**Label Level**: `{ev.get('label_level')}` | **Confidence**: `{ev.get('label_confidence')}` | **Fusion**: `{ev['fusion_mode']}`")

    if ds == "hdfs":
        st.subheader("HDFS Test Split — Ensemble vs. Individual Detectors (Operating Threshold Tuned on Validation Only)")
        rows = []
        ens = ev["test_metrics"]["ensemble"]
        rows.append({"Model": "FUSED ENSEMBLE", **{k: ens[k] for k in ["precision", "recall", "f1", "pr_auc", "fpr", "tp", "fp", "fn"]}})
        for dname, dm in ev["test_metrics"]["single_detectors"].items():
            rows.append({"Model": dname, **{k: dm[k] for k in ["precision", "recall", "f1", "pr_auc", "fpr", "tp", "fp", "fn"]}})
        st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)
        if ens.get("ci_95"):
            st.caption(f"Ensemble Test 95% Bootstrap CIs: {ens['ci_95']}")
    elif ds == "openstack":
        st.subheader("OpenStack Instance-Level Ranks (n=4 Injected Anomalies in Test)")
        st.dataframe(pd.DataFrame(ev["instance_level_test_metrics"]["injected_anomaly_ranks"]), width="stretch", hide_index=True)
        st.subheader("Coarse File-Level Separation (Val Normal2 Holdout vs Test Abnormal)")
        st.json(ev["coarse_file_level_separation"])
        st.subheader("Top-20 Manual Review Table")
        st.dataframe(pd.DataFrame(ev["top_20_review"]), width="stretch", hide_index=True)
    else:
        st.warning(ev.get("accuracy_claim", "Unlabelled dataset — proxy evaluation only."))
        st.subheader("Synthetic Injection Sanity Check (Explicitly Labelled Synthetic)")
        st.json(ev["synthetic_injection_test"])
        st.subheader("Top-20 Ranked Unusual-Behaviour Review Table")
        st.dataframe(pd.DataFrame(ev["top_20_review"]), width="stretch", hide_index=True)

    st.subheader("Temporal Stability Across Splits")
    st.dataframe(pd.DataFrame(ev["temporal_stability"]).T, width="stretch")

    st.subheader("Documented Domain Rules")
    st.dataframe(pd.DataFrame(ev["documented_rules"]), width="stretch", hide_index=True)


def _render_live_dataset_section(ds: str, res: dict, key_prefix: str = "") -> None:
    """Render one dataset's live detection results cleanly with deduplicated signals and reliability notes."""
    parsed = res["parsed_lines"]
    units = res["units"]
    st.caption(
        f"Dataset: **{ds.upper()}** | Operating Threshold: `{res['operating_threshold']:.4f}` | "
        f"Fusion: `{res['fusion_mode']}` | Units: `{len(units)}` | Lines: `{len(parsed)}`"
    )

    for idx, u in enumerate(units):
        cat_label = CATEGORY_LABELS.get(u["anomaly_category"], u["anomaly_category"])
        low_rel = is_low_reliability_unit(u)
        u_lines = lines_for_unit(u, parsed, ds)

        if u["flagged"]:
            banner = (
                f"**FLAGGED ANOMALY** — `{u['unit_id']}` | Risk: **{u['risk_level'].upper()}** | "
                f"Score: **{u['anomaly_score']:.4f}** (>= `{u['operating_threshold']:.4f}`) | "
                f"Category: **{cat_label}**"
            )
            if u["risk_level"] in ("critical", "high"):
                st.error(banner)
            else:
                st.warning(banner)
        else:
            banner = (
                f"**NORMAL** — `{u['unit_id']}` | Risk: **{u['risk_level'].upper()}** | "
                f"Score: **{u['anomaly_score']:.4f}** (< `{u['operating_threshold']:.4f}`) | "
                f"Routine behavior ({u['n_logs']} logs, {u['n_error']} errors, {u['n_new_templates']} unseen)"
            )
            st.success(banner)

        if low_rel:
            st.info(
                f"Low reliability (very few lines: `n_logs={u['n_logs']}`): "
                "Statistical and ML family scores have low reliability on sparse units; "
                "rely primarily on Domain Rules and Pattern/Template matches."
            )

        signals = deduplicated_fired_signals(u, ds, unit_lines=u_lines)
        if signals:
            st.markdown("**Why It Was Flagged (Triggered Signals):**" if u["flagged"] else "**Minor Signals Observed (Below Threshold):**")
            for sig in signals:
                crit_badge = " `[CRITICAL RULE]`" if sig["is_critical_override"] else ""
                st.markdown(
                    f"- **{sig['label']}**{crit_badge} — {sig['detail']} "
                    f"(score `{sig['calibrated_score']:.2f}`, `{sig['detector_name']}`)"
                )
        else:
            st.write("No detectors fired above baseline threshold.")

        c1, c2 = st.columns([1, 2])
        with c1:
            fam_rows = []
            for k, v in u["family_scores"].items():
                fam_label = f"{k} (low rel.)" if (low_rel and k in ("statistical", "ml")) else k
                fam_rows.append({"Family": fam_label, "Calibrated Score": (0.0 if v is None else v)})
            fam_df = pd.DataFrame(fam_rows)
            fig = px.bar(
                fam_df,
                x="Family",
                y="Calibrated Score",
                range_y=[0, 1.05],
                title="Per-Family Calibrated Scores",
                color="Family",
            )
            fig.add_hline(y=u["operating_threshold"], line_dash="dash", line_color="red")
            st.plotly_chart(fig, width="stretch", key=f"chart_{key_prefix}_{ds}_{idx}")

        with c2:
            st.dataframe(pd.DataFrame(u["detectors"]), width="stretch", hide_index=True)

    with st.expander(f"Parsed Log Lines & Matched Templates — {ds.upper()} ({len(parsed)} lines)"):
        p_df = pd.DataFrame(
            [
                {
                    "line_no": int(r.get("orig_line_no", r["line_no"])),
                    "parse_status": r["parse_status"],
                    "timestamp": r["timestamp"],
                    "timestamp_quality": r["timestamp_quality"],
                    "level": r["level_norm"],
                    "entity_id": r["entity_id"],
                    "template_id": r["template_id"],
                    "template": r["template"],
                    "value": r["value"],
                    "message": r["message"][:120],
                }
                for r in parsed
            ]
        )
        st.dataframe(p_df, width="stretch", hide_index=True)


def page_live_tester() -> None:
    st.header("Test Live Input (Read-Only Sandbox)")
    st.caption(
        "Paste raw log lines or upload a .log/.txt file to test LogPulse end-to-end against the frozen training-baseline models. "
        "Auto-detect routes each line deterministically to its matching domain model and scores each dataset separately."
    )

    live_mode_options = ["auto"] + DATASETS
    live_mode_labels = {
        "auto": "Auto-detect (recommended)",
        **DS_LABELS,
    }

    if "live_mode_select" not in st.session_state:
        st.session_state["live_mode_select"] = "auto"

    selected_mode = st.selectbox(
        "Live Scoring Mode / Dataset",
        live_mode_options,
        format_func=lambda x: live_mode_labels[x],
        key="live_mode_select",
    )

    mixed_example = "\n".join(
        [
            LIVE_EXAMPLES["hdfs"]["anomaly"],
            LIVE_EXAMPLES["openstack"]["anomaly"],
            LIVE_EXAMPLES["apache"]["anomaly"],
            LIVE_EXAMPLES["linux"]["anomaly"],
            "This random sentence is not a valid log line and should route to unknown.",
        ]
    )

    state_key = "live_input_text_shared"
    if state_key not in st.session_state:
        st.session_state[state_key] = mixed_example if selected_mode == "auto" else LIVE_EXAMPLES[selected_mode]["anomaly"]

    if selected_mode == "auto":
        b1, b2, b3 = st.columns([1.4, 1.2, 2])
        if b1.button("Load Mixed 4-Dataset Example", key="btn_mixed_auto"):
            st.session_state[state_key] = mixed_example
        if b2.button("Load Linux Exploit Line", key="btn_linux_exploit"):
            st.session_state[state_key] = (
                "Jan 24 10:12:01 combo rpc.statd[1234]: gethostbyname error for ^X%8x%hn"
            )
    else:
        b1, b2, b3 = st.columns([1, 1, 2])
        if b1.button("Load Normal Example", key=f"btn_norm_{selected_mode}"):
            st.session_state[state_key] = LIVE_EXAMPLES[selected_mode]["normal"]
        if b2.button("Load Anomalous Example", key=f"btn_anom_{selected_mode}"):
            st.session_state[state_key] = LIVE_EXAMPLES[selected_mode]["anomaly"]

    uploaded = st.file_uploader("Or upload a raw .log / .txt file", type=["log", "txt"], key="upl_live_shared")
    if uploaded is not None:
        st.session_state[state_key] = uploaded.getvalue().decode("utf-8", errors="replace")

    raw_text = st.text_area("Raw Log Lines (Input)", key=state_key, height=210)
    run_btn = st.button("Run Anomaly Detection", type="primary", key="run_live_shared")

    if not (run_btn or raw_text.strip()):
        return

    lines = raw_text.splitlines()
    if not any(ln.strip() for ln in lines):
        st.warning("Paste at least one raw log line above.")
        return

    bundles = {d: load_inference_bundle(d) for d in DATASETS if (PROCESSED_DIR / d / "inference_bundle.joblib").exists()}

    if selected_mode == "auto":
        auto_res = score_auto(lines, bundles=bundles)
        rt = auto_res["routing"]

        st.subheader("Routing Summary")
        st.caption(auto_res["calibration_note"])
        rt_rows = []
        for d in auto_res["datasets_detected"]:
            s = rt["summary"][d]
            d_units = auto_res["by_dataset"][d]["units"]
            d_flagged = sum(1 for u in d_units if u["flagged"])
            rt_rows.append(
                {
                    "Dataset": d.upper(),
                    "Lines Routed": s["count"],
                    "Mean Confidence": s["mean_confidence"],
                    "Smoothed Lines": s["smoothed_count"],
                    "Flagged / Total Units": f"{d_flagged} / {len(d_units)}",
                }
            )
        if rt["unknown_count"] > 0:
            rt_rows.append(
                {
                    "Dataset": "UNKNOWN (Not Scored)",
                    "Lines Routed": rt["unknown_count"],
                    "Mean Confidence": None,
                    "Smoothed Lines": 0,
                    "Flagged / Total Units": "Could not be routed",
                }
            )
        if rt_rows:
            st.dataframe(pd.DataFrame(rt_rows), width="stretch", hide_index=True)

        if not auto_res["datasets_detected"]:
            st.warning("No lines matched a known dataset above the minimum routing confidence threshold.")
        else:
            for d in auto_res["datasets_detected"]:
                st.divider()
                st.subheader(f"Dataset Section: {DS_LABELS[d]}")
                _render_live_dataset_section(d, auto_res["by_dataset"][d], key_prefix="auto")

        unk_non_empty = [u for u in auto_res["unknown_lines"] if u["raw_line"].strip()]
        if unk_non_empty:
            st.divider()
            st.subheader(f"Could Not Be Routed ({len(unk_non_empty)} Unknown Line(s) — Not Scored)")
            st.dataframe(
                pd.DataFrame(
                    [
                        {
                            "Line #": u["line_no"],
                            "Confidence": u["confidence"],
                            "Reason": u["reason"],
                            "Raw Line": u["raw_line"][:140],
                        }
                        for u in unk_non_empty
                    ]
                ),
                width="stretch",
                hide_index=True,
            )
    else:
        # Manual dataset override: check router for contradiction warning
        rcfg = load_router_config()
        warn_th = float(rcfg["thresholds"].get("override_warning", 0.70))
        rt_check = route_file(lines, bundles=bundles, config=rcfg)
        dom = rt_check.get("dominant_dataset")
        dom_conf = float(rt_check.get("dominant_confidence", 0.0))
        if dom is not None and dom != selected_mode and dom_conf >= warn_th:
            st.warning(
                f"These lines look like **{dom.upper()}** (routing confidence `{dom_conf:.0%}`), "
                f"but you manually selected **{selected_mode.upper()}**."
            )
            wc1, wc2, _ = st.columns([1.2, 1.4, 3])
            if wc1.button(f"Switch to {dom.upper()}", key="btn_switch_dom"):
                st.session_state["live_mode_select"] = dom
                st.rerun()
            if wc2.button("Switch to Auto-detect", key="btn_switch_auto"):
                st.session_state["live_mode_select"] = "auto"
                st.rerun()

        if selected_mode not in bundles:
            st.error(f"Frozen inference bundle not found for `{selected_mode}`.")
            return

        res = score_raw_lines(selected_mode, lines, bundle=bundles[selected_mode])
        st.subheader(f"Manual Override Detection Output — {selected_mode.upper()}")
        _render_live_dataset_section(selected_mode, res, key_prefix="manual")


def page_day1_insights(ds: str) -> None:
    st.header(f"Day 1 Checkpoint & Insights — {DS_LABELS[ds]}")
    st.caption(
        'Day 1 Checkpoint: "Show us how you explored the logs, what key patterns you found, and what early signals indicate risk."'
    )

    ins_path = PROCESSED_DIR / "day1_insights.json"
    if not ins_path.exists():
        st.error("`day1_insights.json` not found. Run `python run_agent.py --mode checkpoint` first.")
        return

    payload = load_json(str(ins_path))
    d = payload["datasets"][ds]
    exp = d["exploration"]
    bm = d["baseline_metrics"]
    vol = bm["log_volume_per_bucket"]

    st.subheader("1. Early-Warning Risk Signals Summary")
    st.info(d["early_warning_signal_summary"])

    st.subheader("2. How We Explored the Logs & Data Quality Findings")
    for note in exp["data_quality_findings"]:
        st.write(f"- {note}")

    st.subheader("3. Baseline Metrics (Volume, Error/Warn Rate, Latency / Duration)")
    c1, c2, c3, c4 = st.columns(4)
    c1.metric(f"Median Volume ({bm['bucket_seconds']}s)", f"{vol['median']:,.1f}")
    c2.metric("Max Volume Burst", f"{vol['max']:,.0f}")
    er = bm["error_rate_per_bucket"]
    wr = bm["warn_rate_per_bucket"]
    if er["available"]:
        c3.metric("Error Rate (mean / max)", f"{er['mean']:.3f} / {er['max']:.3f}")
    elif wr["available"]:
        c3.metric("Warn Rate (mean / max)", f"{wr['mean']:.3f} / {wr['max']:.3f}")
    else:
        c3.metric("Severity Rate", "N/A (no field)")

    num = bm["response_time_or_numeric_metric"]
    if num.get("available"):
        c4.metric(f"{num['metric_name']} (median / max)", f"{num['median']:,.1f} / {num['max']:,.1f} {num['unit']}")
    else:
        c4.metric("Response Time / Resource", "Not in raw logs")

    st.subheader("4. Key Events Discovered (Errors, Restarts, Slow Requests, Timeouts, Security)")
    ke = d["key_events"]
    ev_rows = []
    for k, v in ke.items():
        ex = v["top_examples"][0]["template"] if v.get("top_examples") else v.get("note", "-")
        ev_rows.append(
            {
                "Category": v["label"],
                "Total Events": v["total_events"],
                "Matching Templates": "-" if v["template_count"] is None else str(v["template_count"]),
                "Representative Pattern / Note": ex,
            }
        )
    st.dataframe(pd.DataFrame(ev_rows), width="stretch", hide_index=True)

    st.subheader("5. Affected Services & Components (Flagged Anomalies)")
    svc_rows = d["affected_services"]
    if svc_rows:
        st.dataframe(pd.DataFrame(svc_rows), width="stretch", hide_index=True)
    else:
        st.info("No flagged anomalies in this dataset.")

    st.subheader("6. Top Anomalies & Supporting Evidence Snippets")
    for a in d["top_anomalies"][:5]:
        with st.expander(
            f"[{a['risk_level'].upper()}] {a['unit_id']} | service={a['service_or_component']} | score={a['anomaly_score']:.4f}"
        ):
            st.write(a["explanation"])
            if a["evidence_snippets"]:
                st.dataframe(pd.DataFrame(a["evidence_snippets"]), width="stretch", hide_index=True)


def _render_expandable_evidence(ds: str, evidence_ids: list[str], key_tag: str = "") -> None:
    if not evidence_ids:
        return
    ev_df = load_parquet(str(PROCESSED_DIR / ds / "evidence_records.parquet"))
    sub = ev_df[ev_df["evidence_id"].astype(str).isin([str(x) for x in evidence_ids])].sort_values("rank")
    with st.expander(f"Inspect Cited Raw Evidence Lines ({len(sub)} record(s))"):
        if sub.empty:
            st.write("No matching evidence rows found.")
        else:
            st.dataframe(
                sub[["evidence_id", "log_id", "timestamp", "template_id", "detector_name", "reason", "message"]],
                width="stretch",
                hide_index=True,
            )


def _select_anomaly_id(ds: str, key_prefix: str) -> str | None:
    anom_df = load_parquet(str(PROCESSED_DIR / ds / "anomaly_results.parquet"))
    if anom_df.empty:
        st.info(f"No flagged anomalies in {ds.upper()}.")
        return None
    top = anom_df.sort_values(["anomaly_score", "rule_override"], ascending=[False, False]).head(100)
    opts = top["anomaly_id"].astype(str).tolist()
    return st.selectbox("Select Flagged Anomaly (`anomaly_id`)", opts, key=f"{key_prefix}_aid_{ds}")


def page_rca(ds: str) -> None:
    st.header(f"Day 2: RCA Investigator — {DS_LABELS[ds]}")
    st.caption("Single-dataset correlation only (shared entity, component, and +-N min window). Never links across datasets.")
    aid = _select_anomaly_id(ds, "rca")
    if not aid:
        return

    res = investigate_anomaly(aid, dataset_name=ds)
    if not res.get("found"):
        st.warning(res.get("error", "Not found"))
        return

    t = res["target_anomaly"]
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Target Score", f"{t['anomaly_score']:.4f}")
    c2.metric("Risk Level", t["risk_level"].upper())
    c3.metric("Graph Nodes / Edges", f"{len(res['evidence_graph']['nodes'])} / {len(res['evidence_graph']['edges'])}")
    c4.metric("Affected Components", len(res["affected_components"]))

    st.subheader("Ranked Likely Contributing Events")
    contrib_rows = [
        {
            "Anomaly ID": c["anomaly_id"],
            "Label": c["label"],
            "Confidence": c["confidence"],
            "Component": c["service_or_component"],
            "Timestamp": c["timestamp"],
            "Relationships": ", ".join(c["relationships"]),
            "Evidence IDs": ", ".join(c["evidence_ids"]),
        }
        for c in res["ranked_contributing_events"]
    ]
    st.dataframe(pd.DataFrame(contrib_rows), width="stretch", hide_index=True)

    all_ev_ids = [eid for c in res["ranked_contributing_events"] for eid in c["evidence_ids"]]
    _render_expandable_evidence(ds, all_ev_ids, key_tag="rca")

    st.subheader("Earliest Deviating Event(s) & Timeline")
    st.dataframe(pd.DataFrame(res["earliest_deviating_events"]), width="stretch", hide_index=True)

    st.subheader("Domain Dependency Context (Assumed Architecture — Not Derived from Logs)")
    dep_edges = res["dependency_context"].get("edges", [])
    if dep_edges:
        st.dataframe(pd.DataFrame(dep_edges), width="stretch", hide_index=True)

    st.subheader("What We Cannot Conclude")
    for item in res["what_we_cannot_conclude"]:
        st.write(f"- {item}")


def page_risk_board(ds: str) -> None:
    st.header(f"Day 2: Risk Scoring & Indicative Forecast — {DS_LABELS[ds]}")
    st.caption("Weights from configs/risk.yaml sum to 100.0 (not tuned on test). Forecasts are indicative, not validated.")

    risk = compute_entity_risk_scores(ds, limit=50)
    if risk["items"]:
        rows = []
        for it in risk["items"]:
            bd = it["breakdown"]
            rows.append(
                {
                    "Anomaly ID": it["anomaly_id"],
                    "Unit ID": it["unit_id"],
                    "Component": it["service_or_component"],
                    "Split": it["split"],
                    "Risk Score (0-100)": it["risk_score_0_100"],
                    "Anomaly (35)": bd["anomaly_score"],
                    "Persist (15)": bd["persistence"],
                    "Trend (10)": bd["trend"],
                    "Recurrence (10)": bd["recurrence"],
                    "CritRule (15)": bd["critical_rule"],
                    "Blast (15)": bd["blast_radius"],
                }
            )
        st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)
        _render_expandable_evidence(ds, risk["items"][0]["evidence_ids"], key_tag="risk")

    st.subheader("Indicative Metric Threshold Forecast (Indicative, Not Validated)")
    fc = forecast_metric_threshold(ds, metric="n_logs")
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Current Volume", f"{fc['current_value']:.1f}")
    c2.metric("Burst Threshold", f"{fc['threshold']:.1f}")
    c3.metric("Residual Std", f"{fc['residual_std']:.2f}")
    c4.metric(
        "Indicative Crossing",
        f"{fc['estimated_minutes_to_threshold']} min" if fc["estimated_minutes_to_threshold"] else "Not trending over threshold",
    )
    fdf = pd.DataFrame(fc["horizon_forecast"])
    fig = px.line(fdf, x="timestamp", y=["forecast", "ci_95_low", "ci_95_high"], title=f"{ds.upper()} Volume Forecast (Indicative, Not Validated — 95% Error Band)")
    fig.add_hline(y=fc["threshold"], line_dash="dash", line_color="red", annotation_text="Burst threshold")
    st.plotly_chart(fig, width="stretch")

    if ds == "hdfs":
        st.subheader("HDFS Risk Ranking Precision@K & Earliness Evaluation (HDFS Only)")
        he = evaluate_hdfs_risk_and_earliness()
        st.json(he)


def page_recommendations(ds: str) -> None:
    st.header(f"Day 2: Playbook Recommendations — {DS_LABELS[ds]}")
    st.caption("Strictly separates verified runbook actions (`verified: true`) from general operational suggestions (`verified: false`).")
    aid = _select_anomaly_id(ds, "rec")
    if not aid:
        return

    rec = recommend_actions(aid, dataset_name=ds)
    st.write(f"**Anomaly Category:** `{rec.get('anomaly_category')}` | **Risk Level:** `{rec.get('risk_level', '').upper()}` | **Matched Playbooks:** `{rec.get('matched_playbooks')}`")

    st.subheader("Verified Actions (Runbook / CVE / Official Documentation Backed)")
    if rec["verified_actions"]:
        st.dataframe(pd.DataFrame(rec["verified_actions"]), width="stretch", hide_index=True)
    else:
        st.info("No verified runbook actions matched this anomaly.")

    st.subheader("General Suggestions (Unverified Operational Hints)")
    if rec["general_suggestions"]:
        st.dataframe(pd.DataFrame(rec["general_suggestions"]), width="stretch", hide_index=True)
    else:
        st.info("No general suggestions matched.")

    _render_expandable_evidence(ds, rec.get("evidence_ids", []), key_tag="rec")


def page_advisor_chat(ds: str) -> None:
    st.header(f"Day 2: Incident Advisor (Tool-Grounded) — {DS_LABELS[ds]}")
    st.caption("Answers strictly from tool outputs and cites evidence_ids. Uses deterministic offline fallback when no LLM API key is configured.")

    aid = _select_anomaly_id(ds, "adv")
    default_q = f"Investigate {aid} and recommend verified actions." if aid else f"Summarize top anomalies in {ds}."
    q = st.text_input("Ask the Incident Advisor", value=default_q, key=f"adv_q_{ds}")
    if st.button("Ask Advisor", type="primary", key=f"adv_btn_{ds}") or q.strip():
        adv = IncidentAdvisorAgent()
        ans = adv.answer_question(q, dataset=ds, anomaly_id=aid if aid and aid in q else None)
        st.caption(f"Mode: `{ans['mode']}` | Refused: `{ans['refused']}` | Tools called: `{[t['tool'] for t in ans['tool_calls']]}`")
        if ans["refused"]:
            st.warning(ans["answer"])
        else:
            st.markdown(ans["answer"])
        _render_expandable_evidence(ds, ans.get("evidence_ids", []), key_tag="adv")


def page_model_comparison(ds: str) -> None:
    st.header(f"Day 2: Model Comparison & Ablation — {DS_LABELS[ds]}")
    ev = load_json(str(PROCESSED_DIR / ds / "evaluation_report.json"))
    st.write(f"**Fusion Mode:** `{ev.get('fusion_mode')}` | **Operating Threshold:** `{ev.get('operating_threshold')}`")

    if ev.get("v1_vs_v2_comparison"):
        st.subheader("v1 vs v2 Comparison")
        st.json(ev["v1_vs_v2_comparison"])

    ab = ev.get("ml_ablation_and_selection", {})
    if ab.get("selection_table"):
        st.subheader("Validation-Only ML Selection & Ablation Table")
        st.dataframe(pd.DataFrame(ab["selection_table"]), width="stretch", hide_index=True)

    if ds == "hdfs":
        if ev.get("ensemble_vs_single_detectors_test_table"):
            st.subheader("HDFS Test Split: Fused Ensemble vs All Single Detectors")
            st.dataframe(pd.DataFrame(ev["ensemble_vs_single_detectors_test_table"]), width="stretch", hide_index=True)
        if ev.get("supervised_reference"):
            st.subheader("Supervised Reference (`ml_lgbm_supervised` — Not in Ensemble)")
            st.json(ev["supervised_reference"])
        if ev.get("semi_supervised_detectors"):
            st.subheader("HDFS Semi-Supervised Detectors (Normal-Only Train Fit)")
            st.dataframe(pd.DataFrame(ev["semi_supervised_detectors"]), width="stretch", hide_index=True)
    elif ds == "openstack" and ab.get("descriptive_test_outcomes_NOT_used_for_selection"):
        st.subheader("OpenStack Descriptive Test Outcomes (Not Used for Selection)")
        st.json(ab["descriptive_test_outcomes_NOT_used_for_selection"])
    elif ds == "apache" and ev.get("flagged_window_rate_by_split"):
        st.subheader("Apache Flagged-Window Rate by Split")
        st.json(ev["flagged_window_rate_by_split"])
        if ev.get("high_flagged_rate_analysis"):
            st.warning("Val/Test flagged-window rate > 10% analysis:")
            st.json(ev["high_flagged_rate_analysis"])
    elif ds == "linux" and ev.get("stability_warnings_and_recommendations"):
        st.subheader("Linux Model Stability & Recommendations")
        st.json(ev["stability_warnings_and_recommendations"])


def main() -> None:
    st.sidebar.title("LogPulse DAHAD")
    page = st.sidebar.radio(
        "Navigation",
        [
            "Overview",
            "Day 1 Checkpoint & Insights",
            "Service Distribution",
            "Metric Trends",
            "Anomaly Timeline",
            "Anomaly Detail with Evidence",
            "Evaluation & Rules",
            "Test Live Input",
            "RCA",
            "Risk Board",
            "Recommendations",
            "Advisor Chat",
            "Model Comparison",
        ],
    )
    ds = st.sidebar.selectbox("Dataset", DATASETS, format_func=lambda x: DS_LABELS[x])

    if page == "Overview":
        page_overview()
    elif page == "Day 1 Checkpoint & Insights":
        page_day1_insights(ds)
    elif page == "Service Distribution":
        page_service_distribution(ds)
    elif page == "Metric Trends":
        page_metric_trends(ds)
    elif page == "Anomaly Timeline":
        page_anomaly_timeline(ds)
    elif page == "Anomaly Detail with Evidence":
        page_anomaly_detail(ds)
    elif page == "Evaluation & Rules":
        page_evaluation(ds)
    elif page == "Test Live Input":
        page_live_tester()
    elif page == "RCA":
        page_rca(ds)
    elif page == "Risk Board":
        page_risk_board(ds)
    elif page == "Recommendations":
        page_recommendations(ds)
    elif page == "Advisor Chat":
        page_advisor_chat(ds)
    elif page == "Model Comparison":
        page_model_comparison(ds)


if __name__ == "__main__":
    main()
