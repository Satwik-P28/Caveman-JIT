"""Caveman communication protocol with 5 safety-aware formatting policies."""

from __future__ import annotations

import json
from typing import Any

COMMUNICATION_POLICIES = ("compact", "standard", "mathematical", "security_critical", "final_report")


def _compact_value(val: Any, depth: int = 0) -> str:
    if isinstance(val, dict):
        if depth >= 2:
            return f"{{keys={len(val)}}}"
        parts = [f"{k}={_compact_value(v, depth + 1)}" for k, v in list(val.items())[:8]]
        if len(val) > 8:
            parts.append(f"+{len(val)-8}")
        return " ".join(parts)
    if isinstance(val, list):
        if len(val) > 4 or depth >= 2:
            return f"[{len(val)} items]"
        return "[" + ", ".join(_compact_value(x, depth + 1) for x in val) + "]"
    s = str(val)
    return s if len(s) <= 80 else s[:77] + "..."


def format_record(record: dict[str, Any], policy: str = "compact", *, cache_stable: bool = False) -> str:
    """Format a structured runtime record according to communication policy.

    Grounded in CAVEWOMAN (arXiv:2606.24083) and CAPC/CacheLint:
    compact style applies only to routine status/tool records, and when cache_stable=True,
    volatile per-run fields (`ref=ev:...`, timing telemetry) are deferred cleanly to the tail.
    """
    if policy == "json":
        return json.dumps(record, sort_keys=True)
    if policy not in COMMUNICATION_POLICIES:
        raise ValueError(f"Unknown communication policy: {policy!r}")

    # Never abbreviate security warnings or formal mathematical proofs
    if record.get("security_warning") or record.get("formal_proof"):
        policy = "security_critical" if record.get("security_warning") else "mathematical"

    if policy == "compact":
        status = record.get("status", "ok")
        op = record.get("op", record.get("command", "cjit"))
        ev = record.get("ev_id", "")
        summary = record.get("summary")
        if cache_stable:
            parts = [f"{op} {status}"]
            if summary is not None:
                parts.append(_compact_value(summary))
            if record.get("error"):
                parts.append(f"err={record['error']}")
            if ev:
                parts.append(f"ref={ev}")
            return " | ".join(parts)
        parts = [f"{status} {op}"]
        if ev:
            parts.append(f"ref={ev}")
        if summary is not None:
            parts.append(_compact_value(summary))
        if record.get("error"):
            # Always preserve exact error text
            parts.append(f"err={record['error']}")
        return " | ".join(parts)

    # standard, mathematical, security_critical, final_report preserve full fidelity
    header = f"[{policy.upper()}] {record.get('op', 'cjit')} -> {record.get('status', 'ok')}"
    return header + "\n" + json.dumps(record, indent=2, sort_keys=True)


def build_cache_stable_projection(
    static_prefix: str,
    evidence_items: list[dict[str, Any]],
) -> str:
    """Assemble prompt context keeping static prefix bit-invariant and volatile projections at the tail."""
    lines = [static_prefix.rstrip()] if static_prefix.strip() else []
    if evidence_items:
        lines.append("--- EVIDENCE TAIL (APPEND-ONLY) ---")
        for it in evidence_items:
            ev = it.get("ev_id") or it.get("id") or "ev:inline"
            src = it.get("source") or it.get("file") or "unknown"
            txt = str(it.get("text", "")).strip()
            lines.append(f"[{ev} | {src}] {txt}")
    return "\n".join(lines)
