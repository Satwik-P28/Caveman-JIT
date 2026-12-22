"""Trusted L0 agent infrastructure primitives."""

from __future__ import annotations

from collections import Counter
from typing import Any

from ..ir.types import CJIRType, validate_value
from .base import PrimitiveLibrary, PrimitiveSpec


def result_validate(value: Any, schema: dict[str, Any]) -> dict[str, Any]:
    """Validate structured result value against a CJIRType specification."""
    t = CJIRType.from_dict(schema)
    ok, msg = validate_value(value, t)
    return {"valid": ok, "reason": msg}


def trace_analyze(events: list[dict[str, Any]]) -> dict[str, Any]:
    """Summarize observable trace events, recurring ops, and deterministic fraction."""
    if not events:
        return {"event_count": 0, "op_counts": {}, "error_count": 0, "repeated_ops": []}
    counts = Counter(str(e.get("op", "unknown")) for e in events)
    errors = sum(1 for e in events if e.get("status") != "ok")
    total_ms = sum(float(e.get("elapsed_ms", 0.0)) for e in events)
    repeated = [{"op": op, "count": c} for op, c in counts.most_common() if c >= 2]
    return {
        "event_count": len(events),
        "op_counts": dict(counts),
        "error_count": errors,
        "total_elapsed_ms": total_ms,
        "repeated_ops": repeated,
    }


def register_infra_primitives(lib: PrimitiveLibrary) -> None:
    specs = [
        PrimitiveSpec("infra.result_validate", "infra", "Validate a runtime value against a CJIRType schema.",
                      {"value": CJIRType("any"), "schema": CJIRType("dict")},
                      CJIRType("dict"), ("PURE",), ("PURE",), result_validate, tags=("validate", "schema")),
        PrimitiveSpec("infra.trace_analyze", "infra", "Analyze observable trace events for recurring deterministic ops.",
                      {"events": CJIRType("list")},
                      CJIRType("dict"), ("PURE",), ("PURE",), trace_analyze, tags=("trace", "jit")),
    ]
    for s in specs:
        lib.register(s)
