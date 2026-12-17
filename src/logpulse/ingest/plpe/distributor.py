"""Component B: Chunk Distributor — splits datasets into exact, multiline-safe chunks with stable line numbers."""
from __future__ import annotations

from pathlib import Path
import re

from ..formats import GENERIC, KNOWN, Format, csv_format, generic
from .models import ChunkSpec, DatasetPlan, FilePlan

# Size of each binary block read while scanning large files.
# Reading in fixed-size blocks avoids loading the entire file into memory.
SCAN_BLOCK = 1024 * 1024  # 1 MB streaming binary scan block

# Patterns used to identify continuation lines belonging to a previous log event.
# These include indented lines, stack traces, exception causes and similar formats.
CONTINUATION_RE = re.compile(r"^(\s+\S|at\s|Caused by:|\.\.\.\s*\d+\s+more|Traceback \(|\s*File \")")


def resolve_format(format_name: str, csv_header: str | None) -> Format:
    """Resolve the appropriate parser for a detected file format."""

    # Search the predefined formats first.
    for f in KNOWN:
        if f.name == format_name:
            return f

    # CSV parsing may require the header to identify the correct columns.
    # Attempt to create a CSV-specific parser when a header is available.
    if format_name == "csv" and csv_header:
        c = csv_format(csv_header)
        if c is not None:
            return c

    # Fall back to the generic parser when no specialized parser is available.
    return GENERIC


def _is_continuation(line: str, fmt: Format) -> bool:
    """Mirror reader.py's exact continuation rule so chunk splits never separate stack traces from their parent event."""

    # Blank lines are treated as continuation lines.
    if not line.strip():
        return True

    # Parse the current line using the detected format.
    rec = fmt.parse(line, "chunk")

    # If the parser identifies a valid event header, this line starts a new event.
    if rec is not None and rec.get("header"):
        return False

    # Handle lines that could not be parsed or were processed using the generic format.
    if rec is None or (fmt is GENERIC and rec["ts"] is None):

        # Use the existing parsed record when available;
        # otherwise, attempt to interpret the line using the generic parser.
        g = rec or generic(line, "chunk")

        # A line without a timestamp is considered a continuation when:
        # - It belongs to a non-generic format, or
        # - It matches one of the known continuation patterns.
        if g["ts"] is None and (fmt is not GENERIC or CONTINUATION_RE.match(line)):
            return True

    # If none of the continuation conditions match, treat the line as a new event.
    return False


def _split_seekable_file(fp: FilePlan, file_index: int, chunk_bytes: int, max_line_chars: int,
                         output_dir: Path, next_chunk_id: int) -> list[ChunkSpec]:
    """Compute exact (byte_start, byte_end, start_line_no) spans using bounded streaming I/O."""

    # Retrieve file metadata needed to define and validate chunk boundaries.
    stat = fp.path.stat()
    file_size = stat.st_size
    mtime_ns = stat.st_mtime_ns

    # If the file already fits within the configured chunk size,
    # create a single chunk covering the complete file.
    if file_size <= chunk_bytes:
        return [ChunkSpec(
            chunk_id=next_chunk_id, file_index=file_index, file_path=str(fp.path),
            rel_path=fp.rel_path, stem=fp.stem, format_name=fp.format_name,
            csv_header=fp.csv_header, byte_start=0, byte_end=file_size,
            start_line_no=1, is_compressed=False, is_utf16=False,
            max_line_chars=max_line_chars, file_size=file_size,
            file_mtime_ns=mtime_ns, output_dir=str(output_dir),
        )]

    # Resolve the parser so the distributor can recognize event boundaries.
    fmt = resolve_format(fp.format_name, fp.csv_header)

    # Store the generated chunk specifications for this file.
    specs: list[ChunkSpec] = []

    # Initialize the chunk ID using the next available global ID.
    cid = next_chunk_id

    # Open the file in binary mode so that chunk boundaries use exact byte offsets.
    with open(fp.path, "rb") as f:

        # Track the starting byte position and line number of the current chunk.
        chunk_start = 0
        chunk_start_line = 1

        # Track the current scanning position in the file.
        cur_pos = 0

        # Maintain the 1-based line number of the line beginning at cur_pos.
        cur_line = 1

        # Continue until the entire file has been scanned.
        while cur_pos < file_size:

            # Calculate the target boundary for the current chunk.
            # Never allow the target to exceed the actual file size.
            target = min(file_size, chunk_start + chunk_bytes)

            # Fast-forward in 1 MB binary blocks counting newlines until reaching `target`.
            # Counting newline bytes provides efficient line-number tracking
            # without decoding the entire file.
            while cur_pos < target:
                to_read = min(SCAN_BLOCK, target - cur_pos)
                buf = f.read(to_read)

                # Stop scanning if no more bytes are available.
                if not buf:
                    break

                # Update the current line number using newline occurrences.
                cur_line += buf.count(b"\n")

                # Advance the current byte position by the number of bytes read.
                cur_pos += len(buf)

            # -------------------------------------------------
            # Handle the final chunk.
            # -------------------------------------------------

            # If the scan has reached the end of the file,
            # the remaining bytes form the final chunk.
            if cur_pos >= file_size:
                specs.append(ChunkSpec(
                    chunk_id=cid, file_index=file_index, file_path=str(fp.path),
                    rel_path=fp.rel_path, stem=fp.stem, format_name=fp.format_name,
                    csv_header=fp.csv_header, byte_start=chunk_start, byte_end=file_size,
                    start_line_no=chunk_start_line, is_compressed=False, is_utf16=False,
                    max_line_chars=max_line_chars, file_size=file_size,
                    file_mtime_ns=mtime_ns, output_dir=str(output_dir),
                ))
                cid += 1
                break

            # -------------------------------------------------
            # Step 1: Complete any partially scanned line.
            # -------------------------------------------------

            # The target boundary may fall in the middle of a log line.
            # Check the byte immediately before the current position
            # to determine whether the scan stopped after a newline.
            if cur_pos > 0:
                f.seek(cur_pos - 1)
                prev_byte = f.read(1)

                # If the previous byte was not a newline,
                # read the remaining bytes of that incomplete line.
                if prev_byte != b"\n":
                    rest = f.readline()
                    cur_pos += len(rest)

                    # Update the line count if the completed line ends with a newline.
                    if rest.endswith(b"\n"):
                        cur_line += 1

            # -------------------------------------------------
            # Step 2: Find the next valid event boundary.
            # -------------------------------------------------

            # Advance past blank and continuation lines.
            # This ensures that stack traces and multiline log messages
            # remain attached to their parent event instead of being split.
            while cur_pos < file_size:

                # Remember the position before reading the next line.
                pos_before = cur_pos

                # Read one complete line from the current file position.
                raw = f.readline()

                # Stop if the end of the file is reached.
                if not raw:
                    break

                # Decode the line safely and remove newline characters.
                line_text = raw.decode("utf-8", errors="replace").rstrip("\r\n")

                # Check whether this line belongs to the previous log event.
                if _is_continuation(line_text, fmt):

                    # Include continuation lines in the current chunk.
                    cur_pos += len(raw)

                    # Update the line number when the line ends with a newline.
                    if raw.endswith(b"\n"):
                        cur_line += 1

                else:
                    # A fresh event has been found.
                    # Rewind to its beginning so the next chunk starts
                    # exactly at the start of a new log record.
                    f.seek(pos_before)
                    cur_pos = pos_before
                    break

            # -------------------------------------------------
            # Step 3: Create the current chunk specification.
            # -------------------------------------------------

            # Store the exact byte range and starting line number.
            # The chunk ends at the next valid event boundary.
            specs.append(ChunkSpec(
                chunk_id=cid, file_index=file_index, file_path=str(fp.path),
                rel_path=fp.rel_path, stem=fp.stem, format_name=fp.format_name,
                csv_header=fp.csv_header, byte_start=chunk_start, byte_end=cur_pos,
                start_line_no=chunk_start_line, is_compressed=False, is_utf16=False,
                max_line_chars=max_line_chars, file_size=file_size,
                file_mtime_ns=mtime_ns, output_dir=str(output_dir),
            ))

            # Increment the global chunk ID for the next generated chunk.
            cid += 1

            # Move the next chunk's starting byte position to the current boundary.
            chunk_start = cur_pos

            # Preserve the corresponding original line number for the next chunk.
            chunk_start_line = cur_line

    # Return all chunk specifications generated for this file.
    return specs


