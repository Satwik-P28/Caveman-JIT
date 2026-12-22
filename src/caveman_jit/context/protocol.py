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
        return f"[{len(val)} items]" if len(val) > 4 else str(val)
    s = str(val)
    return s if len(s) <= 80 else s[:77] + "..."


def format_record(record: dict[str, Any], policy: str = "compact") -> str:
    """Format a structured runtime record according to communication policy.

    Grounded in CAVEWOMAN (arXiv:2606.24083): compact style applies only to routine
    machine-to-model status/tool records, never to proofs, security warnings, or specs.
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
        parts = [f"{status} {op}"]
        if ev:
            parts.append(f"ref={ev}")
        if summary is not None:
            parts.append(_compact_value(summary))
        if record.get("error"):
            # Always preserve exact error text
            parts.append(f"err={record['error']}")
        return " | ".join(parts)

    if policy == "json":
        return json.dumps(record, sort_keys=True)

    # standard, mathematical, security_critical, final_report preserve full fidelity
    header = f"[{policy.upper()}] {record.get('op', 'cjit')} -> {record.get('status', 'ok')}"
    return header + "\n" + json.dumps(record, indent=2, sort_keys=True)
