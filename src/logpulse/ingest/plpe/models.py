"""Data models for the Parallel Log Processing Engine (PLPE)."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


# ---------------------------------------------------------
# FilePlan: Stores metadata and inspection results for one file.
# ---------------------------------------------------------

@dataclass
class FilePlan:
    # Absolute or relative filesystem path of the input file.
    path: Path

    # File path relative to the dataset's root directory.
    rel_path: str

    # Filename without its extension.
    stem: str

    # Detected file format, such as HDFS, CSV, JSONL or Syslog.
    format_name: str

    # CSV column header, when the file is identified as CSV.
    csv_header: str | None

    # Original file size in bytes.
    size_bytes: int

    # Estimated number of log lines based on bounded sampling.
    estimated_lines: int

    # Estimated average size of a log line in bytes.
    avg_line_bytes: float

    # Indicates whether the file is compressed.
    is_compressed: bool

    # Indicates whether the file uses UTF-16 encoding.
    is_utf16: bool

    # Indicates whether the file should be excluded from processing.
    skipped: bool = False

    # Explains why a file was skipped, if applicable.
    skip_note: str | None = None

    # Human-readable domain associated with the file.
    domain: str = "generic"


# ---------------------------------------------------------
# DatasetPlan: Stores the complete dataset-level execution plan.
# ---------------------------------------------------------

@dataclass
class DatasetPlan:
    # Original input file or directory supplied to the analyzer.
    input_path: Path

    # Collection of FilePlan objects describing discovered files.
    files: list[FilePlan]

    # Estimated total dataset size in bytes.
    total_bytes: int

    # Estimated total number of log lines across active files.
    estimated_lines: int

    # Unique log domains detected in the dataset.
    domains: list[str]

    # Average workload complexity calculated from domain weights.
    complexity_score: float

    # Selected processing mode: sequential or parallel.
    mode: str  # "sequential" | "parallel"

    # Number of workers selected by the dataset analyzer.
    workers: int

    # Target number of log lines assigned to each chunk.
    chunk_lines: int

    # Target maximum chunk size in bytes.
    chunk_bytes: int

    # Explanation of why the processing configuration was selected.
    reason: str

    # Number of CPU cores available on the system.
    cpu_count: int

    # Available system memory in MB, if the information is accessible.
    available_memory_mb: float | None

    def to_dict(self) -> dict[str, Any]:
        """Convert the dataset plan into a JSON-serializable dictionary."""

        # Return the main dataset metadata and execution configuration.
        # Path objects are converted into strings for serialization.
        return {
            "input_path": str(self.input_path),

            # Count all discovered files, including skipped files.
            "n_files": len(self.files),

            # Count files eligible for processing.
            "active_files": sum(1 for f in self.files if not f.skipped),

            # Count files excluded during dataset inspection.
            "skipped_files": sum(1 for f in self.files if f.skipped),

            "total_bytes": self.total_bytes,
            "estimated_lines": self.estimated_lines,
            "domains": self.domains,

            # Round complexity for cleaner reporting.
            "complexity_score": round(self.complexity_score, 3),

            # Include the selected execution strategy and allocation details.
            "mode": self.mode,
            "workers": self.workers,
            "chunk_lines": self.chunk_lines,
            "chunk_bytes": self.chunk_bytes,

            # Include the reason behind the selected configuration.
            "reason": self.reason,

            # Include the system resources considered during allocation.
            "cpu_count": self.cpu_count,
            "available_memory_mb": self.available_memory_mb,
        }


# ---------------------------------------------------------
# ChunkSpec: Describes exactly which portion of a file a worker processes.
# ---------------------------------------------------------

@dataclass
class ChunkSpec:
    # Globally unique identifier assigned to this chunk.
    chunk_id: int

    # Original index of the file within the dataset plan.
    file_index: int

    # Full filesystem path of the source file.
    file_path: str

    # Dataset-relative path of the source file.
    rel_path: str

    # Filename without its extension.
    stem: str

    # Detected format used by the worker to parse the chunk.
    format_name: str

    # CSV header required by the CSV parser, when applicable.
    csv_header: str | None

    # Starting byte offset of this chunk in the source file.
    byte_start: int

    # Ending byte offset of this chunk.
    # None means the worker reads until EOF.
    # This is used for .gz, UTF-16 and whole-file chunks.
    byte_end: int | None

    # Original 1-based line number at which this chunk begins.
    start_line_no: int

    # Indicates whether the source file is compressed.
    is_compressed: bool

    # Indicates whether the source file uses UTF-16 encoding.
    is_utf16: bool

    # Maximum number of characters allowed for an individual log line.
    max_line_chars: int

    # Original source file size in bytes.
    file_size: int

    # File modification timestamp in nanoseconds.
    # This helps identify whether the source file has changed.
    file_mtime_ns: int

    # Directory where this worker should write its output files.
    output_dir: str

    def fingerprint(self) -> dict[str, Any]:
        """Generate a compact fingerprint identifying the chunk's source range."""

        # Return the important source and boundary metadata.
        # This information can be used for checkpoint validation
        # and detecting changes to previously processed input files.
        return {
            "chunk_id": self.chunk_id,
            "rel_path": self.rel_path,
            "format_name": self.format_name,
            "byte_start": self.byte_start,
            "byte_end": self.byte_end,
            "start_line_no": self.start_line_no,
            "file_size": self.file_size,
            "file_mtime_ns": self.file_mtime_ns,
        }

    def to_dict(self) -> dict[str, Any]:
        """Convert the complete chunk specification into a dictionary."""

        # asdict recursively converts the dataclass fields into dictionary data.
        return asdict(self)


