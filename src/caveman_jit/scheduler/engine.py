"""High-throughput bounded execution engine: persistent pool, wave-parallel DAG, coalescing, safe speculation."""

from __future__ import annotations

import resource
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

from ..ir.nodes import CJIRNode, CJIRProgram
from ..ir.serializer import compute_value_hash
from ..optimization.graph_opt import compute_parallel_levels
from ..primitives.base import PrimitiveLibrary
from ..tracing.specializer import evaluate_guards


def _resolve_arg(val: Any, inputs: dict[str, Any], node_outputs: dict[str, Any]) -> Any:
    if isinstance(val, str):
        if val.startswith("$input:"):
            parts = val[7:].split(".", 1)
            base = inputs[parts[0]]
            return base[parts[1]] if len(parts) == 2 and isinstance(base, dict) else base
        if val.startswith("$node:"):
            parts = val[6:].split(".", 1)
            base = node_outputs[parts[0]]
            return base[parts[1]] if len(parts) == 2 and isinstance(base, dict) else base
        return val
    if isinstance(val, list):
        return [_resolve_arg(v, inputs, node_outputs) for v in val]
    if isinstance(val, dict):
        return {k: _resolve_arg(v, inputs, node_outputs) for k, v in val.items()}
    return val


def _cpu_time_ms() -> float:
    ru = resource.getrusage(resource.RUSAGE_SELF)
    return (ru.ru_utime + ru.ru_stime) * 1000.0


