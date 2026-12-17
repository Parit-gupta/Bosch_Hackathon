"""Component A: Dataset Analyzer — O(1)/bounded inspection + dynamic worker & chunk allocation."""
from __future__ import annotations

import math
from pathlib import Path

from ... import sysinfo
from .. import reader
from .models import DatasetPlan, FilePlan


# Relative complexity weights assigned to different log formats.
# More complex formats receive a higher weight during worker allocation.
DOMAIN_COMPLEXITY = {
    "hdfs": 1.0,
    "bgl": 1.05,
    "syslog": 1.1,
    "openstack": 1.25,
    "csv": 1.3,
    "jsonl": 1.35,
    "generic": 1.45,
}

# Human-readable labels used to represent the detected log formats.
DOMAIN_LABEL = {
    "hdfs": "HDFS",
    "openstack": "OpenStack",
    "bgl": "BGL",
    "syslog": "Linux/Syslog",
    "jsonl": "JSONL",
    "csv": "CSV",
    "generic": "Generic",
}


def _sample_stats(path: Path, sniff_lines: int) -> tuple[float, int, str | None]:
    """Read at most `sniff_lines` lines to estimate average bytes/line and grab CSV header if any."""

    # Initialize counters for estimating the average line size.
    total_bytes = 0
    count = 0

    # Store the first non-empty line, which can be used as the CSV header.
    first_non_empty: str | None = None

    # Open the file using the reader's text-opening utility.
    # This also supports compressed files and different text encodings.
    with reader._open_text(path) as f:
        for raw in f:

            # Count the encoded byte size of each sampled line.
            total_bytes += len(raw.encode("utf-8", errors="replace"))

            # Remove newline characters without modifying the remaining content.
            s = raw.rstrip("\r\n")

            # Ignore empty or whitespace-only lines when counting meaningful lines.
            if s.strip():

                # Capture the first non-empty line for possible CSV header detection.
                if first_non_empty is None:
                    first_non_empty = s

                count += 1

            # Stop sampling after reaching the configured number of non-empty lines.
            if count >= sniff_lines:
                break

    # Estimate average bytes per non-empty line.
    # Use a fallback estimate when the sample contains no non-empty lines.
    avg = (total_bytes / count) if count else 180.0

    # Enforce a minimum average line size to avoid unrealistic estimates.
    return max(24.0, avg), count, first_non_empty