# ---------------------------------------------------------
# ChunkResult: Stores the output and execution statistics of a worker.
# ---------------------------------------------------------

@dataclass
class ChunkResult:
    # Unique identifier of the processed chunk.
    chunk_id: int

    # Index of the original source file.
    file_index: int

    # Dataset-relative path of the processed file.
    rel_path: str

    # Format used to parse the chunk.
    format_name: str

    # Path to the worker-generated Parquet file containing event records.
    events_path: str | None

    # Path to the worker-generated Parquet file containing metric records.
    metrics_path: str | None

    # Total number of source lines processed by the worker.
    lines: int

    # Number of actual log events extracted.
    events: int

    # Number of continuation lines encountered.
    continuation: int

    # Number of lines skipped during parsing.
    skipped: int

    # Number of blank lines encountered.
    blank: int

    # Number of lines truncated because they exceeded the configured limit.
    truncated: int

    # Number of events for which timestamps were successfully identified.
    ts_found: int

    # Time spent parsing this chunk, measured in seconds.
    parse_seconds: float

    # Indicates whether the result was recovered from an existing checkpoint.
    from_checkpoint: bool = False

    # Number of retry attempts associated with this chunk.
    retries: int = 0

    # Process ID of the worker that handled this chunk.
    worker_pid: int | None = None

    def to_dict(self) -> dict[str, Any]:
        """Convert worker execution results into a dictionary."""

        # Serialize all result fields, including execution statistics
        # and optional checkpoint/retry information.
        return asdict(self)


# ---------------------------------------------------------
# ValidationReport: Stores the results of PLPE validation checks.
# ---------------------------------------------------------

@dataclass
class ValidationReport:
    # Overall validation status.
    # True indicates that the required validation checks passed.
    ok: bool

    # Individual validation check results.
    # Each key identifies a check and its boolean value indicates success or failure.
    checks: dict[str, bool] = field(default_factory=dict)

    # List of validation errors that need attention.
    errors: list[str] = field(default_factory=list)

    # Non-fatal validation observations.
    warnings: list[str] = field(default_factory=list)

    # Total time spent performing validation, measured in seconds.
    validation_seconds: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        """Convert the validation report into a dictionary."""

        # Serialize the overall status, individual checks, errors,
        # warnings and validation execution time.
        return asdict(self)


# ---------------------------------------------------------
# PLPEMetrics: Stores performance and execution statistics for the engine.
# ---------------------------------------------------------

@dataclass
class PLPEMetrics:
    # Execution mode selected by the dataset analyzer.
    mode: str

    # Number of workers used during processing.
    workers: int

    # Total number of source records processed.
    total_records: int

    # Total number of extracted log events.
    total_events: int

    # Total number of chunks generated by the distributor.
    total_chunks: int

    # Number of chunks successfully completed.
    completed_chunks: int

    # Number of chunks that failed processing.
    failed_chunks: int

    # Number of chunks that required retry attempts.
    retried_chunks: int

    # Number of chunks successfully resumed from checkpoints.
    resumed_chunks: int

    # Time spent inspecting and planning the dataset.
    analyze_seconds: float

    # Time spent generating chunk specifications.
    distribute_seconds: float

    # Total time spent parsing chunks across workers.
    parse_seconds: float

    # Average parsing time per chunk.
    avg_chunk_parse_seconds: float

    # Time spent assigning Drain3 templates during aggregation.
    drain_seconds: float

    # Total time spent aggregating worker outputs into DuckDB.
    aggregation_seconds: float

    # Time spent validating the final processing results.
    validation_seconds: float

    # Overall PLPE execution time.
    total_seconds: float

    # Processing throughput measured in records per second.
    records_per_second: float

    # Peak memory consumption in MB, if available.
    peak_memory_mb: float | None

    # Average CPU utilization percentage, if available.
    cpu_utilization_pct: float | None

    def to_dict(self) -> dict[str, Any]:
        """Convert PLPE performance metrics into a dictionary."""

        # Serialize all performance measurements and execution statistics.
        # This representation can be used for logging, reporting and API responses.
        return asdict(self)