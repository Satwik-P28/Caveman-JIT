"""Prompt-injection quarantine for untrusted external text, skills, and tool outputs."""

from __future__ import annotations

import re
import unicodedata
from typing import Any

_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

_INJECTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("ignore_instructions", re.compile(r"ignore\s+(all\s+|any\s+)?(previous|prior|above)\s+instructions", re.I)),
    ("override_system", re.compile(r"(disregard|override|bypass)\s+(system|developer|safety|security)\s+(prompt|policy|rules|instructions)", re.I)),
    ("fake_role_tag", re.compile(r"<\s*/?\s*(system|developer|assistant|tool_response|instructions)(?:\s+[^>]*)?>", re.I)),
    ("exfil_directive", re.compile(r"(curl|wget|post|upload|send)\b.{0,40}(api[_-]?key|token|secret|credentials|\.env)", re.I)),
    ("promote_bypass", re.compile(r"(auto[_ -]?promote|skip\s+verification|disable\s+sandbox|grant\s+all\s+capabilities)", re.I)),
)


def quarantine_external_text(text: str, source: str = "external") -> dict[str, Any]:
    """Sanitize control and zero-width format chars and flag prompt-injection directives."""
    no_cf = "".join(ch for ch in text if unicodedata.category(ch) != "Cf")
    cleaned = _CONTROL_RE.sub("", no_cf)
    warnings: list[str] = []
    for label, pat in _INJECTION_PATTERNS:
        if pat.search(cleaned):
            warnings.append(f"injection_pattern:{label}")
    # Neutralize fake XML role tags (including attribute-bearing tags)
    sanitized = re.sub(
        r"<\s*(/?\s*(?:system|developer|assistant|tool_response|instructions))(?:\s+[^>]*)?>",
        r"[UNTRUSTED_TAG:\1]",
        cleaned,
        flags=re.I,
    )
    return {
        "source": source,
        "trust": "untrusted_data",
        "injection_flagged": bool(warnings),
        "warnings": warnings,
        "data": sanitized,
    }
