"""Bounded O(1)-memory streaming evidence extraction for large logs and artifacts."""

from __future__ import annotations

import hashlib
import re
from collections import deque
from pathlib import Path
from typing import Any, Iterable

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[mGKHF]")
_ERROR_RE = re.compile(r"\b(error|exception|traceback|failed|fatal|assert|panic|denied|rejected|timeout)\b", re.IGNORECASE)
_SECURITY_RE = re.compile(r"\b(security|unauthorized|traversal|injection|blocked|tamper|replay|permission)\b", re.IGNORECASE)
_CITE_OR_MATH_RE = re.compile(
    r"(https?://\S+|arXiv:\S+|doi:\S+|[=≤≥±]|Theorem|Lemma|Proposition|p\s*[<>=]\s*0?\.\d+|\[L\d+)",
    re.IGNORECASE,
)
_NUMERIC_RE = re.compile(r"\b\d+(?:\.\d+)?\s*(?:%|ms|s|us|tokens?|ops/min|mb|kb|gb)?\b", re.IGNORECASE)


def stream_filter_lines(
    lines: Iterable[str],
    *,
    max_kept_lines: int = 80,
    max_chars: int = 6000,
    context_before: int = 1,
    tail_lines: int = 6,
) -> dict[str, Any]:
    """Stream lines one at a time, preserving errors, security warnings, math/citations, numbers, and tail."""
    max_kept_lines = max(4, min(500, int(max_kept_lines)))
    max_chars = max(256, min(32768, int(max_chars)))

    digest = hashlib.sha256()
    ring_before: deque[tuple[int, str]] = deque(maxlen=max(0, context_before))
    tail_buf: deque[tuple[int, str]] = deque(maxlen=max(0, tail_lines))

    kept: list[tuple[int, str, str]] = []
    seen_linenos: set[int] = set()
    total_lines = 0
    total_chars = 0
    error_hits = 0
    security_hits = 0
    citation_hits = 0

    def _add(lineno: int, text: str, tag: str) -> None:
        if lineno in seen_linenos or len(kept) >= max_kept_lines:
            return
        seen_linenos.add(lineno)
        kept.append((lineno, text[:400], tag))

    for idx, raw in enumerate(lines, 1):
        clean = _ANSI_RE.sub("", raw.rstrip("\r\n"))
        total_lines = idx
        total_chars += len(clean) + 1
        digest.update((clean + "\n").encode("utf-8", errors="replace"))
        tail_buf.append((idx, clean))

        tag: str | None = None
        if _SECURITY_RE.search(clean):
            tag = "security"
            security_hits += 1
        elif _ERROR_RE.search(clean):
            tag = "error"
            error_hits += 1
        elif _CITE_OR_MATH_RE.search(clean):
            tag = "cite_math"
            citation_hits += 1
        elif idx <= 3:
            tag = "head"
        elif _NUMERIC_RE.search(clean) and len(kept) < max_kept_lines // 2:
            tag = "metric"

        if tag is not None:
            for b_no, b_txt in ring_before:
                _add(b_no, b_txt, "ctx")
            _add(idx, clean, tag)
        ring_before.append((idx, clean))

    for t_no, t_txt in tail_buf:
        _add(t_no, t_txt, "tail")

    kept.sort(key=lambda item: item[0])
    rendered_lines: list[str] = []
    used_chars = 0
    truncated = False
    for lineno, txt, tag in kept:
        entry = f"L{lineno}[{tag}]: {txt}"
        if used_chars + len(entry) + 1 > max_chars:
            truncated = True
            break
        rendered_lines.append(entry)
        used_chars += len(entry) + 1

    return {
        "total_lines": total_lines,
        "total_chars": total_chars,
        "kept_lines": len(rendered_lines),
        "raw_sha256": f"sha256:{digest.hexdigest()}",
        "error_hits": error_hits,
        "security_hits": security_hits,
        "citation_math_hits": citation_hits,
        "truncated": truncated or len(rendered_lines) < total_lines,
        "excerpt": "\n".join(rendered_lines),
        "line_ranges": [item[0] for item in kept[: len(rendered_lines)]],
    }


def stream_filter_file(
    path: Path | str,
    *,
    max_kept_lines: int = 80,
    max_chars: int = 6000,
    context_before: int = 1,
    tail_lines: int = 6,
) -> dict[str, Any]:
    """Stream an arbitrary log/artifact file with O(1) peak memory beyond kept excerpts."""
    p = Path(path)
    with p.open("r", encoding="utf-8", errors="replace") as fh:
        res = stream_filter_lines(
            fh,
            max_kept_lines=max_kept_lines,
            max_chars=max_chars,
            context_before=context_before,
            tail_lines=tail_lines,
        )
    res["source_path"] = p.name
    return res
