"""Canonical JSON serialization and SHA-256 content addressing for CJIR."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from .nodes import CJIRProgram


def canonical_json(obj: Any) -> str:
    """Serialize any JSON-compatible value canonically (sorted keys, compact separators)."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def serialize_program(program: CJIRProgram) -> str:
    return canonical_json(program.to_dict())


def deserialize_program(text: str) -> CJIRProgram:
    return CJIRProgram.from_dict(json.loads(text))


def compute_content_hash(program: CJIRProgram) -> str:
    """Compute content-addressed hash over semantics (excluding mutable provenance timestamps)."""
    data = program.to_dict()
    # Keep semantic identity stable across host metadata timestamps
    data.pop("provenance", None)
    for n in data.get("nodes", []):
        n.pop("provenance", None)
    digest = hashlib.sha256(canonical_json(data).encode("utf-8")).hexdigest()
    return f"sha256:{digest}"


def compute_value_hash(val: Any) -> str:
    digest = hashlib.sha256(canonical_json(val).encode("utf-8")).hexdigest()
    return f"sha256:{digest}"
