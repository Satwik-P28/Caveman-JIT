"""High-throughput bounded execution engine: persistent pool, wave-parallel DAG, coalescing, safe speculation."""

from __future__ import annotations

import asyncio
import copy
import hashlib
import os
import resource
import sys
import threading
import time
from collections import OrderedDict
from concurrent.futures import Future, ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

from ..ir.nodes import CJIRNode, CJIRProgram
from ..ir.serializer import canonical_json, compute_value_hash
from ..optimization.graph_opt import compute_parallel_levels
from ..primitives.base import PrimitiveLibrary
from ..primitives.scientific import safe_eval_expr
from ..sandbox.isolation import IsolationProbe, SandboxedExecutor
from ..tracing.specializer import evaluate_guards

MAX_SCHEDULER_WORKERS = 32
_LIVE_REPO_KEYS = frozenset({"repo", "workspace", "repo_fingerprint", "workspace_fingerprint"})
_SINGLE_FILE_ARG_KEYS = ("file_path", "file", "target_file", "path", "target")
_STAT_IGNORE_DIRS = frozenset(
    {".git", ".cjit", "__pycache__", ".pytest_cache", ".mypy_cache", "node_modules", ".venv", "venv", "dist", "build"}
)


class ContentAddressedNodeCache:
    """Thread-safe bounded LRU cache keyed on (op_ref, canonical_args, live_fs_fp)."""

    def __init__(self, max_entries: int = 2048) -> None:
        self.max_entries = max(16, int(max_entries))
        self._data: OrderedDict[str, Any] = OrderedDict()
        self._lock = threading.Lock()
        self.hits = 0
        self.misses = 0

    def get(self, key: str) -> tuple[bool, Any]:
        with self._lock:
            if key in self._data:
                self._data.move_to_end(key)
                self.hits += 1
                return True, copy.deepcopy(self._data[key])
            self.misses += 1
            return False, None

    def put(self, key: str, value: Any) -> None:
        with self._lock:
            if key in self._data:
                self._data.move_to_end(key)
            self._data[key] = copy.deepcopy(value)
            while len(self._data) > self.max_entries:
                self._data.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._data.clear()

    def stats(self) -> dict[str, int]:
        with self._lock:
            return {"entries": len(self._data), "hits": self.hits, "misses": self.misses}


def _stat_rel_file(root: Path, rel: str) -> str:
    p = (root / rel).resolve()
    if p.is_relative_to(root):
        try:
            st = p.stat(follow_symlinks=True)
            return f"{rel}:{st.st_mtime_ns}:{st.st_size}:{st.st_ino}"
        except OSError:
            return f"{rel}:missing"
    return f"{rel}:outside"


def _fast_workspace_stat_fp(workspace_root: Path | None, resolved_args: dict[str, Any]) -> str:
    """Compute a fast live filesystem stat fingerprint so FS_READ node cache never serves stale reads."""
    if workspace_root is None:
        return "no_ws"
    root = workspace_root.resolve()
    # If node explicitly targets explicit file path(s) (not '.'), stat only those files
    paths_arg = resolved_args.get("paths")
    if isinstance(paths_arg, list) and paths_arg and all(
        isinstance(v, str) and v and not Path(v).is_absolute() for v in paths_arg
    ):
        parts = [_stat_rel_file(root, v) for v in sorted(paths_arg)]
        return "fs:" + hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:16]

    for arg_k in _SINGLE_FILE_ARG_KEYS:
        v = resolved_args.get(arg_k)
        if isinstance(v, str) and v and v != "." and not Path(v).is_absolute():
            p = (root / v).resolve()
            if p.is_relative_to(root) and p.is_file():
                return f"f:{_stat_rel_file(root, v)}"
            if p.is_relative_to(root) and not p.exists():
                return f"f:{v}:missing"

    h = hashlib.sha256()
    stack = [root]
    seen = 0
    while stack and seen < 50_000:
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                entries = sorted(it, key=lambda e: e.name)
        except OSError:
            continue
        for entry in entries:
            if entry.is_dir(follow_symlinks=False):
                if entry.name not in _STAT_IGNORE_DIRS:
                    stack.append(Path(entry.path))
            elif entry.is_file(follow_symlinks=False):
                try:
                    st = entry.stat(follow_symlinks=False)
                    rel = os.path.relpath(entry.path, root)
                    h.update(f"{rel}:{st.st_mtime_ns}:{st.st_size}\n".encode("utf-8", errors="replace"))
                    seen += 1
                except OSError:
                    pass
    return f"ws:{seen}:{h.hexdigest()[:16]}"


class VerificationNodeError(RuntimeError):
    """Raised when an inline VERIFY CJIR node assertion fails."""


