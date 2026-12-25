"""Static verifier for CJIR programs (SSA, acyclicity, types, effects, capabilities, finite aggregate budgets)."""

from __future__ import annotations

import math
from collections import defaultdict, deque
from dataclasses import dataclass, field
from typing import Any, Mapping

from .nodes import DEFAULT_SYSTEM_CEILINGS, VALID_EFFECTS, VALID_NODE_KINDS, CJIRProgram
from .types import CJIRType, is_type_compatible


@dataclass(frozen=True)
class VerificationIssue:
    code: str
    message: str
    node_id: str | None = None
    severity: str = "error"  # "error" | "warning"


@dataclass
class VerificationReport:
    valid: bool
    issues: list[VerificationIssue] = field(default_factory=list)
    topo_order: list[str] = field(default_factory=list)

    def errors(self) -> list[VerificationIssue]:
        return [i for i in self.issues if i.severity == "error"]

    def to_dict(self) -> dict[str, Any]:
        return {
            "valid": self.valid,
            "topo_order": list(self.topo_order),
            "issues": [
                {
                    "code": i.code,
                    "message": i.message,
                    "node_id": i.node_id,
                    "severity": i.severity,
                }
                for i in self.issues
            ],
        }


def _extract_refs(value: Any) -> list[str]:
    refs: list[str] = []
    if isinstance(value, str):
        if value.startswith("$node:") or value.startswith("$input:"):
            refs.append(value)
    elif isinstance(value, list):
        for item in value:
            refs.extend(_extract_refs(item))
    elif isinstance(value, dict):
        for v in value.values():
            refs.extend(_extract_refs(v))
    return refs


def _ref_root_id(ref: str) -> str:
    body = ref.split(":", 1)[1]
    return body.split(".", 1)[0]


