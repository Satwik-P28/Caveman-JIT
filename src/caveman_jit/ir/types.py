"""Typed value system and refinement validators for CJIR."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

PRIMITIVE_TYPE_NAMES = frozenset(
    {"any", "int", "float", "bool", "str", "path", "json", "list", "dict", "artifact_ref"}
)


@dataclass(frozen=True)
class CJIRType:
    """Static type with optional runtime refinement predicates."""

    base: str
    item_type: str | None = None
    min_val: float | None = None
    max_val: float | None = None
    regex: str | None = None
    under_workspace: bool = False
    non_empty: bool = False
    nullable: bool = False
    allowed_values: tuple[Any, ...] | None = None

    def __post_init__(self) -> None:
        if self.base not in PRIMITIVE_TYPE_NAMES:
            raise ValueError(f"Unsupported CJIR base type: {self.base!r}")
        if self.regex is not None:
            re.compile(self.regex)

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"base": self.base}
        if self.item_type is not None:
            out["item_type"] = self.item_type
        if self.min_val is not None:
            out["min_val"] = self.min_val
        if self.max_val is not None:
            out["max_val"] = self.max_val
        if self.regex is not None:
            out["regex"] = self.regex
        if self.under_workspace:
            out["under_workspace"] = True
        if self.non_empty:
            out["non_empty"] = True
        if self.nullable:
            out["nullable"] = True
        if self.allowed_values is not None:
            out["allowed_values"] = list(self.allowed_values)
        return out

    @classmethod
    def from_dict(cls, data: dict[str, Any] | str) -> "CJIRType":
        if isinstance(data, str):
            return cls(base=data)
        allowed = data.get("allowed_values")
        return cls(
            base=data["base"],
            item_type=data.get("item_type"),
            min_val=data.get("min_val"),
            max_val=data.get("max_val"),
            regex=data.get("regex"),
            under_workspace=bool(data.get("under_workspace", False)),
            non_empty=bool(data.get("non_empty", False)),
            nullable=bool(data.get("nullable", False)),
            allowed_values=tuple(allowed) if allowed is not None else None,
        )


def is_type_compatible(actual: CJIRType, expected: CJIRType) -> bool:
    """Check static subtype/assignability compatibility from actual -> expected."""
    if expected.base == "any" or expected.base == "json":
        return True
    if actual.base == "any":
        return True
    if actual.base == "int" and expected.base == "float":
        return True
    if actual.base == "str" and expected.base in {"path", "artifact_ref"}:
        return True
    if actual.base == "path" and expected.base == "str":
        return True
    if actual.nullable and not expected.nullable:
        return False
    return actual.base == expected.base


def validate_value(
    val: Any, cjir_type: CJIRType, workspace_root: Path | None = None
) -> tuple[bool, str]:
    """Validate a concrete runtime value against a CJIRType and its refinements."""
    if val is None:
        if cjir_type.nullable or cjir_type.base == "any":
            return True, "ok"
        return False, f"expected {cjir_type.base}, got None"

    if cjir_type.allowed_values is not None and val not in cjir_type.allowed_values:
        return False, f"value {val!r} not in allowed_values {cjir_type.allowed_values!r}"

    base = cjir_type.base
    if base == "any" or base == "json":
        return True, "ok"
    if base == "bool":
        if not isinstance(val, bool):
            return False, f"expected bool, got {type(val).__name__}"
        return True, "ok"
    if base == "int":
        if isinstance(val, bool) or not isinstance(val, int):
            return False, f"expected int, got {type(val).__name__}"
    elif base == "float":
        if isinstance(val, bool) or not isinstance(val, (int, float)):
            return False, f"expected float, got {type(val).__name__}"
    elif base in {"str", "path", "artifact_ref"}:
        if not isinstance(val, str):
            return False, f"expected {base} (str), got {type(val).__name__}"
        if cjir_type.non_empty and not val.strip():
            return False, f"{base} must be non-empty"
        if base == "artifact_ref" and not val.startswith("ev:"):
            return False, f"artifact_ref must start with 'ev:', got {val!r}"
        if cjir_type.regex is not None and re.search(cjir_type.regex, val) is None:
            return False, f"value {val!r} does not match regex {cjir_type.regex!r}"
        if base == "path" and cjir_type.under_workspace and workspace_root is not None:
            root = workspace_root.resolve()
            candidate = (root / val).resolve() if not Path(val).is_absolute() else Path(val).resolve()
            if not candidate.is_relative_to(root):
                return False, f"path {val!r} escapes workspace root {root}"
        return True, "ok"
    elif base == "list":
        if not isinstance(val, list):
            return False, f"expected list, got {type(val).__name__}"
        if cjir_type.non_empty and len(val) == 0:
            return False, "list must be non-empty"
        if cjir_type.item_type is not None:
            item_t = CJIRType.from_dict(cjir_type.item_type)
            for idx, item in enumerate(val):
                ok, msg = validate_value(item, item_t, workspace_root)
                if not ok:
                    return False, f"list[{idx}]: {msg}"
        return True, "ok"
    elif base == "dict":
        if not isinstance(val, dict):
            return False, f"expected dict, got {type(val).__name__}"
        if cjir_type.non_empty and len(val) == 0:
            return False, "dict must be non-empty"
        return True, "ok"

    # Numeric refinements
    if base in {"int", "float"}:
        if cjir_type.min_val is not None and val < cjir_type.min_val:
            return False, f"value {val} < min_val {cjir_type.min_val}"
        if cjir_type.max_val is not None and val > cjir_type.max_val:
            return False, f"value {val} > max_val {cjir_type.max_val}"
    return True, "ok"