def _resolve_arg(val: Any, inputs: dict[str, Any], node_outputs: dict[str, Any]) -> Any:
    if isinstance(val, str):
        if val.startswith("$input:"):
            parts = val[7:].split(".", 1)
            base = inputs[parts[0]]
            if len(parts) == 2:
                if not isinstance(base, dict):
                    raise TypeError(f"Dotted input reference {val!r} requires dict, got {type(base).__name__}")
                return base[parts[1]]
            return base
        if val.startswith("$node:"):
            parts = val[6:].split(".", 1)
            base = node_outputs[parts[0]]
            if len(parts) == 2:
                if not isinstance(base, dict):
                    raise TypeError(f"Dotted node reference {val!r} requires dict, got {type(base).__name__}")
                return base[parts[1]]
            return base
        return val
    if isinstance(val, list):
        return [_resolve_arg(v, inputs, node_outputs) for v in val]
    if isinstance(val, dict):
        return {k: _resolve_arg(v, inputs, node_outputs) for k, v in val.items()}
    return val


def _cpu_time_ms() -> float:
    ru = resource.getrusage(resource.RUSAGE_SELF)
    return (ru.ru_utime + ru.ru_stime) * 1000.0


def _resolve_git_head(ws: Path) -> str:
    git_dir = ws / ".git"
    if not git_dir.exists():
        return "no_git"
    head_file = git_dir / "HEAD"
    if not head_file.exists():
        return "no_git_head"
    try:
        head_txt = head_file.read_text(encoding="utf-8", errors="replace").strip()
        if head_txt.startswith("ref: "):
            ref_path = (git_dir / head_txt[5:].strip()).resolve()
            if ref_path.is_relative_to(git_dir.resolve()) and ref_path.exists():
                return f"git:{ref_path.read_text(encoding='utf-8', errors='replace').strip()[:16]}"
        return f"git:{head_txt[:16]}"
    except OSError:
        return "git_error"


def collect_live_dependencies(
    primitives: PrimitiveLibrary,
    workspace_root: Path | None,
    guard_dep_targets: set[str],
    declared_deps: dict[str, str] | None = None,
) -> dict[str, str]:
    """Combine declared dependencies with live runtime measurements for guarded live keys."""
    import hashlib
    import importlib.metadata
    from ..sandbox.capabilities import PathSecurityError, SafePathResolver

    deps = dict(declared_deps or {})
    if "python" in guard_dep_targets:
        deps["python"] = sys.version.split()[0]
    if "bwrap" in guard_dep_targets:
        deps["bwrap"] = "available" if IsolationProbe.detect().available else "unavailable"
    repo_keys = guard_dep_targets & _LIVE_REPO_KEYS
    if repo_keys and workspace_root is not None:
        inv = primitives.execute("swe.repo_inventory", {"max_files": 50000}, workspace_root=workspace_root)
        fp = str(inv.get("fingerprint", ""))
        for k in repo_keys:
            deps[k] = fp
    if "git_head" in guard_dep_targets and workspace_root is not None:
        deps["git_head"] = _resolve_git_head(workspace_root)
    resolver = SafePathResolver(workspace_root) if workspace_root is not None else None
    for target in guard_dep_targets:
        if target.startswith("file:") and resolver is not None:
            rel = target[5:]
            try:
                p = resolver.resolve(rel, must_exist=True)
                deps[target] = f"sha256:{hashlib.sha256(p.read_bytes()).hexdigest()[:16]}"
            except (PathSecurityError, FileNotFoundError, OSError):
                deps[target] = "missing_or_unreadable"
        elif target.startswith("pkg:"):
            pkg_name = target[4:]
            try:
                deps[target] = importlib.metadata.version(pkg_name)
            except importlib.metadata.PackageNotFoundError:
                deps[target] = "missing"
    return deps


