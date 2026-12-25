"""Deterministic output filtering preserving exact math, citations, numbers, errors, and warnings."""

from __future__ import annotations

import re
from typing import Any

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")

# Lines matching any preservation pattern are NEVER silently dropped.
_PRESERVE_PATTERNS = re.compile(
    r"("
    r"\b(error|err|fail|failed|failure|exception|traceback|assertionerror|assert|warning|warn|security|vulnerability|unauthorized|denied|critical|fatal)\b"
    r"|\b(passed|failed|skipped|errors|collected)\b.*\d"
    r"|(\$\$.*\$\$|\$[^$]+\$|\\\(.*\\\)|[=<>≤≥≠∈∀∃∑∫]|O\([^)]+\))"
    r"|(arxiv:\d{4}\.\d{4,5}|https?://\S+|doi:\s*10\.\d+|\[E-\d+\])"
    r"|\b(acceptance criteria|must not|authorized|prohibited|uncertainty|ci95|p-value|p=)\b"
    r"|^(===|---|diff --git|@@ |\+\+\+ |--- |File \")"
    r")",
    re.I,
)


_SUBWORD_PRE_RE = re.compile(
    r"'s|'t|'re|'ve|'m|'ll|'d| ?[^\W\d_]+| ?\d{1,3}| ?[^\s\w]+|\s+(?!\S)|\s+"
)


def strip_ansi(text: str) -> str:
    return _ANSI_RE.sub("", text)


def approx_tokens(text: str) -> int:
    """Explicit legacy proxy token count (~4 chars/token; labeled as proxy, never billed telemetry)."""
    if not text:
        return 0
    return max(1, (len(text) + 3) // 4)


def approx_subword_tokens(text: str) -> int:
    """Calibrated BPE-style subword proxy estimator distinguishing prose, code, JSON, and dense logs.

    Splits contractions, alphabetic words (splitting identifiers >7 chars at ~4-char BPE spans),
    1-3 digit numeric chunks, and punctuation clusters. Explicit estimator proxy, not vendor telemetry.
    """
    if not text:
        return 0
    total = 0
    for tok in _SUBWORD_PRE_RE.findall(text):
        s = tok.lstrip(" ")
        n = len(s)
        if not s:
            # Pure whitespace span
            total += max(1, (len(tok) + 3) // 4)
        elif s.isalpha():
            total += 1 if n <= 7 else (n + 3) // 4
        elif s.isdigit():
            total += 1
        else:
            # Punctuation / dense symbol clusters split more finely in standard BPE vocabularies
            total += max(1, (n + 1) // 2)
    return max(1, total)


def compare_token_proxies(text: str) -> dict[str, Any]:
    """Compare len/4 proxy vs calibrated subword proxy transparently."""
    legacy = approx_tokens(text)
    subword = approx_subword_tokens(text)
    chars = len(text)
    return {
        "chars": chars,
        "len4_proxy": legacy,
        "subword_proxy": subword,
        "subword_to_len4_ratio": round(subword / max(1, legacy), 3),
        "chars_per_subword": round(chars / max(1, subword), 2),
    }


def filter_tool_output(
    raw: str,
    *,
    kind: str = "generic",
    max_lines: int = 80,
) -> dict[str, Any]:
    """Deterministically strip boilerplate noise while preserving critical evidence lines."""
    clean = strip_ansi(raw)
    lines = clean.splitlines()
    raw_bytes = len(raw.encode("utf-8", errors="replace"))
    if len(lines) <= max_lines and raw_bytes <= 4096:
        return {
            "kind": kind,
            "filtered": False,
            "original_lines": len(lines),
            "kept_lines": len(lines),
            "omitted_lines": 0,
            "original_bytes": raw_bytes,
            "filtered_bytes": raw_bytes,
            "text": clean,
        }

    kept_idx: set[int] = set()
    # Always keep short header and tail
    for i in range(min(5, len(lines))):
        kept_idx.add(i)
    for i in range(max(0, len(lines) - 8), len(lines)):
        kept_idx.add(i)

    # Preserve critical signal lines + 1 line of context around tracebacks/errors
    for i, line in enumerate(lines):
        if kind == "test_log":
            if _PRESERVE_PATTERNS.search(line) or re.match(r"^\s*(FAILED|ERROR|E\s+|>)", line):
                kept_idx.add(i)
                if i + 1 < len(lines) and re.search(r"(error|exception|traceback|assert)", line, re.I):
                    kept_idx.add(i + 1)
        elif kind == "git_diff":
            if line.startswith(("diff --git", "@@", "+++", "---", "+", "-")) or _PRESERVE_PATTERNS.search(line):
                kept_idx.add(i)
        else:
            if _PRESERVE_PATTERNS.search(line):
                kept_idx.add(i)

    sorted_idx = sorted(kept_idx)
    if len(sorted_idx) > max_lines:
        # Always prioritize error/security/math lines if over max_lines
        high = [
            i for i in sorted_idx
            if re.search(r"(error|fail|exception|traceback|warning|security|arxiv|doi|\$)", lines[i], re.I)
        ]
        rest = [i for i in sorted_idx if i not in set(high)]
        chosen = sorted((high + rest)[:max_lines])
        sorted_idx = chosen

    out_lines: list[str] = []
    prev = -1
    omitted = 0
    for idx in sorted_idx:
        if prev != -1 and idx > prev + 1:
            gap = idx - prev - 1
            omitted += gap
            out_lines.append(f"... [{gap} lines omitted; retrieve via ev:<id>] ...")
        out_lines.append(lines[idx])
        prev = idx
    if prev < len(lines) - 1:
        gap = len(lines) - 1 - prev
        omitted += gap
        out_lines.append(f"... [{gap} lines omitted; retrieve via ev:<id>] ...")

    filtered_text = "\n".join(out_lines)
    filt_bytes = len(filtered_text.encode("utf-8", errors="replace"))
    return {
        "kind": kind,
        "filtered": True,
        "original_lines": len(lines),
        "kept_lines": len(sorted_idx),
        "omitted_lines": omitted,
        "original_bytes": raw_bytes,
        "filtered_bytes": filt_bytes,
        "text": filtered_text,
    }


def mask_stale_observations(
    trajectory: list[dict[str, Any]],
    *,
    keep_recent: int = 3,
) -> list[dict[str, Any]]:
    """Observation masking (Complexity Trap, arXiv:2508.21433) with exact ev: references."""
    n = len(trajectory)
    out: list[dict[str, Any]] = []
    for idx, step in enumerate(trajectory):
        if step.get("role") == "tool" and idx < n - keep_recent:
            ev_id = step.get("ev_id", "ev:none")
            obs = str(step.get("content", ""))
            lines = obs.count("\n") + (1 if obs else 0)
            masked = dict(step)
            masked["content"] = f"[masked observation: {lines} lines, {len(obs)}B -> retrieve {ev_id}]"
            masked["masked"] = True
            out.append(masked)
        else:
            out.append(dict(step))
    return out
