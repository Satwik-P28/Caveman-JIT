"""Tracing JIT specialization: pattern mining, guard synthesis, replay qualification, and deoptimization."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..compiler.micro_harness import compile_composition
from ..ir.nodes import CJIRGuard, CJIRProgram
from ..primitives.base import PrimitiveLibrary
from .tracer import TraceEvent, infer_arg_shapes

MAX_POLYMORPHIC_DEGREE = 4


@dataclass(frozen=True)
class SpecializedCandidate:
    pattern_ops: tuple[str, ...]
    occurrence_count: int
    program: CJIRProgram
    invariant_args: dict[str, Any]
    varying_args: tuple[str, ...]
    guard_kind: str  # "monomorphic" | "polymorphic" | "megamorphic_fallback"
    replay_passed: bool
    replay_detail: str


def evaluate_guards(
    guards: list[dict[str, Any]] | tuple[CJIRGuard, ...],
    inputs: dict[str, Any],
    dependencies: dict[str, str] | None = None,
) -> tuple[bool, str]:
    """Validate applicability guards before executing a specialized harness hot path."""
    deps = dependencies or {}
    shapes = infer_arg_shapes(inputs)
    for g in guards:
        gd = g.to_dict() if isinstance(g, CJIRGuard) else g
        kind = gd["kind"]
        target = gd["target"]
        expected = gd["expected"]
        if kind == "type_eq":
            actual_shape = shapes.get(target)
            if actual_shape != expected:
                return False, f"guard_miss:type_eq:{target}:{actual_shape}!={expected}"
        elif kind == "shape_union":
            actual_shape = shapes.get(target)
            if actual_shape not in expected:
                return False, f"guard_miss:shape_union:{target}:{actual_shape}_not_in_{expected}"
        elif kind == "static_binding":
            if target in inputs and inputs[target] != expected:
                return False, f"guard_miss:static_binding:{target}:{inputs[target]}!={expected}"
        elif kind == "schema_keys":
            val = inputs.get(target)
            if not isinstance(val, dict) or not set(expected).issubset(val.keys()):
                return False, f"guard_miss:schema_keys:{target}"
        elif kind == "dep_fingerprint":
            if deps.get(target) != expected:
                return False, f"guard_miss:dep_fingerprint:{target}"
        else:
            return False, f"guard_miss:unknown_kind:{kind}"
    return True, "ok"


def mine_and_specialize(
    grouped_traces: dict[str, list[TraceEvent]],
    primitives: PrimitiveLibrary,
    *,
    min_occurrences: int = 2,
    workspace_root: Path | None = None,
    origin_adapter: str = "cli",
    origin_model: str = "trace-jit",
) -> list[SpecializedCandidate]:
    """Identify recurring deterministic op sequences, stitch into parameterized CJIR, and replay-qualify."""
    # Group traces by exact successful primitive sequence tuple
    buckets: dict[tuple[str, ...], list[list[TraceEvent]]] = defaultdict(list)
    for tid, events in grouped_traces.items():
        if not events or any(e.status != "ok" for e in events):
            continue
        if any(not primitives.has(e.op) for e in events):
            continue
        seq = tuple(e.op for e in events)
        buckets[seq].append(events)

    candidates: list[SpecializedCandidate] = []
    for seq, runs in sorted(buckets.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        if len(runs) < min_occurrences:
            continue

        # Identify invariant constants vs varying parameters per step argument
        invariant: dict[str, Any] = {}
        varying: list[str] = []
        observed_shapes: dict[str, set[str]] = defaultdict(set)
        steps: list[dict[str, Any]] = []
        inputs_spec: dict[str, str] = {}

        for s_idx, op in enumerate(seq):
            all_keys = sorted({k for r in runs for k in r[s_idx].args.keys()})
            step_args: dict[str, Any] = {}
            for k in all_keys:
                param_name = f"s{s_idx}_{k}"
                vals = [r[s_idx].args.get(k) for r in runs]
                first = vals[0]
                if all(v == first for v in vals):
                    invariant[param_name] = first
                    step_args[k] = first
                else:
                    varying.append(param_name)
                    step_args[k] = f"$input:{param_name}"
                    for v in vals:
                        sh = infer_arg_shapes({k: v}).get(k, "any")
                        observed_shapes[param_name].add(sh)
                    # Map primitive shape to CJIR base type
                    sh_set = observed_shapes[param_name]
                    base = next(iter(sh_set)).split("(", 1)[0] if len(sh_set) == 1 else "any"
                    if base not in {"int", "float", "bool", "str", "list", "dict", "any"}:
                        base = "any"
                    inputs_spec[param_name] = base
            steps.append(
                {
                    "id": f"n{s_idx}",
                    "kind": "PRIMITIVE",
                    "op_ref": op,
                    "args": step_args,
                    "depends_on": [f"n{s_idx - 1}"] if s_idx > 0 else [],
                }
            )

        # Build monomorphic / polymorphic guards (or flag megamorphic fallback)
        guards: list[CJIRGuard] = []
        max_deg = max((len(s) for s in observed_shapes.values()), default=1)
        if max_deg > MAX_POLYMORPHIC_DEGREE:
            guard_kind = "megamorphic_fallback"
        elif max_deg == 1:
            guard_kind = "monomorphic"
            for pname, sh_set in sorted(observed_shapes.items()):
                guards.append(CJIRGuard("type_eq", pname, next(iter(sh_set)), "Monomorphic trace guard"))
        else:
            guard_kind = "polymorphic"
            for pname, sh_set in sorted(observed_shapes.items()):
                guards.append(CJIRGuard("shape_union", pname, sorted(sh_set), "Polymorphic trace guard"))

        program = compile_composition(
            name=f"jit_{'_'.join(op.replace('.', '_') for op in seq)[:48]}",
            steps=steps,
            inputs=inputs_spec,
            outputs={"result": f"n{len(seq) - 1}"},
            primitives=primitives,
            description=f"Trace-specialized harness from {len(runs)} cold executions",
            guards=guards,
            origin_adapter=origin_adapter,
            origin_model=origin_model,
        )

        # SkillCache-style replay qualification on the most recent observed trace
        replay_ok = True
        replay_detail = "replay_verified"
        if guard_kind == "megamorphic_fallback":
            replay_ok = False
            replay_detail = "megamorphic_shape_explosion_fallback"
        else:
            sample_run = runs[-1]
            from ..ir.serializer import compute_value_hash

            for s_idx, ev in enumerate(sample_run):
                try:
                    out = primitives.execute(ev.op, ev.args, workspace_root=workspace_root)
                    got_hash = compute_value_hash(out)
                    if got_hash != ev.output_hash:
                        replay_ok = False
                        replay_detail = f"replay_hash_mismatch_step_{s_idx}"
                        break
                except Exception as exc:
                    replay_ok = False
                    replay_detail = f"replay_error_step_{s_idx}:{exc}"
                    break

        candidates.append(
            SpecializedCandidate(
                pattern_ops=seq,
                occurrence_count=len(runs),
                program=program,
                invariant_args=invariant,
                varying_args=tuple(varying),
                guard_kind=guard_kind,
                replay_passed=replay_ok,
                replay_detail=replay_detail,
            )
        )
    return candidates
