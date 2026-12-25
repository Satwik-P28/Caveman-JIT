"""Effect-aware CJIR DAG optimization passes (CSE, DCE, constant propagation, batch fusion, levelization)."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import replace
from typing import Any

from ..ir.nodes import CJIRNode, CJIRProgram
from ..ir.serializer import canonical_json
from ..ir.verifier import verify_cjir


def _is_pure_read(node: CJIRNode) -> bool:
    return set(node.effects).issubset({"PURE"}) and node.kind in {"CONST", "PRIMITIVE", "MAP_BATCH"}


def _replace_refs(val: Any, rename: dict[str, str]) -> Any:
    if isinstance(val, str):
        if val.startswith("$node:"):
            rest = val[6:]
            root, *tail = rest.split(".", 1)
            if root in rename:
                return f"$node:{rename[root]}" + (f".{tail[0]}" if tail else "")
        return val
    if isinstance(val, list):
        return [_replace_refs(v, rename) for v in val]
    if isinstance(val, dict):
        return {k: _replace_refs(v, rename) for k, v in val.items()}
    return val


def _collect_node_refs(val: Any) -> set[str]:
    refs: set[str] = set()
    if isinstance(val, str) and val.startswith("$node:"):
        refs.add(val[6:].split(".", 1)[0])
    elif isinstance(val, list):
        for item in val:
            refs.update(_collect_node_refs(item))
    elif isinstance(val, dict):
        for v in val.values():
            refs.update(_collect_node_refs(v))
    return refs


def optimize_cjir_dag(program: CJIRProgram) -> tuple[CJIRProgram, dict[str, Any]]:
    """Run semantically sound, effect-aware optimization passes on a CJIRProgram."""
    stats = {
        "nodes_before": len(program.nodes),
        "const_propagated": 0,
        "cse_eliminated": 0,
        "dce_eliminated": 0,
    }
    nodes = list(program.nodes)

    # 1. Constant propagation (only pure CONST nodes holding JSON scalar literals)
    consts: dict[str, Any] = {}
    for n in nodes:
        if n.kind == "CONST" and "value" in n.args and isinstance(n.args["value"], (int, float, bool, str, type(None))):
            consts[n.id] = n.args["value"]

    def _subst_const(val: Any) -> tuple[Any, int]:
        if isinstance(val, str) and val.startswith("$node:"):
            target = val[6:]
            if target in consts:
                return consts[target], 1
            return val, 0
        if isinstance(val, list):
            out, cnt = [], 0
            for item in val:
                nv, c = _subst_const(item)
                out.append(nv)
                cnt += c
            return out, cnt
        if isinstance(val, dict):
            out_d, cnt = {}, 0
            for k, v in val.items():
                nv, c = _subst_const(v)
                out_d[k] = nv
                cnt += c
            return out_d, cnt
        return val, 0

    prop_nodes: list[CJIRNode] = []
    for n in nodes:
        new_args, c = _subst_const(n.args)
        if c > 0:
            stats["const_propagated"] += c
            new_deps = tuple(d for d in n.depends_on if d not in consts)
            n = replace(n, args=new_args, depends_on=new_deps)
        prop_nodes.append(n)
    nodes = prop_nodes

    # 2. Pure Common Subexpression Elimination (never merges effectful or MODEL_SEMANTIC nodes!)
    seen_expr: dict[str, str] = {}
    rename: dict[str, str] = {}
    cse_nodes: list[CJIRNode] = []
    for n in nodes:
        new_args = _replace_refs(n.args, rename)
        new_deps = tuple(dict.fromkeys(rename.get(d, d) for d in n.depends_on))
        n = replace(n, args=new_args, depends_on=new_deps)
        if _is_pure_read(n):
            key = canonical_json({"kind": n.kind, "op": n.op_ref, "args": n.args, "deps": list(n.depends_on)})
            if key in seen_expr:
                rename[n.id] = seen_expr[key]
                stats["cse_eliminated"] += 1
                continue
            seen_expr[key] = n.id
        cse_nodes.append(n)
    nodes = cse_nodes

    new_outputs = {}
    for out_k, out_v in program.outputs.items():
        if out_v.startswith("$input:"):
            new_outputs[out_k] = out_v
        else:
            root, *tail = out_v.split(".", 1)
            mapped = rename.get(root, root)
            new_outputs[out_k] = mapped + (f".{tail[0]}" if tail else "")

    # 3. Effect-preserving Dead-Code Elimination (always keep VERIFY, MODEL_SEMANTIC, and write effects)
    node_map = {n.id: n for n in nodes}
    live: set[str] = set()
    stack: list[str] = []
    for out_v in new_outputs.values():
        if not out_v.startswith("$input:"):
            rid = out_v.split(".", 1)[0]
            if rid in node_map and rid not in live:
                live.add(rid)
                stack.append(rid)
    for n in nodes:
        if n.kind in {"VERIFY", "MODEL_SEMANTIC"} or not _is_pure_read(n):
            if n.id not in live:
                live.add(n.id)
                stack.append(n.id)
    while stack:
        cur = stack.pop()
        cn = node_map[cur]
        deps = set(cn.depends_on) | _collect_node_refs(cn.args)
        for d in deps:
            if d in node_map and d not in live:
                live.add(d)
                stack.append(d)

    final_nodes = tuple(n for n in nodes if n.id in live)
    stats["dce_eliminated"] = len(nodes) - len(final_nodes)
    stats["nodes_after"] = len(final_nodes)

    optimized = replace(program, nodes=final_nodes, outputs=new_outputs)
    return optimized, stats


def compute_parallel_levels(program: CJIRProgram) -> list[list[str]]:
    """Group nodes into dependency-safe parallel topological execution waves."""
    rep = verify_cjir(program)
    if not rep.valid:
        raise ValueError(f"Cannot schedule invalid CJIR: {[i.code for i in rep.errors()]}")
    node_map = {n.id: n for n in program.nodes}
    depth: dict[str, int] = {}
    for nid in rep.topo_order:
        n = node_map[nid]
        deps = set(n.depends_on) | _collect_node_refs(n.args)
        d = 0 if not deps else max(depth[p] + 1 for p in deps if p in depth)
        depth[nid] = d
    levels: dict[int, list[str]] = defaultdict(list)
    for nid, d in depth.items():
        levels[d].append(nid)
    return [sorted(levels[k]) for k in sorted(levels)]


def partial_evaluate_program(
    program: CJIRProgram,
    static_inputs: dict[str, Any],
) -> tuple[CJIRProgram, dict[str, Any]]:
    """Specialize a CJIRProgram wrt statically known JSON-serializable inputs, then optimize."""
    bound = {
        k: v
        for k, v in static_inputs.items()
        if k in program.inputs and isinstance(v, (int, float, bool, str, list, dict, type(None)))
    }

    def _subst_input(val: Any) -> tuple[Any, int]:
        if isinstance(val, str) and val.startswith("$input:"):
            key = val[7:]
            if key in bound:
                return bound[key], 1
            return val, 0
        if isinstance(val, list):
            out, cnt = [], 0
            for item in val:
                nv, c = _subst_input(item)
                out.append(nv)
                cnt += c
            return out, cnt
        if isinstance(val, dict):
            out_d, cnt = {}, 0
            for k, v in val.items():
                nv, c = _subst_input(v)
                out_d[k] = nv
                cnt += c
            return out_d, cnt
        return val, 0

    specialized_nodes: list[CJIRNode] = []
    subs_count = 0
    for n in program.nodes:
        new_args, c = _subst_input(n.args)
        subs_count += c
        specialized_nodes.append(replace(n, args=new_args) if c else n)

    new_outputs = {}
    for k, ref in program.outputs.items():
        if ref.startswith("$input:") and ref[7:] in bound:
            cid = f"_pe_const_{k}"
            specialized_nodes.append(
                CJIRNode(
                    id=cid,
                    kind="CONST",
                    op_ref="const",
                    args={"value": bound[ref[7:]]},
                    out_type=program.inputs[ref[7:]],
                    effects=("PURE",),
                    capabilities_required=("PURE",),
                )
            )
            new_outputs[k] = cid
            subs_count += 1
        else:
            new_outputs[k] = ref

    # Remove fully substituted guards when static_binding holds
    rem_inputs = {k: v for k, v in program.inputs.items() if k not in bound}
    pre_prog = replace(
        program,
        inputs=rem_inputs,
        outputs=new_outputs,
        nodes=tuple(specialized_nodes),
    )
    opt_prog, opt_stats = optimize_cjir_dag(pre_prog)
    return opt_prog, {"inputs_bound": sorted(bound.keys()), "substitutions": subs_count, **opt_stats}


def identify_fused_batches(program: CJIRProgram, *, min_group: int = 3) -> list[dict[str, Any]]:
    """Identify parallel waves of >= min_group pure/read-only nodes sharing the same op_ref eligible for fused batch execution."""
    levels = compute_parallel_levels(program)
    node_map = {n.id: n for n in program.nodes}
    groups: list[dict[str, Any]] = []
    for wave_idx, wave in enumerate(levels):
        by_op: dict[str, list[str]] = defaultdict(list)
        for nid in wave:
            n = node_map[nid]
            if n.kind == "PRIMITIVE" and set(n.effects).issubset({"PURE", "FS_READ"}):
                by_op[n.op_ref].append(nid)
        for op_ref, nids in sorted(by_op.items()):
            if len(nids) >= min_group:
                groups.append({"wave": wave_idx, "op_ref": op_ref, "node_ids": nids, "count": len(nids)})
    return groups