def verify_cjir(
    program: CJIRProgram,
    available_primitives: Mapping[str, Any] | None = None,
    system_ceilings: Mapping[str, float | int] | None = None,
) -> VerificationReport:
    """Statically verify CJIR soundness before lowering or execution."""
    if available_primitives is None:
        from ..primitives import build_default_primitives

        available_primitives = build_default_primitives().all_specs()

    ceilings = dict(DEFAULT_SYSTEM_CEILINGS)
    if system_ceilings:
        ceilings.update(system_ceilings)

    issues: list[VerificationIssue] = []

    if not program.program_id or not program.name:
        issues.append(VerificationIssue("BAD_HEADER", "program_id and name must be non-empty"))

    allowed_eff = set(program.allowed_effects)
    for eff in allowed_eff:
        if eff not in VALID_EFFECTS:
            issues.append(VerificationIssue("UNKNOWN_EFFECT", f"Unknown effect {eff!r}"))
    allowed_caps = set(program.allowed_capabilities)

    # Check total budget bounds (including finiteness to reject NaN/Inf)
    tb = program.total_budget
    for attr, ceil_key in [
        ("cpu_s", "max_cpu_s"),
        ("mem_mb", "max_mem_mb"),
        ("wall_s", "max_wall_s"),
        ("output_bytes", "max_output_bytes"),
    ]:
        val = getattr(tb, attr)
        if not isinstance(val, (int, float)) or isinstance(val, bool) or not math.isfinite(val):
            issues.append(VerificationIssue("BAD_BUDGET", f"total_budget.{attr} must be finite numeric"))
        elif val <= 0:
            issues.append(VerificationIssue("BAD_BUDGET", f"total_budget.{attr} must be > 0"))
        elif val > ceilings[ceil_key]:
            issues.append(
                VerificationIssue(
                    "BUDGET_EXCEEDS_CEILING",
                    f"total_budget.{attr}={val} exceeds ceiling {ceilings[ceil_key]}",
                )
            )
    if not isinstance(tb.model_tokens, int) or isinstance(tb.model_tokens, bool) or tb.model_tokens < 0 or tb.model_tokens > ceilings["max_model_tokens"]:
        issues.append(
            VerificationIssue(
                "BAD_MODEL_BUDGET",
                f"total_budget.model_tokens={tb.model_tokens} out of [0, {ceilings['max_model_tokens']}]",
            )
        )

    # Check SSA uniqueness
    node_map = {}
    for node in program.nodes:
        if not node.id:
            issues.append(VerificationIssue("EMPTY_NODE_ID", "Node id must be non-empty"))
            continue
        if node.id in node_map:
            issues.append(
                VerificationIssue("SSA_DUPLICATE", f"Duplicate SSA node id {node.id!r}", node.id)
            )
        node_map[node.id] = node

    if not program.outputs:
        issues.append(VerificationIssue("NO_OUTPUTS", "Program must declare at least one output"))

    adj: dict[str, set[str]] = defaultdict(set)
    indeg: dict[str, int] = {nid: 0 for nid in node_map}
    has_model_node = False
    sum_cpu = 0.0
    sum_out = 0
    sum_tok = 0
    max_mem = 0

    for node in program.nodes:
        if node.id not in node_map:
            continue
        if node.kind not in VALID_NODE_KINDS:
            issues.append(
                VerificationIssue("INVALID_KIND", f"Unknown node kind {node.kind!r}", node.id)
            )
        elif node.kind == "HARNESS_CALL":
            issues.append(
                VerificationIssue(
                    "UNSUPPORTED_NODE_KIND",
                    "HARNESS_CALL is not executable directly; compose inline or lower nodes",
                    node.id,
                )
            )
        elif node.kind == "SANDBOX_EXEC":
            code_arg = node.args.get("code")
            if not isinstance(code_arg, str) or not code_arg.strip():
                issues.append(
                    VerificationIssue(
                        "BAD_SANDBOX_CODE",
                        "SANDBOX_EXEC node requires non-empty string args['code']",
                        node.id,
                    )
                )
            if "FS_WRITE_WORKSPACE" in node.capabilities_required or "FS_WRITE_WORKSPACE" in allowed_caps:
                issues.append(
                    VerificationIssue(
                        "UNSAFE_SANDBOX_CAPABILITY",
                        "SANDBOX_EXEC denies FS_WRITE_WORKSPACE capability",
                        node.id,
                    )
                )
        elif node.kind == "VERIFY":
            has_check = any(k in node.args for k in ("predicate", "passed", "expected"))
            if not has_check:
                issues.append(
                    VerificationIssue(
                        "EMPTY_VERIFY_NODE",
                        "VERIFY node must declare 'predicate', 'passed', or 'expected' assertion",
                        node.id,
                    )
                )

        node_eff = set(node.effects)
        node_caps = set(node.capabilities_required)
        for eff in node_eff:
            if eff not in VALID_EFFECTS:
                issues.append(
                    VerificationIssue("UNKNOWN_EFFECT", f"Unknown effect {eff!r}", node.id)
                )
            elif eff not in allowed_eff:
                issues.append(
                    VerificationIssue(
                        "UNAUTHORIZED_EFFECT",
                        f"Node requires effect {eff!r} not in program.allowed_effects",
                        node.id,
                    )
                )
        for cap in node_caps:
            if cap not in allowed_caps:
                issues.append(
                    VerificationIssue(
                        "UNAUTHORIZED_CAPABILITY",
                        f"Node requires capability {cap!r} not in program.allowed_capabilities",
                        node.id,
                    )
                )

        # Node budget checks (finiteness + positivity + non-negative model_tokens)
        nb = node.budget
        nb_finite = True
        for attr in ("cpu_s", "mem_mb", "wall_s", "output_bytes"):
            v = getattr(nb, attr)
            if not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v) or v <= 0:
                issues.append(VerificationIssue("BAD_BUDGET", f"Node budget.{attr} must be finite and > 0", node.id))
                nb_finite = False
        if not isinstance(nb.model_tokens, int) or isinstance(nb.model_tokens, bool) or nb.model_tokens < 0:
            issues.append(VerificationIssue("BAD_MODEL_BUDGET", "Node budget.model_tokens must be int >= 0", node.id))
            nb_finite = False
        if nb_finite:
            sum_cpu += float(nb.cpu_s)
            sum_out += int(nb.output_bytes)
            sum_tok += int(nb.model_tokens)
            max_mem = max(max_mem, int(nb.mem_mb))
            if (
                nb.cpu_s > tb.cpu_s
                or nb.mem_mb > tb.mem_mb
                or nb.wall_s > tb.wall_s
                or nb.output_bytes > tb.output_bytes
                or nb.model_tokens > tb.model_tokens
            ):
                issues.append(
                    VerificationIssue(
                        "NODE_BUDGET_EXCEEDS_TOTAL",
                        "Node budget exceeds program total_budget",
                        node.id,
                    )
                )

        if node.kind == "MODEL_SEMANTIC":
            has_model_node = True
            if "MODEL_INFERENCE" not in node_eff:
                issues.append(
                    VerificationIssue(
                        "MISSING_MODEL_EFFECT",
                        "MODEL_SEMANTIC node must declare MODEL_INFERENCE effect",
                        node.id,
                    )
                )
            if node.escalation_level not in (4, 5):
                issues.append(
                    VerificationIssue(
                        "BAD_ESCALATION_LEVEL",
                        "MODEL_SEMANTIC node must declare escalation_level in {4, 5}",
                        node.id,
                    )
                )
            if nb.model_tokens <= 0:
                issues.append(
                    VerificationIssue(
                        "MISSING_MODEL_BUDGET",
                        "MODEL_SEMANTIC node must declare model_tokens > 0",
                        node.id,
                    )
                )

        # Primitive & MAP_BATCH existence + effect/capability conformance checks
        prim_spec = None
        if node.kind in {"PRIMITIVE", "MAP_BATCH"}:
            if node.op_ref not in available_primitives:
                issues.append(
                    VerificationIssue(
                        "UNKNOWN_PRIMITIVE",
                        f"{node.kind} op_ref {node.op_ref!r} not found in primitive library",
                        node.id,
                    )
                )
            else:
                prim_spec = available_primitives[node.op_ref]
                req_eff = set(getattr(prim_spec, "effects", ()))
                req_caps = set(getattr(prim_spec, "capabilities", ()))
                missing_eff = req_eff - node_eff
                if missing_eff:
                    issues.append(
                        VerificationIssue(
                            "MISSING_PRIMITIVE_EFFECT",
                            f"Node {node.op_ref!r} under-declares effects: {sorted(missing_eff)}",
                            node.id,
                        )
                    )
                missing_caps = req_caps - node_caps
                if missing_caps:
                    issues.append(
                        VerificationIssue(
                            "MISSING_PRIMITIVE_CAPABILITY",
                            f"Node {node.op_ref!r} under-declares capabilities: {sorted(missing_caps)}",
                            node.id,
                        )
                    )

        deps: set[str] = set()
        for dep_id in node.depends_on:
            if dep_id not in node_map:
                issues.append(
                    VerificationIssue(
                        "UNDEFINED_DEP", f"depends_on references undefined node {dep_id!r}", node.id
                    )
                )
            else:
                deps.add(dep_id)

        for arg_name, arg_val in node.args.items():
            for ref in _extract_refs(arg_val):
                root = _ref_root_id(ref)
                is_dotted = "." in ref.split(":", 1)[1]
                if ref.startswith("$input:"):
                    if root not in program.inputs:
                        issues.append(
                            VerificationIssue(
                                "UNDEFINED_INPUT",
                                f"Arg {arg_name!r} references undefined input {root!r}",
                                node.id,
                            )
                        )
                    else:
                        actual_t = program.inputs[root]
                        if is_dotted and actual_t.base not in {"dict", "json", "any"}:
                            issues.append(
                                VerificationIssue(
                                    "TYPE_MISMATCH",
                                    f"Dotted access on input {root!r} requires dict/json/any, got {actual_t.base}",
                                    node.id,
                                )
                            )
                        elif (
                            not is_dotted
                            and node.kind == "PRIMITIVE"
                            and prim_spec is not None
                            and arg_name in getattr(prim_spec, "input_types", {})
                        ):
                            exp_t = prim_spec.input_types[arg_name]
                            if isinstance(exp_t, str):
                                exp_t = CJIRType.from_dict(exp_t)
                            if not is_type_compatible(actual_t, exp_t):
                                issues.append(
                                    VerificationIssue(
                                        "TYPE_MISMATCH",
                                        f"Arg {arg_name!r}: input {root!r} ({actual_t.base}) incompatible with {exp_t.base}",
                                        node.id,
                                    )
                                )
                else:
                    if root not in node_map:
                        issues.append(
                            VerificationIssue(
                                "UNDEFINED_NODE_REF",
                                f"Arg {arg_name!r} references undefined node {root!r}",
                                node.id,
                            )
                        )
                    else:
                        deps.add(root)
                        actual_t = node_map[root].out_type
                        if is_dotted and actual_t.base not in {"dict", "json", "any"}:
                            issues.append(
                                VerificationIssue(
                                    "TYPE_MISMATCH",
                                    f"Dotted access on node {root!r} requires dict/json/any, got {actual_t.base}",
                                    node.id,
                                )
                            )
                        elif (
                            not is_dotted
                            and node.kind == "PRIMITIVE"
                            and prim_spec is not None
                            and arg_name in getattr(prim_spec, "input_types", {})
                        ):
                            exp_t = prim_spec.input_types[arg_name]
                            if isinstance(exp_t, str):
                                exp_t = CJIRType.from_dict(exp_t)
                            if not is_type_compatible(actual_t, exp_t):
                                issues.append(
                                    VerificationIssue(
                                        "TYPE_MISMATCH",
                                        f"Arg {arg_name!r}: node {root!r} ({actual_t.base}) incompatible with {exp_t.base}",
                                        node.id,
                                    )
                                )

        if node.id in deps:
            issues.append(VerificationIssue("SELF_CYCLE", "Node cannot depend on itself", node.id))
        for d in deps:
            if d in node_map and node.id not in adj[d]:
                adj[d].add(node.id)
                indeg[node.id] += 1

    # Aggregate node budget checks against total_budget
    if len(program.nodes) > 0:
        if math.isfinite(tb.cpu_s) and sum_cpu > tb.cpu_s + 1e-9:
            issues.append(
                VerificationIssue(
                    "AGGREGATE_BUDGET_EXCEEDED",
                    f"Sum of node cpu_s ({sum_cpu:.2f}) exceeds total_budget.cpu_s ({tb.cpu_s:.2f})",
                )
            )
        if sum_out > tb.output_bytes:
            issues.append(
                VerificationIssue(
                    "AGGREGATE_BUDGET_EXCEEDED",
                    f"Sum of node output_bytes ({sum_out}) exceeds total_budget.output_bytes ({tb.output_bytes})",
                )
            )
        if sum_tok > tb.model_tokens:
            issues.append(
                VerificationIssue(
                    "AGGREGATE_BUDGET_EXCEEDED",
                    f"Sum of node model_tokens ({sum_tok}) exceeds total_budget.model_tokens ({tb.model_tokens})",
                )
            )
        if max_mem > tb.mem_mb:
            issues.append(
                VerificationIssue(
                    "AGGREGATE_BUDGET_EXCEEDED",
                    f"Max node mem_mb ({max_mem}) exceeds total_budget.mem_mb ({tb.mem_mb})",
                )
            )

    for out_name, out_ref in program.outputs.items():
        if out_ref.startswith("$input:"):
            root = _ref_root_id(out_ref)
            is_dotted = "." in out_ref.split(":", 1)[1]
            if root not in program.inputs:
                issues.append(
                    VerificationIssue(
                        "UNDEFINED_OUTPUT_REF",
                        f"Output {out_name!r} references undefined input {root!r}",
                    )
                )
            elif is_dotted and program.inputs[root].base not in {"dict", "json", "any"}:
                issues.append(
                    VerificationIssue(
                        "TYPE_MISMATCH",
                        f"Output {out_name!r} dotted access requires dict/json/any input",
                    )
                )
        else:
            root = out_ref.split(".", 1)[0]
            is_dotted = "." in out_ref
            if root not in node_map:
                issues.append(
                    VerificationIssue(
                        "UNDEFINED_OUTPUT_REF",
                        f"Output {out_name!r} references undefined node {root!r}",
                    )
                )
            elif is_dotted and node_map[root].out_type.base not in {"dict", "json", "any"}:
                issues.append(
                    VerificationIssue(
                        "TYPE_MISMATCH",
                        f"Output {out_name!r} dotted access requires dict/json/any node",
                    )
                )

    queue = deque(sorted(nid for nid, deg in indeg.items() if deg == 0))
    topo: list[str] = []
    while queue:
        cur = queue.popleft()
        topo.append(cur)
        for nxt in sorted(adj[cur]):
            indeg[nxt] -= 1
            if indeg[nxt] == 0:
                queue.append(nxt)

    if len(topo) != len(node_map):
        cycle_nodes = sorted(nid for nid in node_map if nid not in topo)
        issues.append(
            VerificationIssue(
                "CYCLE_DETECTED", f"Cycle detected involving nodes: {cycle_nodes}"
            )
        )

    if has_model_node and "MODEL_INFERENCE" not in allowed_eff:
        issues.append(
            VerificationIssue(
                "UNAUTHORIZED_EFFECT",
                "Program contains MODEL_SEMANTIC node without MODEL_INFERENCE in allowed_effects",
            )
        )

    valid = not any(i.severity == "error" for i in issues)
    return VerificationReport(valid=valid, issues=issues, topo_order=topo)
