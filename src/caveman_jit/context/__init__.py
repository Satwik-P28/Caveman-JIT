"""Context engineering and Caveman communication protocol public API."""

from .evidence_store import EvidenceStore, default_evidence_db_path
from .filters import approx_subword_tokens, approx_tokens, compare_token_proxies, filter_tool_output, mask_stale_observations, strip_ansi
from .protocol import COMMUNICATION_POLICIES, build_cache_stable_projection, format_record
from .selection import select_context_baseline, select_context_cache_aware, select_context_celf_submodular
from .streaming import stream_filter_file, stream_filter_lines

__all__ = [
    "COMMUNICATION_POLICIES",
    "EvidenceStore",
    "approx_subword_tokens",
    "approx_tokens",
    "build_cache_stable_projection",
    "compare_token_proxies",
    "default_evidence_db_path",
    "filter_tool_output",
    "format_record",
    "mask_stale_observations",
    "select_context_baseline",
    "select_context_cache_aware",
    "select_context_celf_submodular",
    "stream_filter_file",
    "stream_filter_lines",
    "strip_ansi",
]
