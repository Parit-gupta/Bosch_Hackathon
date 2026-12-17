
"""Drain3 template mining with masking (report §8: masking + sim_th 0.7 + depth 5 = 0.811 accuracy)."""
from __future__ import annotations

import logging

from drain3 import TemplateMiner
from drain3.masking import LogMasker, MaskingInstruction
from drain3.template_miner_config import TemplateMinerConfig

# Suppress unnecessary Drain3 log messages to keep terminal output clean.
logging.getLogger("drain3").setLevel(logging.WARNING)

# Order matters: specific patterns are checked before generic numeric patterns.
# This prevents identifiers, IP addresses, and paths from being masked incorrectly.
# All masks are generic so the same masking logic works across different datasets.
MASKS = [
    # Mask HDFS-style block identifiers, including negative block IDs.
    (r"blk_-?\d+", "BLK"),

    # Detect and mask UUIDs (Universally Unique Identifiers).
    (r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}", "UUID"),

    # Detect IPv4 addresses, optionally followed by a port number.
    # Lookarounds prevent matching an IP address inside a larger numeric value.
    (r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?::\d+)?(?![\d.])", "IP"),

    # Detect absolute file paths containing at least two path segments.
    (r"(?<![\w])(?:/[\w.\-]+){2,}/?", "PATH"),

    # Detect hexadecimal values beginning with the 0x prefix.
    (r"\b0x[0-9a-fA-F]+\b", "HEX"),

    # Detect longer hexadecimal identifiers without the 0x prefix.
    # The lookaheads ensure the value contains at least one digit and one letter.
    (r"(?<![A-Za-z0-9])(?=[0-9a-fA-F]*\d)(?=[0-9a-fA-F]*[a-fA-F])[0-9a-fA-F]{8,}(?![A-Za-z0-9])", "HEX"),

    # Generic numeric mask applied last to remaining integers and decimal values.
    (r"(?<![A-Za-z0-9])[-+]?\d+(?:\.\d+)?(?![A-Za-z0-9])", "NUM"),
]

# Create one shared masker using the masking rules above.
# Values matched by these rules are replaced with placeholders such as <IP>, <NUM>, etc.
_SHARED_MASKER = LogMasker([MaskingInstruction(p, m) for p, m in MASKS], mask_prefix="<", mask_suffix=">")


def mask_content(content: str) -> str:
    """Stateless Drain3 regex masking — safe to run in parallel workers with identical output to DrainMiner."""
    # Apply regex masking without maintaining any template-mining state.
    # This makes the function suitable for execution inside independent worker processes.
    return _SHARED_MASKER.mask(content)


class DrainMiner:
    # Initialize the Drain3 template miner with configurable clustering parameters.
    def __init__(self, sim_th: float = 0.7, depth: int = 5, max_children: int = 100, pre_masked: bool = False):
        # Create the default Drain3 configuration.
        cfg = TemplateMinerConfig()

        # Minimum similarity required for a log message to match an existing cluster.
        cfg.drain_sim_th = sim_th

        # Number of levels in the Drain parsing tree.
        cfg.drain_depth = depth

        # Maximum number of child nodes allowed at each tree level.
        cfg.drain_max_children = max_children

        # If content is already masked by parallel workers, disable additional masking.
        # Otherwise, configure Drain3 to apply the same masking rules internally.
        cfg.masking_instructions = [] if pre_masked else [MaskingInstruction(p, m) for p, m in MASKS]

        # Use angle brackets around masked values, for example <NUM> and <IP>.
        cfg.mask_prefix = "<"
        cfg.mask_suffix = ">"

        # Disable Drain3 profiling because performance timing is handled by the PLPE.
        cfg.profiling_enabled = False

        # Create the actual Drain3 template miner using the configured settings.
        self.tm = TemplateMiner(config=cfg)

        # Remember whether incoming messages have already been masked.
        self.pre_masked = pre_masked

    def add(self, content: str) -> str:
        # Pass the log message to Drain3 for clustering.
        # Similar messages are grouped into the same log template.
        result = self.tm.add_log_message(content)

        # Return the cluster ID with a T prefix to create a consistent template identifier.
        # Example: cluster ID 5 becomes T5.
        return f"T{result['cluster_id']}"

    def templates(self) -> dict[str, str]:
        # Retrieve all discovered Drain3 clusters and their corresponding templates.
        # Return them as a dictionary mapping template IDs to template strings.
        # Example: {"T1": "Connection failed for <IP>"}
        return {f"T{c.cluster_id}": c.get_template() for c in self.tm.drain.clusters}
