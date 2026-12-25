"""Trusted L0 research workflow primitives."""

from __future__ import annotations

import csv
import io
import os
import re
import stat
from pathlib import Path
from typing import Any

from ..ir.types import CJIRType
from ..sandbox.capabilities import SafePathResolver
from .base import PrimitiveLibrary, PrimitiveSpec

_ARXIV_RE = re.compile(r"arxiv\.org/(abs|html|pdf)/\d{4}\.\d{4,5}", re.I)
_DOI_RE = re.compile(r"10\.\d{4,9}/\S+", re.I)
_MAX_LEDGER_BYTES = 20 * 1024 * 1024


def _read_text_nofollow(path: Path, max_bytes: int = _MAX_LEDGER_BYTES) -> str:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(str(path), flags)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ValueError(f"Refusing non-regular file: {path.name}")
        chunks: list[bytes] = []
        total = 0
        while True:
            buf = os.read(fd, 65536)
            if not buf:
                break
            total += len(buf)
            if total > max_bytes:
                raise ValueError("Citation ledger exceeds 20MB safety limit")
            chunks.append(buf)
        return b"".join(chunks).decode("utf-8")
    finally:
        os.close(fd)


def citation_validate(path: str, workspace_root: str = ".") -> dict[str, Any]:
    """Validate CSV evidence ledger rows (required columns, valid URLs/IDs, duplicates)."""
    resolver = SafePathResolver(workspace_root)
    target = resolver.resolve(path, must_exist=True)
    text = _read_text_nofollow(target, _MAX_LEDGER_BYTES)
    required = ["id", "bibliographic_citation", "primary_url", "publication_status", "verified_results"]
    reader = csv.DictReader(io.StringIO(text))
    cols = list(reader.fieldnames or [])
    rows = list(reader)
    missing_cols = [c for c in required if c not in cols]
    issues: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    seen_urls: set[str] = set()
    for idx, row in enumerate(rows, 2):
        rid = (row.get("id") or "").strip()
        url = (row.get("primary_url") or "").strip()
        if not rid or not url:
            issues.append({"row": idx, "issue": "missing_id_or_url"})
        if rid in seen_ids:
            issues.append({"row": idx, "issue": f"duplicate_id:{rid}"})
        if url in seen_urls:
            issues.append({"row": idx, "issue": f"duplicate_url:{url}"})
        if url and not (url.startswith("https://") or url.startswith("http://")):
            issues.append({"row": idx, "issue": f"invalid_url_scheme:{url}"})
        seen_ids.add(rid)
        seen_urls.add(url)
    return {
        "valid": not missing_cols and not issues,
        "entry_count": len(rows),
        "missing_columns": missing_cols,
        "issues": issues,
    }


def claim_evidence_map(
    claims: list[dict[str, Any]],
    evidence_ids: list[str],
) -> dict[str, Any]:
    """Verify every claim references at least one valid evidence ID."""
    ev_set = set(evidence_ids)
    ungrounded: list[str] = []
    for c in claims:
        cid = str(c.get("id", "?"))
        refs = c.get("evidence_ids") or []
        valid_refs = [r for r in refs if r in ev_set]
        if not valid_refs:
            ungrounded.append(cid)
    return {
        "complete": len(ungrounded) == 0,
        "claim_count": len(claims),
        "grounded_count": len(claims) - len(ungrounded),
        "ungrounded_claims": ungrounded,
    }


def _shingles(text: str, k: int = 3) -> set[str]:
    words = re.findall(r"[a-z0-9]+", text.lower())
    if len(words) < k:
        return {" ".join(words)} if words else set()
    return {" ".join(words[i : i + k]) for i in range(len(words) - k + 1)}