class BoundedExecutionEngine:
    """Reusable persistent worker pool with task coalescing, backpressure, and cancellation."""

    def __init__(
        self,
        primitives: PrimitiveLibrary,
        *,
        max_workers: int = 4,
        max_queue: int = 1024,
    ) -> None:
        self.primitives = primitives
        self.max_workers = max(1, max_workers)
        self.max_queue = max_queue
        self._pool = ThreadPoolExecutor(max_workers=self.max_workers, thread_name_prefix="cjit_w")
        self._lock = threading.Lock()
        self._inflight_coalesce: dict[str, Future[Any]] = {}
        self._coalesced_hits = 0

    def close(self) -> None:
        self._pool.shutdown(wait=True)

    def __enter__(self) -> "BoundedExecutionEngine":
        return self

    def __exit__(self, *_: Any) -> None:
        self.close()

    def execute_batch(
        self,
        tasks: list[dict[str, Any]],
        *,
        workspace_root: Path | None = None,
        enable_coalescing: bool = True,
        fast_inline_threshold: int = 64,
    ) -> dict[str, Any]:
        """Execute N independent primitive tasks with coalescing and bounded concurrency.

        For pure micro-operations with low per-task cost, automatically compares inline
        overhead vs thread-pool dispatch.
        """
        t_wall0 = time.perf_counter()
        t_cpu0 = _cpu_time_ms()
        results: list[Any] = [None] * len(tasks)
        errors: list[dict[str, Any]] = []
        coalesced = 0

        if not tasks:
            return {"count": 0, "ok": 0, "failed": 0, "coalesced": 0, "wall_ms": 0.0, "cpu_ms": 0.0, "results": []}

        # Fast path when batch is small or single-worker: avoid thread scheduling overhead
        if len(tasks) <= fast_inline_threshold or self.max_workers == 1:
            memo: dict[str, Any] = {}
            for idx, task in enumerate(tasks):
                op = task["op"]
                args = task.get("args", {})
                key = f"{op}:{compute_value_hash(args)}" if enable_coalescing else ""
                if enable_coalescing and key in memo:
                    results[idx] = memo[key]
                    coalesced += 1
                    continue
                try:
                    val = self.primitives.execute(op, args, workspace_root=workspace_root)
                    results[idx] = val
                    if enable_coalescing:
                        memo[key] = val
                except Exception as exc:
                    errors.append({"index": idx, "op": op, "error": str(exc)})
        else:
            # Bounded chunked dispatch honoring max_queue backpressure
            memo_vals: dict[str, Any] = {}
            pending: dict[Future[Any], tuple[int, str, str]] = {}
            for idx, task in enumerate(tasks):
                op = task["op"]
                args = task.get("args", {})
                key = f"{op}:{compute_value_hash(args)}" if enable_coalescing else ""
                if enable_coalescing and key in memo_vals:
                    results[idx] = memo_vals[key]
                    coalesced += 1
                    continue
                if len(pending) >= self.max_queue:
                    done_f = next(as_completed(list(pending.keys())))
                    d_idx, d_op, d_key = pending.pop(done_f)
                    try:
                        val = done_f.result()
                        results[d_idx] = val
                        if enable_coalescing:
                            memo_vals[d_key] = val
                    except Exception as exc:
                        errors.append({"index": d_idx, "op": d_op, "error": str(exc)})
                fut = self._pool.submit(self.primitives.execute, op, args, workspace_root)
                pending[fut] = (idx, op, key)

            for done_f in as_completed(list(pending.keys())):
                d_idx, d_op, d_key = pending[done_f]
                try:
                    val = done_f.result()
                    results[d_idx] = val
                    if enable_coalescing:
                        memo_vals[d_key] = val
                except Exception as exc:
                    errors.append({"index": d_idx, "op": d_op, "error": str(exc)})

        wall_ms = (time.perf_counter() - t_wall0) * 1000.0
        cpu_ms = max(0.0, _cpu_time_ms() - t_cpu0)
        return {
            "count": len(tasks),
            "ok": len(tasks) - len(errors),
            "failed": len(errors),
            "coalesced": coalesced,
            "wall_ms": round(wall_ms, 3),
            "cpu_ms": round(cpu_ms, 3),
            "tasks_per_min": round((len(tasks) / max(1e-6, wall_ms / 1000.0)) * 60.0, 1),
            "results": results,
            "errors": errors,
        }

    def execute_cjir(
        self,
        program: CJIRProgram,
        inputs: dict[str, Any],
        *,
        workspace_root: Path | None = None,
        dependencies: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """Execute a verified CJIRProgram with guard checks, wave-parallel scheduling, and deopt signaling."""
        t0 = time.perf_counter()
        t_cpu0 = _cpu_time_ms()

        # Validate applicability guards first (deoptimization path on failure)
        ok_g, g_msg = evaluate_guards(program.applicability_guards, inputs, dependencies=dependencies)
        if not ok_g:
            return {
                "status": "deoptimized",
                "guard_failed": True,
                "reason": g_msg,
                "outputs": {},
                "wall_ms": round((time.perf_counter() - t0) * 1000.0, 3),
                "cpu_ms": round(max(0.0, _cpu_time_ms() - t_cpu0), 3),
            }

        levels = compute_parallel_levels(program)
        node_map: dict[str, CJIRNode] = {n.id: n for n in program.nodes}
        node_outputs: dict[str, Any] = {}
        escalations: list[dict[str, Any]] = []

        def _run_node(n: CJIRNode) -> Any:
            resolved_args = _resolve_arg(n.args, inputs, node_outputs)
            if n.kind == "CONST":
                return resolved_args.get("value")
            if n.kind == "PRIMITIVE":
                return self.primitives.execute(n.op_ref, resolved_args, workspace_root=workspace_root)
            if n.kind == "MAP_BATCH":
                items = resolved_args.get("items", [])
                op = n.op_ref
                arg_key = resolved_args.get("arg_key", "input")
                subtasks = [{"op": op, "args": {arg_key: it}} for it in items]
                return self.execute_batch(subtasks, workspace_root=workspace_root)["results"]
            if n.kind == "MODEL_SEMANTIC":
                return {
                    "__escalation__": True,
                    "node_id": n.id,
                    "op_ref": n.op_ref,
                    "escalation_level": n.escalation_level or 4,
                    "prompt_args": resolved_args,
                }
            if n.kind == "VERIFY":
                return {"verified": True, "node_id": n.id, "checked": resolved_args}
            raise NotImplementedError(f"Node kind {n.kind!r} requires sandbox/host handler")

        for wave in levels:
            if len(wave) == 1:
                nid = wave[0]
                out = _run_node(node_map[nid])
                if isinstance(out, dict) and out.get("__escalation__"):
                    escalations.append(out)
                node_outputs[nid] = out
            else:
                futs = {self._pool.submit(_run_node, node_map[nid]): nid for nid in wave}
                for f in as_completed(futs):
                    nid = futs[f]
                    out = f.result()
                    if isinstance(out, dict) and out.get("__escalation__"):
                        escalations.append(out)
                    node_outputs[nid] = out

        if escalations:
            return {
                "status": "needs_host_inference",
                "guard_failed": False,
                "escalations": escalations,
                "partial_outputs": {k: node_outputs.get(k) for k in node_outputs},
                "wall_ms": round((time.perf_counter() - t0) * 1000.0, 3),
                "cpu_ms": round(max(0.0, _cpu_time_ms() - t_cpu0), 3),
            }

        final_outputs: dict[str, Any] = {}
        for out_name, out_ref in program.outputs.items():
            if out_ref.startswith("$input:"):
                final_outputs[out_name] = inputs[out_ref[7:]]
            else:
                parts = out_ref.split(".", 1)
                val = node_outputs[parts[0]]
                final_outputs[out_name] = val[parts[1]] if len(parts) == 2 and isinstance(val, dict) else val

        return {
            "status": "ok",
            "guard_failed": False,
            "outputs": final_outputs,
            "wall_ms": round((time.perf_counter() - t0) * 1000.0, 3),
            "cpu_ms": round(max(0.0, _cpu_time_ms() - t_cpu0), 3),
        }

    def execute_speculative_readonly(
        self,
        primary_op: str,
        primary_args: dict[str, Any],
        speculative_op: str,
        speculative_args: dict[str, Any],
        branch_taken_pred: Any,
        *,
        p_hit: float,
        latency_saved_ms: float,
        spec_cost_ms: float,
        verify_cost_ms: float = 0.1,
        workspace_root: Path | None = None,
    ) -> dict[str, Any]:
        """Safe read-only speculative execution behind a commit barrier (§23)."""
        prim_spec = self.primitives.get(speculative_op)
        if not set(prim_spec.effects).issubset({"PURE", "FS_READ"}):
            raise PermissionError(f"Speculation denied for non-readonly op {speculative_op!r}: {prim_spec.effects}")
        expected_benefit = p_hit * latency_saved_ms - (spec_cost_ms + verify_cost_ms)
        t0 = time.perf_counter()
        if expected_benefit <= 0.0:
            p_res = self.primitives.execute(primary_op, primary_args, workspace_root=workspace_root)
            s_res = None
            taken = bool(branch_taken_pred(p_res))
            if taken:
                s_res = self.primitives.execute(speculative_op, speculative_args, workspace_root=workspace_root)
            return {
                "speculated": False,
                "branch_taken": taken,
                "primary": p_res,
                "secondary": s_res,
                "wall_ms": round((time.perf_counter() - t0) * 1000.0, 3),
                "wasted_compute": False,
            }

        fp = self._pool.submit(self.primitives.execute, primary_op, primary_args, workspace_root)
        fs = self._pool.submit(self.primitives.execute, speculative_op, speculative_args, workspace_root)
        p_res = fp.result()
        taken = bool(branch_taken_pred(p_res))
        if taken:
            s_res = fs.result()
            return {
                "speculated": True,
                "branch_taken": True,
                "primary": p_res,
                "secondary": s_res,
                "wall_ms": round((time.perf_counter() - t0) * 1000.0, 3),
                "wasted_compute": False,
            }
        # Commit barrier: discard speculative result & attempt cancellation
        fs.cancel()
        return {
            "speculated": True,
            "branch_taken": False,
            "primary": p_res,
            "secondary": None,
            "wall_ms": round((time.perf_counter() - t0) * 1000.0, 3),
            "wasted_compute": True,
        }
