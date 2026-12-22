"""Lightweight bounded equality-saturation e-graph evaluator for pure pipeline/algebraic terms.

Purpose: empirically evaluate whether e-graphs justify their overhead vs linear-time DAG passes.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class ENode:
    op: str
    args: tuple[int | str, ...]  # int = child e-class ID, str = variable/constant leaf


class BoundedEGraph:
    """Minimal union-find e-graph supporting bounded rewrite saturation."""

    def __init__(self, max_nodes: int = 500) -> None:
        self.max_nodes = max_nodes
        self.parents: list[int] = []
        self.memo: dict[ENode, int] = {}
        self.classes: dict[int, set[ENode]] = {}

    def find(self, eid: int) -> int:
        while self.parents[eid] != eid:
            self.parents[eid] = self.parents[self.parents[eid]]
            eid = self.parents[eid]
        return eid

    def add(self, node: ENode) -> int:
        canon_args = tuple(self.find(a) if isinstance(a, int) else a for a in node.args)
        cnode = ENode(node.op, canon_args)
        if cnode in self.memo:
            return self.find(self.memo[cnode])
        if len(self.parents) >= self.max_nodes:
            raise RuntimeError("egraph_node_limit_exceeded")
        eid = len(self.parents)
        self.parents.append(eid)
        self.memo[cnode] = eid
        self.classes[eid] = {cnode}
        return eid

    def union(self, a: int, b: int) -> int:
        ra, rb = self.find(a), self.find(b)
        if ra == rb:
            return ra
        if ra > rb:
            ra, rb = rb, ra
        self.parents[rb] = ra
        self.classes[ra].update(self.classes.pop(rb, set()))
        return ra

    def add_expr(self, expr: Any) -> int:
        if isinstance(expr, tuple):
            op = expr[0]
            children = tuple(self.add_expr(c) for c in expr[1:])
            return self.add(ENode(op, children))
        return self.add(ENode("leaf", (str(expr),)))

    def saturate_pipeline_rules(self, max_iters: int = 5) -> dict[str, int]:
        """Apply sound pure pipeline/algebraic rewrite rules until fixpoint or bound."""
        rewrites = 0
        iters = 0
        for iters in range(1, max_iters + 1):
            pending: list[tuple[int, int]] = []
            for eid, nodes in list(self.classes.items()):
                for n in list(nodes):
                    # Rule 1: map(f, map(g, x)) == map_fused(f, g, x)
                    if n.op == "map" and len(n.args) == 2 and isinstance(n.args[1], int):
                        inner_cls = self.find(n.args[1])
                        for inn in list(self.classes.get(inner_cls, ())):
                            if inn.op == "map" and len(inn.args) == 2:
                                try:
                                    fused = self.add(ENode("map_fused", (n.args[0], inn.args[0], inn.args[1])))
                                    pending.append((eid, fused))
                                except RuntimeError:
                                    break
                    # Rule 2: filter(p1, filter(p2, x)) == filter_and(p1, p2, x)
                    if n.op == "filter" and len(n.args) == 2 and isinstance(n.args[1], int):
                        inner_cls = self.find(n.args[1])
                        for inn in list(self.classes.get(inner_cls, ())):
                            if inn.op == "filter" and len(inn.args) == 2:
                                try:
                                    fused = self.add(ENode("filter_and", (n.args[0], inn.args[0], inn.args[1])))
                                    pending.append((eid, fused))
                                except RuntimeError:
                                    break
                    # Rule 3: add(x, 0) == x ; mul(x, 1) == x
                    if n.op == "add" and len(n.args) == 2:
                        l, r = n.args
                        if isinstance(r, int) and ENode("leaf", ("0",)) in self.classes.get(self.find(r), ()):
                            pending.append((eid, l))
                    if n.op == "mul" and len(n.args) == 2:
                        l, r = n.args
                        if isinstance(r, int) and ENode("leaf", ("1",)) in self.classes.get(self.find(r), ()):
                            pending.append((eid, l))
            if not pending:
                break
            merged = 0
            for a, b in pending:
                if self.find(a) != self.find(b):
                    self.union(a, b)
                    rewrites += 1
                    merged += 1
            if merged == 0:
                break
        return {"iterations": iters, "rewrites": rewrites, "classes": len(self.classes)}

    def extract_best(self, root_id: int) -> tuple[int, Any]:
        """Extract minimum-node-cost expression from e-class."""
        costs = {"leaf": 0, "map": 10, "filter": 10, "map_fused": 12, "filter_and": 12, "add": 2, "mul": 3}
        best: dict[int, tuple[int, Any]] = {}
        for _ in range(len(self.classes) + 2):
            changed = False
            for eid, nodes in self.classes.items():
                for n in nodes:
                    if n.op == "leaf":
                        cand = (0, n.args[0])
                    else:
                        if any(not isinstance(a, int) or self.find(a) not in best for a in n.args):
                            continue
                        sub_cost = sum(best[self.find(a)][0] for a in n.args if isinstance(a, int))
                        sub_expr = (n.op,) + tuple(best[self.find(a)][1] for a in n.args if isinstance(a, int))
                        cand = (costs.get(n.op, 5) + sub_cost, sub_expr)
                    if eid not in best or cand[0] < best[eid][0]:
                        best[eid] = cand
                        changed = True
            if not changed:
                break
        return best[self.find(root_id)]


def benchmark_egraph_vs_linear(expr: Any) -> dict[str, Any]:
    """Compare bounded e-graph saturation cost vs simple recursive fusion pass."""
    t0 = time.perf_counter()
    eg = BoundedEGraph()
    root = eg.add_expr(expr)
    sat_stats = eg.saturate_pipeline_rules()
    eg_cost, eg_best = eg.extract_best(root)
    eg_ms = (time.perf_counter() - t0) * 1000.0

    def _linear_fuse(e: Any) -> Any:
        if not isinstance(e, tuple):
            return e
        op = e[0]
        args = tuple(_linear_fuse(c) for c in e[1:])
        if op == "map" and isinstance(args[1], tuple) and args[1][0] == "map":
            return ("map_fused", args[0], args[1][1], args[1][2])
        if op == "filter" and isinstance(args[1], tuple) and args[1][0] == "filter":
            return ("filter_and", args[0], args[1][1], args[1][2])
        if op == "add" and args[1] == 0:
            return args[0]
        if op == "mul" and args[1] == 1:
            return args[0]
        return (op,) + args

    t1 = time.perf_counter()
    lin_best = _linear_fuse(expr)
    lin_ms = (time.perf_counter() - t1) * 1000.0
    return {
        "egraph_ms": round(eg_ms, 4),
        "linear_ms": round(lin_ms, 4),
        "egraph_stats": sat_stats,
        "egraph_cost": eg_cost,
        "egraph_expr": str(eg_best),
        "linear_expr": str(lin_best),
    }
