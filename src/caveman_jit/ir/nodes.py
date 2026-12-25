"""Typed Agentic Intermediate Representation (CJIR) nodes and programs."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .types import CJIRType

VALID_NODE_KINDS = frozenset(
    {
        "CONST",
        "PRIMITIVE",
        "HARNESS_CALL",
        "SANDBOX_EXEC",
        "MODEL_SEMANTIC",
        "MAP_BATCH",
        "VERIFY",
    }
)

VALID_EFFECTS = frozenset(
    {
        "PURE",
        "FS_READ",
        "FS_WRITE_SCRATCH",
        "FS_WRITE_WORKSPACE",
        "SUBPROCESS",
        "MODEL_INFERENCE",
        "EVIDENCE_WRITE",
    }
)

DEFAULT_SYSTEM_CEILINGS = {
    "max_cpu_s": 60.0,
    "max_mem_mb": 1024,
    "max_wall_s": 120.0,
    "max_output_bytes": 5 * 1024 * 1024,
    "max_model_tokens": 200_000,
}


@dataclass(frozen=True)
class ResourceBudget:
    """Explicit multi-dimensional resource budget (never collapsed to one scalar)."""

    cpu_s: float = 5.0
    mem_mb: int = 256
    wall_s: float = 10.0
    output_bytes: int = 262_144
    model_tokens: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "cpu_s": self.cpu_s,
            "mem_mb": self.mem_mb,
            "wall_s": self.wall_s,
            "output_bytes": self.output_bytes,
            "model_tokens": self.model_tokens,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "ResourceBudget":
        if not data:
            return cls()
        return cls(
            cpu_s=float(data.get("cpu_s", 5.0)),
            mem_mb=int(data.get("mem_mb", 256)),
            wall_s=float(data.get("wall_s", 10.0)),
            output_bytes=int(data.get("output_bytes", 262_144)),
            model_tokens=int(data.get("model_tokens", 0)),
        )


@dataclass(frozen=True)
class CJIRGuard:
    """Applicability guard evaluated before executing a specialized harness."""

    kind: str  # "type_eq" | "schema_keys" | "dep_fingerprint" | "predicate" | "shape_union"
    target: str
    expected: Any
    description: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "target": self.target,
            "expected": self.expected,
            "description": self.description,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "CJIRGuard":
        return cls(
            kind=data["kind"],
            target=data["target"],
            expected=data["expected"],
            description=data.get("description", ""),
        )


@dataclass(frozen=True)
class CJIRNode:
    """Single SSA dataflow node in a CJIR program DAG."""

    id: str
    kind: str
    op_ref: str
    args: dict[str, Any] = field(default_factory=dict)
    out_type: CJIRType = field(default_factory=lambda: CJIRType("any"))
    effects: tuple[str, ...] = ("PURE",)
    capabilities_required: tuple[str, ...] = ("PURE",)
    budget: ResourceBudget = field(default_factory=ResourceBudget)
    depends_on: tuple[str, ...] = ()
    on_failure: str = "escalate"  # "abort" | "deopt" | "escalate" | "fallback_default"
    escalation_level: int | None = None
    provenance: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "id": self.id,
            "kind": self.kind,
            "op_ref": self.op_ref,
            "args": self.args,
            "out_type": self.out_type.to_dict(),
            "effects": list(self.effects),
            "capabilities_required": list(self.capabilities_required),
            "budget": self.budget.to_dict(),
            "depends_on": list(self.depends_on),
            "on_failure": self.on_failure,
        }
        if self.escalation_level is not None:
            out["escalation_level"] = self.escalation_level
        if self.provenance:
            out["provenance"] = self.provenance
        return out

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "CJIRNode":
        return cls(
            id=data["id"],
            kind=data["kind"],
            op_ref=data["op_ref"],
            args=dict(data.get("args", {})),
            out_type=CJIRType.from_dict(data.get("out_type", "any")),
            effects=tuple(data.get("effects", ("PURE",))),
            capabilities_required=tuple(data.get("capabilities_required", ("PURE",))),
            budget=ResourceBudget.from_dict(data.get("budget")),
            depends_on=tuple(data.get("depends_on", ())),
            on_failure=data.get("on_failure", "escalate"),
            escalation_level=data.get("escalation_level"),
            provenance=dict(data.get("provenance", {})),
        )


@dataclass(frozen=True)
class CJIRProgram:
    """Complete typed agentic program with contracts, guards, effects, and budgets."""

    program_id: str
    name: str
    version: str
    inputs: dict[str, CJIRType]
    outputs: dict[str, str]  # output_name -> node_id or "$input:<name>"
    nodes: tuple[CJIRNode, ...]
    applicability_guards: tuple[CJIRGuard, ...] = ()
    preconditions: tuple[dict[str, Any], ...] = ()
    postconditions: tuple[dict[str, Any], ...] = ()
    allowed_effects: tuple[str, ...] = ("PURE",)
    allowed_capabilities: tuple[str, ...] = ("PURE",)
    total_budget: ResourceBudget = field(default_factory=ResourceBudget)
    description: str = ""
    provenance: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "program_id": self.program_id,
            "name": self.name,
            "version": self.version,
            "description": self.description,
            "inputs": {k: v.to_dict() for k, v in self.inputs.items()},
            "outputs": dict(self.outputs),
            "applicability_guards": [g.to_dict() for g in self.applicability_guards],
            "preconditions": list(self.preconditions),
            "postconditions": list(self.postconditions),
            "nodes": [n.to_dict() for n in self.nodes],
            "allowed_effects": list(self.allowed_effects),
            "allowed_capabilities": list(self.allowed_capabilities),
            "total_budget": self.total_budget.to_dict(),
            "provenance": dict(self.provenance),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "CJIRProgram":
        return cls(
            program_id=data["program_id"],
            name=data["name"],
            version=str(data.get("version", "1.0.0")),
            description=data.get("description", ""),
            inputs={k: CJIRType.from_dict(v) for k, v in data.get("inputs", {}).items()},
            outputs=dict(data.get("outputs", {})),
            applicability_guards=tuple(
                CJIRGuard.from_dict(g) for g in data.get("applicability_guards", ())
            ),
            preconditions=tuple(data.get("preconditions", ())),
            postconditions=tuple(data.get("postconditions", ())),
            nodes=tuple(CJIRNode.from_dict(n) for n in data.get("nodes", ())),
            allowed_effects=tuple(data.get("allowed_effects", ("PURE",))),
            allowed_capabilities=tuple(data.get("allowed_capabilities", ("PURE",))),
            total_budget=ResourceBudget.from_dict(data.get("total_budget")),
            provenance=dict(data.get("provenance", {})),
        )
