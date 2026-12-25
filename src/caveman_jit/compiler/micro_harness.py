"""Micro-harness compiler: primitive selection, composition, partial evaluation, and synthesis."""

from __future__ import annotations

import hashlib
from dataclasses import replace
from typing import Any

from ..ir.nodes import CJIRGuard, CJIRNode, CJIRProgram, ResourceBudget
from ..ir.serializer import canonical_json
from ..ir.types import CJIRType
from ..optimization.graph_opt import optimize_cjir_dag
from ..primitives.base import PrimitiveLibrary


def _make_id(prefix: str, seed: str) -> str:
    return f"{prefix}_{hashlib.sha256(seed.encode('utf-8')).hexdigest()[:10]}"


def partial_evaluate_program(program: CJIRProgram, static_inputs: dict[str, Any]) -> CJIRProgram:
    """Specialize a CJIR program by binding known static inputs and optimizing the resulting DAG."""
    if not static_inputs:
        return program

    def _bind(val: Any) -> Any:
        if isinstance(val, str) and val.startswith("$input:"):
            key = val[7:]
            if key in static_inputs:
                return static_inputs[key]
        if isinstance(val, list):
            return [_bind(v) for v in val]
        if isinstance(val, dict):
            return {k: _bind(v) for k, v in val.items()}
        return val

    new_nodes = tuple(replace(n, args=_bind(n.args)) for n in program.nodes)
    new_inputs = {k: v for k, v in program.inputs.items() if k not in static_inputs}
    new_outputs = {
        k: (v if not (v.startswith("$input:") and v[7:] in static_inputs) else v)
        for k, v in program.outputs.items()
    }
    guards = list(program.applicability_guards)
    for k, v in sorted(static_inputs.items()):
        guards.append(
            CJIRGuard(
                kind="static_binding",
                target=k,
                expected=v,
                description=f"Specialized on constant {k}",
            )
        )
    bound = replace(
        program,
        program_id=f"{program.program_id}_pe_{hashlib.sha256(canonical_json(static_inputs).encode()).hexdigest()[:6]}",
        inputs=new_inputs,
        outputs=new_outputs,
        nodes=new_nodes,
        applicability_guards=tuple(guards),
    )
    optimized, _ = optimize_cjir_dag(bound)
    return optimized


def compile_composition(
    name: str,
    steps: list[dict[str, Any]],
    inputs: dict[str, str | dict[str, Any]],
    outputs: dict[str, str],
    primitives: PrimitiveLibrary,
    *,
    description: str = "",
    static_bindings: dict[str, Any] | None = None,
    guards: list[CJIRGuard] | None = None,
    origin_adapter: str = "cli",
    origin_model: str = "deterministic",
) -> CJIRProgram:
    """Compile a typed sequence/DAG of existing L0 primitives into an optimized CJIRProgram."""
    typed_inputs = {k: CJIRType.from_dict(v) for k, v in inputs.items()}
    allowed_effects: set[str] = {"PURE"}
    allowed_caps: set[str] = {"PURE"}
    nodes: list[CJIRNode] = []

    for idx, step in enumerate(steps):
        nid = step.get("id") or f"n{idx}"
        kind = step.get("kind", "PRIMITIVE")
        op_ref = step["op_ref"]
        args = dict(step.get("args", {}))
        deps = tuple(step.get("depends_on", ()))

        if kind == "PRIMITIVE":
            spec = primitives.get(op_ref)
            effects = spec.effects
            caps = spec.capabilities
            out_type = spec.output_type
        elif kind == "MODEL_SEMANTIC":
            effects = ("MODEL_INFERENCE",)
            caps = ("MODEL_HOST_ESCALATION",)
            out_type = CJIRType.from_dict(step.get("out_type", "json"))
        else:
            effects = tuple(step.get("effects", ("PURE",)))
            caps = tuple(step.get("capabilities_required", ("PURE",)))
            out_type = CJIRType.from_dict(step.get("out_type", "any"))

        allowed_effects.update(effects)
        allowed_caps.update(caps)
        nodes.append(
            CJIRNode(
                id=nid,
                kind=kind,
                op_ref=op_ref,
                args=args,
                out_type=out_type,
                effects=effects,
                capabilities_required=caps,
                budget=ResourceBudget.from_dict(step.get("budget")),
                depends_on=deps,
                on_failure=step.get("on_failure", "escalate"),
                escalation_level=step.get("escalation_level"),
                provenance={"compiled_step": idx},
            )
        )

    sum_cpu = sum(n.budget.cpu_s for n in nodes)
    sum_out = sum(n.budget.output_bytes for n in nodes)
    sum_tok = sum(n.budget.model_tokens for n in nodes)
    max_mem = max((n.budget.mem_mb for n in nodes), default=256)
    max_wall = sum(n.budget.wall_s for n in nodes)
    prog_id = _make_id("hrn", canonical_json({"name": name, "steps": steps, "inputs": list(inputs.keys())}))
    program = CJIRProgram(
        program_id=prog_id,
        name=name,
        version="1.0.0",
        description=description,
        inputs=typed_inputs,
        outputs=outputs,
        applicability_guards=tuple(guards or ()),
        nodes=tuple(nodes),
        allowed_effects=tuple(sorted(allowed_effects)),
        allowed_capabilities=tuple(sorted(allowed_caps)),
        total_budget=ResourceBudget(
            cpu_s=min(60.0, max(15.0, sum_cpu)),
            mem_mb=min(1024, max(512, max_mem)),
            wall_s=min(120.0, max(30.0, max_wall)),
            output_bytes=min(5 * 1024 * 1024, max(524_288, sum_out)),
            model_tokens=min(200_000, max(16_000 if "MODEL_INFERENCE" in allowed_effects else 0, sum_tok)),
        ),
        provenance={"origin_adapter": origin_adapter, "origin_model": origin_model},
    )
    if static_bindings:
        program = partial_evaluate_program(program, static_bindings)
    optimized, _ = optimize_cjir_dag(program)
    return optimized