def lit_dedup(entries: list[dict[str, str]], jaccard_threshold: float = 0.75) -> dict[str, Any]:
    """Deduplicate literature entries by normalized arXiv/DOI or title shingle Jaccard similarity."""
    unique: list[dict[str, str]] = []
    duplicates: list[dict[str, Any]] = []
    seen_keys: dict[str, int] = {}
    unique_shingles: list[set[str]] = []

    for entry in entries:
        title = entry.get("title", "")
        url = entry.get("url", "")
        norm_key = None
        m_ax = _ARXIV_RE.search(url)
        if m_ax:
            norm_key = m_ax.group(0).split("/")[-1]
        else:
            m_doi = _DOI_RE.search(url or entry.get("doi", ""))
            if m_doi:
                norm_key = m_doi.group(0).lower()
        if norm_key and norm_key in seen_keys:
            duplicates.append({"title": title, "matched_index": seen_keys[norm_key], "reason": f"id:{norm_key}"})
            continue
        sh = _shingles(title)
        matched = None
        for idx, prev in enumerate(unique_shingles):
            if sh and prev:
                j = len(sh & prev) / len(sh | prev)
                if j >= jaccard_threshold:
                    matched = (idx, j)
                    break
        if matched is not None:
            duplicates.append({"title": title, "matched_index": matched[0], "reason": f"jaccard:{matched[1]:.2f}"})
            continue
        new_idx = len(unique)
        unique.append(entry)
        unique_shingles.append(sh)
        if norm_key:
            seen_keys[norm_key] = new_idx
    return {"unique_count": len(unique), "duplicate_count": len(duplicates), "unique": unique, "duplicates": duplicates}


def benchmark_compare(systems: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute efficiency metrics (verified tasks per 1M tokens) and Pareto frontier."""
    enriched: list[dict[str, Any]] = []
    for s in systems:
        tokens = max(1.0, float(s.get("total_tokens", 1.0)))
        verified = float(s.get("verified_tasks", 0.0))
        row = dict(s)
        row["verified_per_1m_tokens"] = verified / tokens * 1_000_000.0
        enriched.append(row)

    pareto: list[str] = []
    for i, a in enumerate(enriched):
        dominated = False
        for j, b in enumerate(enriched):
            if i == j:
                continue
            no_worse = (
                b.get("success_rate", 0.0) >= a.get("success_rate", 0.0)
                and b.get("total_tokens", float("inf")) <= a.get("total_tokens", float("inf"))
                and b.get("wall_ms", float("inf")) <= a.get("wall_ms", float("inf"))
            )
            strictly = (
                b.get("success_rate", 0.0) > a.get("success_rate", 0.0)
                or b.get("total_tokens", float("inf")) < a.get("total_tokens", float("inf"))
                or b.get("wall_ms", float("inf")) < a.get("wall_ms", float("inf"))
            )
            if no_worse and strictly:
                dominated = True
                break
        if not dominated:
            pareto.append(str(a.get("name", i)))
    return {"systems": enriched, "pareto_frontier": pareto}


def register_research_primitives(lib: PrimitiveLibrary) -> None:
    specs = [
        PrimitiveSpec("res.citation_validate", "research", "Validate CSV research evidence ledger schema, URLs, and duplicates.",
                      {"path": CJIRType("path", under_workspace=True, non_empty=True)},
                      CJIRType("dict"), ("FS_READ",), ("FS_READ_WORKSPACE",), citation_validate, tags=("citation", "evidence", "csv")),
        PrimitiveSpec("res.claim_evidence_map", "research", "Verify every claim maps to at least one valid evidence ID.",
                      {"claims": CJIRType("list"), "evidence_ids": CJIRType("list")},
                      CJIRType("dict"), ("PURE",), ("PURE",), claim_evidence_map, tags=("claims", "evidence", "audit")),
        PrimitiveSpec("res.lit_dedup", "research", "Deduplicate literature entries by arXiv/DOI or title shingle Jaccard.",
                      {"entries": CJIRType("list")},
                      CJIRType("dict"), ("PURE",), ("PURE",), lit_dedup, tags=("literature", "dedup")),
        PrimitiveSpec("res.benchmark_compare", "research", "Compute verified work per 1M tokens and Pareto frontier.",
                      {"systems": CJIRType("list", non_empty=True)},
                      CJIRType("dict"), ("PURE",), ("PURE",), benchmark_compare, tags=("benchmark", "pareto")),
    ]
    for s in specs:
        lib.register(s)
