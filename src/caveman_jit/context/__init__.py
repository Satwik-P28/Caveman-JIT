"""Context engineering and Caveman communication protocol public API."""

from .evidence_store import EvidenceStore, default_evidence_db_path
from .filters import approx_tokens, filter_tool_output, mask_stale_observations, strip_ansi
from .protocol import COMMUNICATION_POLICIES, format_record
from .selection import select_context_baseline, select_context_celf_submodular

__all__ = [
    "COMMUNICATION_POLICIES",
    "EvidenceStore",
    "approx_tokens",
    "default_evidence_db_path",
    "filter_tool_output",
    "format_record",
    "mask_stale_observations",
    "select_context_baseline",
    "select_context_celf_submodular",
    "strip_ansi",
]