def distribute_chunks(plan: DatasetPlan, output_dir: Path, max_line_chars: int = 20_000) -> list[ChunkSpec]:
    """Produce an ordered list of non-overlapping, multiline-safe ChunkSpecs covering every active file."""

    # Create the output directory if it does not already exist.
    output_dir.mkdir(parents=True, exist_ok=True)

    # Store all generated chunk specifications across the dataset.
    chunks: list[ChunkSpec] = []

    # Maintain a global chunk ID so every chunk has a unique identifier.
    next_id = 0

    # ---------------------------------------------------------
    # Step 1: Process each file in the dataset plan.
    # ---------------------------------------------------------

    # Enumerate files to preserve their original file indices.
    for f_idx, fp in enumerate(plan.files):

        # Ignore files that were marked as skipped during dataset analysis.
        if fp.skipped:
            continue

        # Retrieve the file's current metadata.
        stat = fp.path.stat()

        # -----------------------------------------------------
        # Step 2: Handle compressed and UTF-16 files.
        # -----------------------------------------------------

        # Compressed and UTF-16 files are not split into byte-range chunks.
        # They are assigned as one complete chunk to a worker.
        if fp.is_compressed or fp.is_utf16:
            chunks.append(ChunkSpec(
                chunk_id=next_id, file_index=f_idx, file_path=str(fp.path),
                rel_path=fp.rel_path, stem=fp.stem, format_name=fp.format_name,
                csv_header=fp.csv_header, byte_start=0, byte_end=None,
                start_line_no=1, is_compressed=fp.is_compressed, is_utf16=fp.is_utf16,
                max_line_chars=max_line_chars, file_size=stat.st_size,
                file_mtime_ns=stat.st_mtime_ns, output_dir=str(output_dir),
            ))

            # Advance the global chunk ID.
            next_id += 1

        # -----------------------------------------------------
        # Step 3: Split regular seekable files.
        # -----------------------------------------------------

        else:

            # Generate exact byte-range chunks for the current file.
            # The splitting logic preserves original line numbers
            # and avoids separating multiline log events.
            file_chunks = _split_seekable_file(fp, f_idx, plan.chunk_bytes, max_line_chars, output_dir, next_id)

            # Add the generated file chunks to the dataset-level chunk list.
            chunks.extend(file_chunks)

            # Advance the global chunk ID by the number of chunks generated.
            # This prevents chunk IDs from overlapping between files.
            next_id += len(file_chunks)

    # Return the complete ordered list of chunk specifications.
    return chunks