class BoundedExecutionEngine:
    """Reusable persistent worker pool with task coalescing, backpressure, and cancellation."""

    def __init__(
        self,
        primitives: PrimitiveLibrary,
        *,
        max_workers: int = 4,
        max_queue: int = 1024,
        node_cache_entries: int = 2048,
    ) -> None:
        self.primitives = primitives
        self.max_workers = max(1, min(MAX_SCHEDULER_WORKERS, int(max_workers)))
        self.max_queue = max(1, min(16384, int(max_queue)))
        self._pool = ThreadPoolExecutor(max_workers=self.max_workers, thread_name_prefix="cjit_w")
        self._lock = threading.Lock()
        self._inflight_coalesce: dict[str, Future[Any]] = {}
        self._coalesced_hits = 0
        self._node_cache = ContentAddressedNodeCache(max_entries=node_cache_entries)

    def node_cache_stats(self) -> dict[str, int]:
        return self._node_cache.stats()

    def clear_node_cache(self) -> None:
        self._node_cache.clear()

    def close(self) -> None:
        self._pool.shutdown(wait=True)

    def __enter__(self) -> "BoundedExecutionEngine":
        return self

    def __exit__(self, *_: Any) -> None:
        self.close()

    async def execute_batch_async(
        self,
        tasks: list[dict[str, Any]],
        *,
        workspace_root: Path | None = None,
        enable_coalescing: bool = True,
        concurrency: int = 8,
    ) -> dict[str, Any]:
        """Bounded asyncio batch execution using non-blocking semaphore and coalescing."""
        t_wall0 = time.perf_counter()
        t_cpu0 = _cpu_time_ms()
        if not tasks:
            return {"count": 0, "ok": 0, "failed": 0, "coalesced": 0, "wall_ms": 0.0, "cpu_ms": 0.0, "results": []}

        sem = asyncio.Semaphore(max(1, min(MAX_SCHEDULER_WORKERS, int(concurrency))))
        results: list[Any] = [None] * len(tasks)
        errors: list[dict[str, Any]] = []
        memo_futs: dict[str, asyncio.Future[Any]] = {}
        coalesced = 0
        loop = asyncio.get_running_loop()

        async def _run_one(idx: int, task: dict[str, Any]) -> None:
            nonlocal coalesced
            op = task["op"]
            args = task.get("args", {})
            key = f"{op}:{compute_value_hash(args)}" if enable_coalescing else ""
            if enable_coalescing and key in memo_futs:
                coalesced += 1
                try:
                    results[idx] = await memo_futs[key]
                except Exception as exc:
                    errors.append({"index": idx, "op": op, "error": str(exc)})
                return

            fut = loop.create_future() if enable_coalescing else None
            if enable_coalescing and fut is not None:
                memo_futs[key] = fut
            try:
                async with sem:
                    val = await asyncio.to_thread(self.primitives.execute, op, args, workspace_root)
                results[idx] = val
                if fut is not None and not fut.done():
                    fut.set_result(val)
            except Exception as exc:
                if fut is not None and not fut.done():
                    fut.set_exception(exc)
                errors.append({"index": idx, "op": op, "error": str(exc)})

        await asyncio.gather(*(_run_one(i, t) for i, t in enumerate(tasks)))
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
        use_node_cache: bool = True,
    ) -> dict[str, Any]:
        """Execute a verified CJIRProgram with guard checks, wave-parallel scheduling, and deopt signaling."""
        t0 = time.perf_counter()
        t_cpu0 = _cpu_time_ms()

        # Validate applicability guards against LIVE dependency fingerprints (detect drift!)
        dep_guard_targets = {
            g.target for g in program.applicability_guards if g.kind == "dep_fingerprint"
        }
        live_deps = collect_live_dependencies(
            self.primitives, workspace_root, dep_guard_targets, declared_deps=dependencies
        )
        ok_g, g_msg = evaluate_guards(program.applicability_guards, inputs, dependencies=live_deps)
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
        sbx = SandboxedExecutor()
        cache_hits = 0
        recomputed_nodes = 0
        program_has_mutator = any(
            not set(node.effects).issubset({"PURE", "FS_READ"}) or node.kind == "SANDBOX_EXEC"
            for node in program.nodes
        )
        readonly_ws_fp_lock = threading.Lock()
        readonly_ws_fp_cache: dict[str, str] = {}

        def _get_fs_fp(resolved_args: dict[str, Any]) -> str:
            ws_key = str(workspace_root.resolve()) if workspace_root is not None else "no_ws"
            has_explicit_target = (
                isinstance(resolved_args.get("paths"), list) and bool(resolved_args.get("paths"))
            ) or any(
                isinstance(resolved_args.get(k), str) and resolved_args.get(k) and resolved_args.get(k) != "."
                for k in _SINGLE_FILE_ARG_KEYS
            )
            if not program_has_mutator and not has_explicit_target:
                with readonly_ws_fp_lock:
                    if ws_key not in readonly_ws_fp_cache:
                        readonly_ws_fp_cache[ws_key] = _fast_workspace_stat_fp(workspace_root, resolved_args)
                    return readonly_ws_fp_cache[ws_key]
            return _fast_workspace_stat_fp(workspace_root, resolved_args)

        def _run_node(n: CJIRNode) -> Any:
            nonlocal cache_hits, recomputed_nodes
            resolved_args = _resolve_arg(n.args, inputs, node_outputs)
            if n.kind == "CONST":
                return resolved_args.get("value")
            if n.kind == "PRIMITIVE":
                effects_set = set(n.effects)
                cacheable = use_node_cache and effects_set.issubset({"PURE", "FS_READ"})
                cache_key = ""
                if cacheable:
                    if "FS_READ" in effects_set:
                        ws_tag = str(workspace_root.resolve()) if workspace_root is not None else "no_ws"
                        fp = _get_fs_fp(resolved_args)
                        dep_part = f"{ws_tag}:{fp}"
                    else:
                        dep_part = "pure"
                    py_ver = sys.version.split()[0]
                    cache_key = hashlib.sha256(
                        f"{py_ver}|{n.kind}|{n.op_ref}|{canonical_json(resolved_args)}|{dep_part}".encode("utf-8")
                    ).hexdigest()
                    hit, cached_val = self._node_cache.get(cache_key)
                    if hit:
                        with self._lock:
                            cache_hits += 1
                        return cached_val
                out_val = self.primitives.execute(n.op_ref, resolved_args, workspace_root=workspace_root)
                with self._lock:
                    recomputed_nodes += 1
                if cacheable and cache_key:
                    self._node_cache.put(cache_key, out_val)
                return out_val
            if n.kind == "MAP_BATCH":
                items = resolved_args.get("items", [])
                op = n.op_ref
                arg_key = resolved_args.get("arg_key", "input")
                subtasks = [{"op": op, "args": {arg_key: it}} for it in items]
                with self._lock:
                    recomputed_nodes += 1
                return self.execute_batch(subtasks, workspace_root=workspace_root)["results"]
            if n.kind == "SANDBOX_EXEC":
                with self._lock:
                    recomputed_nodes += 1
                code_str = str(resolved_args.get("code", ""))
                entry = str(resolved_args.get("entrypoint", "run"))
                sb_in = resolved_args.get("inputs", {})
                sres = sbx.run_untrusted_python(
                    code_str,
                    sb_in if isinstance(sb_in, dict) else {"value": sb_in},
                    entrypoint=entry,
                    capabilities=n.capabilities_required,
                    cpu_limit_s=n.budget.cpu_s,
                    mem_limit_mb=n.budget.mem_mb,
                    timeout_s=n.budget.wall_s,
                    max_output_bytes=n.budget.output_bytes,
                    workspace_root=workspace_root,
                )
                if not sres.ok:
                    raise RuntimeError(f"sandbox_exec_failed:{sres.error}")
                return sres.result
            if n.kind == "MODEL_SEMANTIC":
                with self._lock:
                    recomputed_nodes += 1
                return {
                    "__escalation__": True,
                    "node_id": n.id,
                    "op_ref": n.op_ref,
                    "escalation_level": n.escalation_level or 4,
                    "prompt_args": resolved_args,
                }
            if n.kind == "VERIFY":
                with self._lock:
                    recomputed_nodes += 1
                if "passed" in resolved_args and not bool(resolved_args["passed"]):
                    raise VerificationNodeError(f"VERIFY node {n.id} failed: passed=False")
                if "expected" in resolved_args and resolved_args.get("actual") != resolved_args["expected"]:
                    raise VerificationNodeError(
                        f"VERIFY node {n.id} failed: actual={resolved_args.get('actual')!r} != expected={resolved_args['expected']!r}"
                    )
                if "predicate" in resolved_args:
                    pred_env = {
                        k: v for k, v in resolved_args.items() if k not in {"predicate", "passed", "expected", "actual"}
                    }
                    if not bool(safe_eval_expr(str(resolved_args["predicate"]), pred_env)):
                        raise VerificationNodeError(f"VERIFY node {n.id} predicate falsified: {resolved_args['predicate']!r}")
                return {"verified": True, "node_id": n.id, "checked": resolved_args}
            raise NotImplementedError(f"Node kind {n.kind!r} requires sandbox/host handler")

        try:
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
        except VerificationNodeError as exc:
            return {
                "status": "verification_failed",
                "guard_failed": False,
                "reason": str(exc),
                "outputs": {},
                "cache_hits": cache_hits,
                "recomputed_nodes": recomputed_nodes,
                "wall_ms": round((time.perf_counter() - t0) * 1000.0, 3),
                "cpu_ms": round(max(0.0, _cpu_time_ms() - t_cpu0), 3),
            }

        if escalations:
            return {
                "status": "needs_host_inference",
                "guard_failed": False,
                "escalations": escalations,
                "partial_outputs": {k: node_outputs.get(k) for k in node_outputs},
                "cache_hits": cache_hits,
                "recomputed_nodes": recomputed_nodes,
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
            "cache_hits": cache_hits,
            "recomputed_nodes": recomputed_nodes,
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
