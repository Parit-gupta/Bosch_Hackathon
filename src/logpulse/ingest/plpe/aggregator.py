"""Components D & E: Result Aggregator + Centralized Deterministic Drain3 Coordinator.

Collects worker-scoped Parquet chunks in strict deterministic (file_index, chunk_id) order,
feeds pre-masked content through a single centralized DrainMiner (guaranteeing bit-for-bit
identical template IDs, frequencies, timestamps, and session sequences vs sequential execution),
and writes into DuckDB via the single writer connection.
"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq

from ... import schema
from .. import reader
from ..drain import DrainMiner
from .models import ChunkResult, ChunkSpec, DatasetPlan

# Fetch the expected column definitions for the events and metrics tables.
# These ensure that only the required columns are inserted into DuckDB.
EVENT_COLS = schema.columns("events")
METRIC_COLS = schema.columns("metrics")


def _insert_arrow(con, table_name: str, arrow_table: pa.Table, cols: list[str]) -> int:
    # Skip insertion if the Arrow table is missing or contains no records.
    if arrow_table is None or arrow_table.num_rows == 0:
        return 0

    # Select only the columns that belong to the target DuckDB table.
    selected = arrow_table.select(cols)

    # Register the Arrow table as a temporary relation in DuckDB.
    con.register("_lp_arrow_in", selected)
    try:
        # Construct the INSERT query using the selected column names.
        col_sql = ", ".join(cols)
        con.execute(f"INSERT INTO {table_name} ({col_sql}) SELECT {col_sql} FROM _lp_arrow_in")
    finally:
        # Always unregister the temporary relation, even if insertion fails.
        con.unregister("_lp_arrow_in")

    # Return the number of rows successfully submitted for insertion.
    return selected.num_rows


def aggregate_chunks(
    plan: DatasetPlan,
    expected_chunks: list[ChunkSpec],
    results: list[ChunkResult],
    ctx,
) -> tuple[dict[str, Any], float, float]:
    """Deterministically merge worker Parquet outputs into DuckDB.

    Returns (dataset_profile, drain_seconds, total_aggregation_seconds).
    """
    # Start measuring the total aggregation execution time.
    t_agg0 = time.perf_counter()

    # ---------------------------------------------------------
    # Step 1: Verify that all expected chunks have been produced.
    # ---------------------------------------------------------

    # Extract the IDs of all chunks that were expected from the distributor.
    expected_ids = [c.chunk_id for c in expected_chunks]

    # Build a lookup dictionary to access each worker result using its chunk ID.
    by_id: dict[int, ChunkResult] = {}
    for r in results:
        # Duplicate chunk IDs could cause data to be processed incorrectly.
        if r.chunk_id in by_id:
            raise RuntimeError(f"Duplicate chunk result detected for chunk_id={r.chunk_id}")
        by_id[r.chunk_id] = r

    # Identify chunks that were expected but not returned by any worker.
    missing = [cid for cid in expected_ids if cid not in by_id]
    if missing:
        # Stop aggregation rather than silently producing an incomplete dataset.
        raise RuntimeError(f"Missing chunk results during aggregation: {missing}")

    # ---------------------------------------------------------
    # Step 2: Establish deterministic processing order.
    # ---------------------------------------------------------

    # Sort results first by original file order and then by chunk order.
    # This ensures that Drain3 receives log messages in the same order
    # as sequential processing, regardless of worker completion order.
    ordered_results = sorted(results, key=lambda r: (r.file_index, r.chunk_id))

    # ---------------------------------------------------------
    # Step 3: Initialize the centralized Drain3 miner.
    # ---------------------------------------------------------

    # Load Drain3 configuration parameters from the application settings.
    dcfg = ctx.settings["drain"]

    # Create exactly one centralized DrainMiner for the entire aggregation.
    # Workers have already performed masking, so pre_masked=True prevents
    # the centralized miner from applying the masking process again.
    miner = DrainMiner(dcfg["sim_th"], dcfg["depth"], dcfg["max_children"], pre_masked=True)

    # Track the time spent specifically on Drain3 template assignment.
    drain_seconds = 0.0

    # ---------------------------------------------------------
    # Step 4: Prepare per-file processing statistics.
    # ---------------------------------------------------------

    # Maintain file information in the original dataset discovery order.
    files_info: list[dict[str, Any]] = []

    # Create a lookup from relative file paths to their statistics entries.
    info_by_rel: dict[str, dict[str, Any]] = {}

    for fp in plan.files:
        # Initialize counters for every file, including files that were skipped.
        entry = {
            "file": fp.rel_path,
            "format": "skipped" if fp.skipped else fp.format_name,
            "lines": 0,
            "events": 0,
            "continuation": 0,
            "skipped": 0,
            "blank": 0,
            "truncated": 0,
            "ts_found": 0,
            "note": fp.skip_note,
        }

        # Append the entry to preserve the original file ordering.
        files_info.append(entry)

        # Store the entry for efficient updates while processing chunks.
        info_by_rel[fp.rel_path] = entry

    # ---------------------------------------------------------
    # Step 5: Read worker outputs and aggregate them.
    # ---------------------------------------------------------

    # Process one Parquet chunk at a time instead of loading all chunks
    # into memory. This keeps memory usage bounded.
    # The centralized Drain3 miner and DuckDB writer preserve deterministic
    # processing and avoid concurrent writes to the database.
    for res in ordered_results:

        # Retrieve the statistics entry associated with the current file.
        fi = info_by_rel[res.rel_path]

        # Accumulate the processing statistics reported by this worker.
        fi["lines"] += res.lines
        fi["events"] += res.events
        fi["continuation"] += res.continuation
        fi["skipped"] += res.skipped
        fi["blank"] += res.blank
        fi["truncated"] += res.truncated
        fi["ts_found"] += res.ts_found

        # -----------------------------------------------------
        # Step 5A: Process event records.
        # -----------------------------------------------------

        # Check whether the worker produced an event Parquet file
        # and whether that file is still available.
        if res.events_path and Path(res.events_path).exists():

            # Load the current worker's event records into an Arrow table.
            ev_table = pq.read_table(res.events_path)

            if ev_table.num_rows > 0:

                # Start measuring the time spent assigning Drain3 templates.
                t_d0 = time.perf_counter()

                # Retrieve the content that workers already masked.
                # Converting to a Python list allows sequential processing
                # through the centralized Drain3 miner.
                masked_list = ev_table.column("masked_content").to_pylist()

                # Assign canonical template IDs in deterministic row order.
                # A single miner ensures that all chunks share the same
                # Drain3 clustering state.
                tids = [miner.add(m or "") for m in masked_list]

                # Accumulate the Drain3 processing duration.
                drain_seconds += time.perf_counter() - t_d0

                # Attach the generated template IDs to the event records.
                # The temporary masked_content column is not part of the
                # final event schema because _insert_arrow selects EVENT_COLS.
                ev_table = ev_table.append_column("template_id", pa.array(tids, type=pa.string()))

                # Insert the event records into DuckDB through the
                # centralized single-writer connection.
                _insert_arrow(ctx.con, "events", ev_table, EVENT_COLS)

        # -----------------------------------------------------
        # Step 5B: Process metric records.
        # -----------------------------------------------------

        # Check whether the worker produced a metrics Parquet file.
        if res.metrics_path and Path(res.metrics_path).exists():

            # Load the worker's metric records into an Arrow table.
            met_table = pq.read_table(res.metrics_path)

            if met_table.num_rows > 0:

                # Insert metrics into DuckDB using only the expected
                # metrics table columns.
                _insert_arrow(ctx.con, "metrics", met_table, METRIC_COLS)

    # ---------------------------------------------------------
    # Step 6: Finalize timestamps and template metadata.
    # ---------------------------------------------------------

    # Fill or normalize event timestamps after all event records are inserted.
    reader._fill_timestamps(ctx)

    # Build the final template table and associated statistics using
    # the centralized Drain3 miner's completed clustering state.
    reader._build_templates(ctx.con, miner)

    # Generate the final dataset profile using the accumulated file statistics.
    profile = reader._profile(ctx, files_info)

    # Calculate the total time spent in the aggregation function.
    agg_seconds = time.perf_counter() - t_agg0

    # Return the dataset profile, Drain3 execution time,
    # and total aggregation execution time.
    return profile, round(drain_seconds, 4), round(agg_seconds, 4)