def analyze_dataset(path: Path, settings: dict, workers_override: int | None = None) -> DatasetPlan:
    """Inspect files without loading them into memory; choose sequential vs parallel mode, workers, and chunk size."""

    # Normalize the input into a Path object.
    path = Path(path)

    # Read ingestion and parallel-processing configurations.
    ingest_cfg = settings.get("ingest") or {}
    pcfg = settings.get("parallel") or {}

    # Configure how many lines are inspected when identifying file formats.
    sniff_lines = int(ingest_cfg.get("sniff_lines", 200))

    # Determine the dataset root directory.
    # If the input is a single file, its parent directory becomes the root.
    root = path if path.is_dir() else path.parent

    # Store the analysis plan for each discovered file.
    file_plans: list[FilePlan] = []

    # Track the unique log domains detected in the dataset.
    domains: list[str] = []

    # Maintain dataset-level size and workload estimates.
    total_bytes = 0
    estimated_lines = 0
    weighted_complexity = 0.0

    # ---------------------------------------------------------
    # Step 1: Discover and inspect dataset files.
    # ---------------------------------------------------------

    # List available files without loading their complete contents into memory.
    for fp in reader.list_files(path) if path.exists() else []:

        # Determine the relative path of the current file.
        rel = fp.name if path.is_file() else fp.relative_to(root).as_posix()

        # Extract the file stem and check whether the file is gzip-compressed.
        stem = reader._stem(fp)
        is_gz = fp.suffix.lower() == ".gz"

        # Skip companion files and file types that are not supported as log inputs.
        if fp.name.endswith(reader.COMPANION_SUFFIXES) or fp.suffix.lower() in reader.SKIP_SUFFIXES:
            file_plans.append(FilePlan(fp, rel, stem, "skipped", None, 0, 0, 0.0, is_gz, False, True, "not a log file"))
            continue

        # Label files are reserved for evaluation and must never enter log analysis.
        if reader.LABEL_NAME_RE.search(fp.name):
            file_plans.append(FilePlan(fp, rel, stem, "skipped", None, 0, 0, 0.0, is_gz, False, True,
                                       "label file: evaluation only, never analysed"))
            continue

        # Retrieve the file size. Skip the file if its metadata cannot be accessed.
        try:
            size = fp.stat().st_size
        except OSError as e:
            file_plans.append(FilePlan(fp, rel, stem, "skipped", None, 0, 0, 0.0, is_gz, False, True, f"unreadable: {e}"))
            continue

        # Empty files do not contain any useful log records.
        if size == 0:
            file_plans.append(FilePlan(fp, rel, stem, "skipped", None, 0, 0, 0.0, is_gz, False, True, "empty file"))
            continue

        # -----------------------------------------------------
        # Step 2: Identify file encoding and log format.
        # -----------------------------------------------------

        try:
            # Read only the initial bytes to inspect the file's encoding and type.
            head = reader._head_bytes(fp)

            # Check whether the file uses UTF-16 encoding.
            is_utf16 = reader._is_utf16(head)

            # A null byte in a non-UTF-16 file is treated as an indication
            # that the file may be binary rather than a readable log file.
            if not is_utf16 and b"\x00" in head:
                file_plans.append(FilePlan(fp, rel, stem, "skipped", None, size, 0, 0.0, is_gz, False, True, "binary file"))
                continue

            # Detect the file format using a limited sample of its contents.
            fmt = reader.sniff(fp, sniff_lines)

            # Estimate average line size and retrieve the first non-empty line.
            avg_b, sample_n, first_line = _sample_stats(fp, sniff_lines)

        except OSError as e:
            # Skip files that cannot be inspected because of read errors.
            file_plans.append(FilePlan(fp, rel, stem, "skipped", None, size, 0, 0.0, is_gz, False, True, f"unreadable: {e}"))
            continue

        # -----------------------------------------------------
        # Step 3: Estimate dataset size and number of log lines.
        # -----------------------------------------------------

        # Compressed files are estimated to have approximately five times
        # their compressed size after decompression.
        effective_bytes = size * 5 if is_gz else size

        # If the sample is smaller than the configured sniff limit,
        # use the sampled line count. Otherwise, estimate the total lines
        # using the effective file size and average line size.
        est_lines = sample_n if sample_n < sniff_lines else max(sample_n, int(math.ceil(effective_bytes / avg_b)))

        # Convert the detected format into a human-readable domain label.
        dom = DOMAIN_LABEL.get(fmt.name, fmt.name)

        # Maintain a list of unique domains present in the dataset.
        if dom not in domains:
            domains.append(dom)

        # Preserve the first non-empty line as the CSV header when applicable.
        csv_hdr = first_line if fmt.name == "csv" else None

        # Create a file-level processing plan containing its metadata,
        # estimated workload, encoding information, and detected format.
        file_plans.append(FilePlan(
            path=fp, rel_path=rel, stem=stem, format_name=fmt.name, csv_header=csv_hdr,
            size_bytes=size, estimated_lines=est_lines, avg_line_bytes=avg_b,
            is_compressed=is_gz, is_utf16=is_utf16, skipped=False, domain=dom,
        ))

        # Update dataset-wide statistics using this file's estimates.
        total_bytes += effective_bytes
        estimated_lines += est_lines

        # Add the format-weighted workload to the overall complexity estimate.
        weighted_complexity += est_lines * DOMAIN_COMPLEXITY.get(fmt.name, 1.2)

    # ---------------------------------------------------------
    # Step 4: Calculate dataset complexity and system resources.
    # ---------------------------------------------------------

    # Calculate average workload complexity per estimated log line.
    # Default to 1.0 when there are no estimated lines.
    complexity = (weighted_complexity / estimated_lines) if estimated_lines else 1.0

    # Retrieve available CPU cores and currently available system memory.
    cpus = sysinfo.cpu_count()
    avail_mem = sysinfo.available_memory_mb()

    # ---------------------------------------------------------
    # Step 5: Load parallel-processing configuration.
    # ---------------------------------------------------------

    # Determine whether parallel processing is enabled.
    enabled = bool(pcfg.get("enabled", True))

    # Configure the minimum and maximum number of workers.
    min_workers = max(1, int(pcfg.get("min_workers", 1)))
    cfg_max_workers = int(pcfg.get("max_workers") or max(1, cpus - 1))
    max_workers = max(min_workers, min(cfg_max_workers, cpus))

    # Define the minimum dataset size required to consider parallel execution.
    min_bytes = int(pcfg.get("min_bytes_for_parallel", 2_097_152))
    min_lines = int(pcfg.get("min_lines_for_parallel", 5_000))

    # Configure the target number of lines per chunk.
    cfg_chunk_lines = max(10, int(pcfg.get("chunk_lines", 50_000)))

    # Configure the maximum allowed chunk size in bytes.
    max_chunk_bytes = max(2_048, int(pcfg.get("max_chunk_bytes", 16_777_216)))

    # Set the memory budget available to the parallel-processing engine.
    mem_budget_mb = max(128.0, float(pcfg.get("memory_budget_mb", 1024)))

    # If system memory information is available, restrict the configured
    # budget to at most 50% of currently available memory.
    if avail_mem is not None:
        mem_budget_mb = min(mem_budget_mb, max(128.0, avail_mem * 0.5))

    # An explicit worker override takes priority over the configured worker count.
    explicit = workers_override if workers_override is not None else pcfg.get("workers")

    # Keep only files that passed the inspection and validation checks.
    active_files = [f for f in file_plans if not f.skipped]

    # ---------------------------------------------------------
    # Step 6: Handle datasets with no usable log files.
    # ---------------------------------------------------------

    # If no active files remain, return a sequential plan with zero workload.
    if not active_files:
        return DatasetPlan(path, file_plans, 0, 0, domains, complexity, "sequential", 1,
                           cfg_chunk_lines, max_chunk_bytes, "no active log files", cpus, avail_mem)

    # If parallel processing is disabled and there is no explicit override,
    # use sequential processing.
    if not enabled and workers_override is None:
        return DatasetPlan(path, file_plans, total_bytes, estimated_lines, domains, complexity, "sequential", 1,
                           cfg_chunk_lines, max_chunk_bytes, "parallel engine disabled in settings", cpus, avail_mem)

    # ---------------------------------------------------------
    # Step 7: Handle explicitly requested worker counts.
    # ---------------------------------------------------------

    if explicit is not None:

        # Ensure that the requested worker count is at least one.
        req = max(1, int(explicit))

        # An explicit request for one worker means sequential execution.
        if req <= 1:
            return DatasetPlan(path, file_plans, total_bytes, estimated_lines, domains, complexity, "sequential", 1,
                               cfg_chunk_lines, max_chunk_bytes, "explicit workers=1 (sequential)", cpus, avail_mem)

        # Use the explicitly requested worker count.
        workers = min(req, max(req, cpus))

        # Ensure at least `workers` chunks when explicit workers > 1 is requested
        # (useful for tests & benchmarks).
        # Reduce chunk size according to the estimated workload so that
        # enough chunks can be generated for parallel execution.
        chunk_lines = max(10, min(cfg_chunk_lines, max(10, math.ceil(estimated_lines / max(workers * 2, 1)))))

        # Estimate average bytes per line, enforcing a minimum value.
        avg_line = max(48.0, total_bytes / max(1, estimated_lines))

        # Calculate the chunk size in bytes while respecting the configured maximum.
        chunk_bytes = max(2_048, min(max_chunk_bytes, int(chunk_lines * avg_line)))

        # Return a parallel plan using the explicitly requested worker count.
        return DatasetPlan(path, file_plans, total_bytes, estimated_lines, domains, complexity, "parallel", workers,
                           chunk_lines, chunk_bytes, f"explicit workers={workers}", cpus, avail_mem)

    # ---------------------------------------------------------
    # Step 8: Decide whether the dataset is large enough for parallel execution.
    # ---------------------------------------------------------

    # Small dataset fast path: avoid process-spawn overhead when sequential is faster.
    # Both the estimated byte size and line count must be below their thresholds.
    if total_bytes < min_bytes and estimated_lines < min_lines:
        return DatasetPlan(path, file_plans, total_bytes, estimated_lines, domains, complexity, "sequential", 1,
                           cfg_chunk_lines, max_chunk_bytes,
                           f"small dataset ({estimated_lines:,} est. lines, {total_bytes / 1024:.0f} KB < threshold)",
                           cpus, avail_mem)

    # ---------------------------------------------------------
    # Step 9: Dynamically allocate workers based on system resources.
    # ---------------------------------------------------------

    # Estimate the maximum workers supported by the memory budget.
    # Approximately 120 MB is reserved for each worker.
    mem_capped_workers = max(1, int(mem_budget_mb // 120.0))

    # Estimate the number of workers needed based on workload complexity
    # and the configured chunk size.
    # The calculation aims to provide at least two chunks per worker.
    size_capped_workers = max(1, int(math.ceil((estimated_lines * complexity) / max(5_000, cfg_chunk_lines * 0.6))))

    # Select the worker count while respecting:
    # - Minimum configured workers.
    # - Maximum configured workers.
    # - Available memory.
    # - Estimated workload size.
    # - CPU availability, reserving one CPU where possible.
    workers = max(min_workers, min(max_workers, mem_capped_workers, size_capped_workers, max(1, cpus - 1)))

    # Check how many files can be split safely across workers.
    # Compressed and UTF-16 files are treated as non-splittable here.
    splittable = sum(1 for f in active_files if not f.is_compressed and not f.is_utf16)

    # If there are no splittable files, restrict workers to the number of active files.
    if splittable == 0:
        workers = min(workers, len(active_files))

    # If adaptive allocation selects only one worker, use sequential execution.
    if workers <= 1:
        return DatasetPlan(path, file_plans, total_bytes, estimated_lines, domains, complexity, "sequential", 1,
                           cfg_chunk_lines, max_chunk_bytes, "adaptive allocation chose 1 worker", cpus, avail_mem)

    # ---------------------------------------------------------
    # Step 10: Calculate memory-aware chunk sizes.
    # ---------------------------------------------------------

    # Estimate the maximum memory allowance for an individual chunk.
    # The calculation reserves space for multiple in-flight chunks per worker.
    max_mb_per_chunk = max(2.0, mem_budget_mb / max(4.0, workers * 4.0))

    # Recalculate average bytes per line for chunk-size estimation.
    avg_line = max(48.0, total_bytes / max(1, estimated_lines))

    # Estimate the maximum chunk size in bytes.
    # A factor of approximately 4 accounts for Python object memory expansion
    # compared with the original input data.
    mem_chunk_bytes = int(max_mb_per_chunk * 1024 * 1024 / 4.0)

    # Determine the target chunk size while respecting:
    # - A minimum chunk size.
    # - The configured maximum chunk size.
    # - The memory-based chunk limit.
    # - The configured target number of lines per chunk.
    target_chunk_bytes = max(262_144, min(max_chunk_bytes, mem_chunk_bytes, int(cfg_chunk_lines * avg_line)))

    # Calculate a balanced chunk size so that the dataset can provide
    # approximately two chunks per worker for effective scheduling.
    balanced_bytes = max(65_536, int(math.ceil(total_bytes / max(workers * 2, 1))))

    # Select the smaller of the target and balanced chunk sizes.
    # Use the target size directly if the dataset has no estimated bytes.
    chunk_bytes = min(target_chunk_bytes, balanced_bytes) if total_bytes > 0 else target_chunk_bytes

    # Convert the selected chunk size from bytes into an estimated line count.
    # Enforce a minimum of 500 lines per chunk.
    chunk_lines = max(500, int(chunk_bytes / avg_line))

    # ---------------------------------------------------------
    # Step 11: Build and return the final parallel execution plan.
    # ---------------------------------------------------------

    # Record why the adaptive allocator selected this configuration.
    # This information can be used for diagnostics and performance reporting.
    reason = (f"adaptive: {workers} workers (CPUs={cpus}, availRAM={avail_mem} MB, "
              f"est_lines={estimated_lines:,}, complexity={complexity:.2f})")

    # Return the completed dataset plan containing:
    # - File-level inspection results.
    # - Total estimated dataset size and line count.
    # - Detected domains and workload complexity.
    # - Execution mode and worker count.
    # - Selected chunk size in lines and bytes.
    # - Allocation reason and available system resources.
    return DatasetPlan(path, file_plans, total_bytes, estimated_lines, domains, complexity, "parallel", workers,
                       chunk_lines, chunk_bytes, reason, cpus, avail_mem)