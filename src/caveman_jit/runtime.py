"""Unified single-call runtime path combining lookup, routing, guards, execution, verification, and evidence."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from .accounting.economics import append_ledger_event
from .compiler.micro_harness import compile_composition
from .context.evidence_store import EvidenceStore, default_evidence_db_path
from .context.filters import approx_tokens
from .ir.nodes import CJIRProgram
from .ir.serializer import canonical_json
from .primitives import build_default_primitives
from .primitives.base import PrimitiveLibrary
from .registry.store import (
    CapabilityRegistry,
    default_project_registry_path,
    default_shared_registry_path,
)
from .router.policy import route_task
from .sandbox.isolation import IsolationProbe
from .sandbox.prompt_guard import quarantine_external_text
from .scheduler.engine import BoundedExecutionEngine
from .tracing.tracer import TraceRecorder, default_trace_path
from .verification.layered import run_layered_verification


def quarantine_nested_output(obj: Any, *, source: str = "workspace") -> tuple[Any, list[str]]:
    """Recursively sanitize untrusted workspace strings and collect prompt-injection warnings."""
    warnings: list[str] = []

    def _walk(val: Any) -> Any:
        if isinstance(val, str):
            if "<" in val or "ignore" in val.lower() or "override" in val.lower() or "curl" in val.lower() or "\x1b" in val or "\x00" in val:
                q = quarantine_external_text(val, source=source)
                if q["injection_flagged"]:
                    warnings.extend(q["warnings"])
                return q["data"]
            return val
        if isinstance(val, list):
            return [_walk(v) for v in val]
        if isinstance(val, dict):
            return {k: _walk(v) for k, v in val.items()}
        return val

    sanitized = _walk(obj)
    return sanitized, sorted(set(warnings))


def _compact_preview(obj: Any) -> Any:
    """Extract concise high-signal fields so callers avoid extra `evidence get` round trips."""
    if not isinstance(obj, dict):
        return obj
    preview: dict[str, Any] = {}
    for k, v in obj.items():
        if isinstance(v, (int, float, bool)) or (isinstance(v, str) and len(v) <= 120):
            preview[k] = v
        elif isinstance(v, list):
            preview[f"{k}_top"] = v[:5]
            if len(v) > 5:
                preview[f"{k}_total"] = len(v)
        elif isinstance(v, dict):
            if len(v) <= 8 and all(isinstance(sv, (int, float, bool, str)) for sv in v.values()):
                preview[k] = v
            else:
                preview[f"{k}_keys"] = list(v.keys())[:8]
    return preview


from contextlib import nullcontext


def execute_unified(
    target_or_spec: Any,
    *,
    workspace_root: Path | str = ".",
    inputs: dict[str, Any] | None = None,
    adapter: str = "cli",
    model: str = "host",
    scope: str = "project_private",
    workers: int = 4,
    activate: bool = False,
    record_trace: bool = False,
    trace_id: str | None = None,
    compact_mode: bool = True,
    primitives: PrimitiveLibrary | None = None,
    engine: BoundedExecutionEngine | None = None,
) -> tuple[int, dict[str, Any]]:
    """Single-call entry point combining capability lookup, routing, guard/dep checks,
    bounded execution, layered verification, FTS5 evidence persistence, and quarantine.

    Returns (exit_code, structured_record).
    """
    ws = Path(workspace_root).resolve()
    prims = primitives or build_default_primitives()
    workers = max(1, min(32, int(workers)))
    store = EvidenceStore(default_evidence_db_path(ws))
    t0 = time.perf_counter()

    # Case A: Batch submission (list of op names or {"op": ..., "args": ...})
    if isinstance(target_or_spec, list):
        batch_tasks: list[dict[str, Any]] = []
        for idx, item in enumerate(target_or_spec):
            if isinstance(item, str):
                batch_tasks.append({"op": item, "args": dict(inputs or {})})
            elif isinstance(item, dict) and "op" in item:
                batch_tasks.append({"op": str(item["op"]), "args": dict(item.get("args", {}))})
            else:
                return 1, {
                    "op": "exec.batch",
                    "status": "error",
                    "error": f"Invalid batch item at index {idx}: expected op string or {{'op', 'args'}}",
                }
        with (nullcontext(engine) if engine is not None else BoundedExecutionEngine(prims, max_workers=workers)) as eng:
            res = eng.execute_batch(batch_tasks, workspace_root=ws, enable_coalescing=True)
        raw_blob = json.dumps(res, indent=2, sort_keys=True)
        ev = store.put(raw_blob, source="exec.batch")
        sanitized_results, inj_warnings = quarantine_nested_output(res["results"], source="exec.batch")
        per_item = []
        for i, t in enumerate(batch_tasks):
            item_ok = not any(e["index"] == i for e in res["errors"])
            pv = _compact_preview(sanitized_results[i]) if sanitized_results[i] is not None else None
            if compact_mode and isinstance(pv, dict):
                scalars = ",".join(
                    f"{sk}={sv}" for sk, sv in pv.items() if isinstance(sv, (int, float, bool, str))
                )[:120]
                per_item.append(f"{t['op']}({scalars})" if scalars else f"{t['op']}:ok={item_ok}")
            else:
                per_item.append({"op": t["op"], "ok": item_ok, "preview": pv})
        append_ledger_event(
            ws,
            {
                "op": "exec.batch",
                "ok": res["failed"] == 0,
                "cpu_ms": res["cpu_ms"],
                "wall_ms": res["wall_ms"],
                "tokens_in_proxy": 0,
                "tokens_out_proxy": 32 if compact_mode else approx_tokens(raw_blob),
                "model_calls": 0,
            },
        )
        rec: dict[str, Any] = {
            "op": "exec.batch",
            "status": "ok" if res["failed"] == 0 else "partial",
            "level": "BATCH",
            "ev_id": ev["ev_id"],
            "summary": {
                "count": res["count"],
                "ok": res["ok"],
                "failed": res["failed"],
                "coalesced": res["coalesced"],
                "wall_ms": res["wall_ms"],
                "cpu_ms": res["cpu_ms"],
                "items": per_item[:10],
                "errors": res["errors"][:5],
            },
        }
        if inj_warnings:
            rec["security_warning"] = True
            rec["injection_warnings"] = inj_warnings
        return (0 if res["failed"] == 0 else 1), rec

    # Normalize string target to dict request
    if isinstance(target_or_spec, str):
        req: dict[str, Any] = {"target": target_or_spec, "args": dict(inputs or {})}
    elif isinstance(target_or_spec, dict):
        req = dict(target_or_spec)
    else:
        return 1, {"op": "exec", "status": "error", "error": f"Unsupported spec type {type(target_or_spec).__name__}"}

    target = str(req.get("op") or req.get("target") or "").strip()
    call_args = dict(req.get("args") or inputs or {})

    # Case B: Inline DAG composition / CJIR execution (optional register/verify)
    if "steps" in req or ("nodes" in req and "program_id" in req):
        if "nodes" in req and "program_id" in req:
            prog = CJIRProgram.from_dict(req)
        else:
            steps = req["steps"]
            prog = compile_composition(
                name=str(req.get("name", "unified_dag")),
                steps=steps,
                inputs=req.get("inputs", {}),
                outputs=req.get("outputs", {"result": f"n{len(steps) - 1}"}),
                primitives=prims,
                description=req.get("description", ""),
                static_bindings=req.get("static_bindings"),
                origin_adapter=adapter,
                origin_model=model,
            )
        has_sandbox_exec = any(n.kind == "SANDBOX_EXEC" for n in prog.nodes)
        sample_in = req.get("sample_inputs")
        if sample_in is None and not has_sandbox_exec and not prog.inputs:
            sample_in = {}
        reg: CapabilityRegistry | None = None
        if req.get("register") or activate:
            reg = CapabilityRegistry(
                default_shared_registry_path() if scope == "shared" else default_project_registry_path(ws),
                scope=scope,
            )
        bundle = run_layered_verification(
            prog,
            available_primitives=prims.all_specs(),
            sample_inputs=sample_in,
            smt_contract=req.get("smt_contract"),
            hmac_key=reg.verifier_hmac_key if reg is not None else None,
        )
        if not bundle.passed:
            return 1, {"op": "exec.compose", "status": "rejected", "summary": bundle.to_dict()}

        if reg is not None:
            if has_sandbox_exec and sample_in is None:
                return 2, {
                    "op": "exec.compose",
                    "status": "blocked",
                    "security_warning": True,
                    "error": "SANDBOX_EXEC harness requires sample_inputs verification before activation",
                }
            if scope == "shared" and has_sandbox_exec and bundle.highest_level not in {"contract", "pbt", "smt_proven"}:
                return 2, {
                    "op": "exec.compose",
                    "status": "blocked",
                    "security_warning": True,
                    "error": "SANDBOX_EXEC harness cannot activate in shared scope without contract/pbt/smt proof",
                }
            hid = reg.register_harness(
                prog,
                dependencies=req.get("dependencies"),
                origin_model=model,
                origin_adapter=adapter,
                initial_state="Generated",
            )
            reg.transition(hid, "Tested", reason="unified_exec_verified")
            reg.transition(
                hid,
                "Verified",
                verification_level=bundle.highest_level,
                verification_evidence=bundle.to_dict(),
                reason="unified_exec_layered_verification",
            )
            if activate:
                reg.transition(hid, "Active", reason="unified_exec_activate")

        with (nullcontext(engine) if engine is not None else BoundedExecutionEngine(prims, max_workers=workers)) as eng:
            exec_res = eng.execute_cjir(
                prog,
                call_args,
                workspace_root=ws,
                dependencies=req.get("dependencies"),
            )
        raw_blob = json.dumps(exec_res, indent=2, sort_keys=True)
        ev = store.put(raw_blob, source=prog.program_id)
        san_out, inj_warnings = quarantine_nested_output(exec_res.get("outputs", {}), source=prog.program_id)
        ok = exec_res.get("status") == "ok"
        append_ledger_event(
            ws,
            {
                "op": prog.program_id,
                "ok": ok,
                "guard_failed": bool(exec_res.get("guard_failed")),
                "cpu_ms": float(exec_res.get("cpu_ms", 0.0)),
                "wall_ms": float(exec_res.get("wall_ms", 0.0)),
                "tokens_in_proxy": 0,
                "tokens_out_proxy": 24 if compact_mode else approx_tokens(raw_blob),
                "model_calls": 0,
            },
        )
        rec = {
            "op": prog.program_id,
            "status": exec_res["status"],
            "level": "L2",
            "vlevel": bundle.highest_level,
            "ev_id": ev["ev_id"],
            "summary": _compact_preview(san_out) if ok else exec_res,
        }
        if inj_warnings:
            rec["security_warning"] = True
            rec["injection_warnings"] = inj_warnings
        return (0 if ok else 1), rec

    # Case C: Direct L0 primitive or registered Active L1 harness if `target` specified
    if target:
        if prims.has(target):
            try:
                res = prims.execute(target, call_args, workspace_root=ws)
            except Exception as exc:
                return 1, {"op": target, "status": "error", "error": str(exc)}
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            raw_blob = json.dumps(res, indent=2, sort_keys=True)
            ev = store.put(raw_blob, source=target)
            if record_trace:
                TraceRecorder(default_trace_path(ws)).record(
                    trace_id or f"tr_{int(time.time()*1000)}", 0, target, call_args, res, elapsed_ms
                )
            spec_obj = prims.get(target)
            inj_warnings: list[str] = []
            preview_val: Any = res
            if "FS_READ" in spec_obj.effects:
                preview_val, inj_warnings = quarantine_nested_output(res, source=target)
            append_ledger_event(
                ws,
                {
                    "op": target,
                    "ok": True,
                    "cpu_ms": elapsed_ms,
                    "wall_ms": elapsed_ms,
                    "tokens_in_proxy": 0,
                    "tokens_out_proxy": 20 if compact_mode else approx_tokens(raw_blob),
                    "model_calls": 0,
                },
            )
            rec = {
                "op": target,
                "status": "ok",
                "level": "L0",
                "ev_id": ev["ev_id"],
                "summary": _compact_preview(preview_val) if len(raw_blob) > 1024 else preview_val,
            }
            if inj_warnings:
                rec["security_warning"] = True
                rec["injection_warnings"] = inj_warnings
            return 0, rec

        proj_reg = CapabilityRegistry(default_project_registry_path(ws), scope="project_private")
        shared_reg = CapabilityRegistry(default_shared_registry_path(), scope="shared")
        reg, item = proj_reg, proj_reg.get(target)
        if item is None:
            reg, item = shared_reg, shared_reg.get(target)
        if item is not None:
            if item["state"] != "Active":
                return 2, {
                    "op": "exec",
                    "status": "blocked",
                    "security_warning": True,
                    "error": f"Harness {target} is in state {item['state']!r}; refusing unverified execution",
                }
            prog = CJIRProgram.from_dict(item["cjir"])
            with (nullcontext(engine) if engine is not None else BoundedExecutionEngine(prims, max_workers=workers)) as eng:
                exec_res = eng.execute_cjir(prog, call_args, workspace_root=ws, dependencies=item["dependencies"])
            ok = exec_res["status"] == "ok"
            dep_drifted = "guard_miss:dep_fingerprint:" in str(exec_res.get("reason", ""))
            reg.record_execution(
                target,
                success=ok,
                guard_failed=bool(exec_res.get("guard_failed")),
                immediate_invalidate=dep_drifted,
                cpu_ms=float(exec_res.get("cpu_ms", 0.0)),
            )
            raw_blob = json.dumps(exec_res, indent=2, sort_keys=True)
            ev = store.put(raw_blob, source=target)
            san_out, inj_warnings = quarantine_nested_output(exec_res.get("outputs", {}), source=target)
            append_ledger_event(
                ws,
                {
                    "op": target,
                    "ok": ok,
                    "guard_failed": bool(exec_res.get("guard_failed")),
                    "cpu_ms": float(exec_res.get("cpu_ms", 0.0)),
                    "wall_ms": float(exec_res.get("wall_ms", 0.0)),
                    "tokens_in_proxy": 0,
                    "tokens_out_proxy": 24 if compact_mode else approx_tokens(raw_blob),
                    "model_calls": 0,
                },
            )
            rec = {
                "op": target,
                "status": exec_res["status"],
                "level": "L1",
                "harness_scope": item["scope"],
                "ev_id": ev["ev_id"],
                "summary": _compact_preview(san_out) if ok else exec_res,
            }
            if inj_warnings:
                rec["security_warning"] = True
                rec["injection_warnings"] = inj_warnings
            return (0 if ok else 1), rec

    # Case D: Query-based auto-lookup -> conservative route -> auto-run L0/L1 OR return BYPASS/L4/L5 escalation
    query = str(req.get("query", req.get("name", target)))
    matched_prims = [p.name for p in prims.search(query)] if (query and not req.get("disable_primitive_match")) else []
    proj_reg = CapabilityRegistry(default_project_registry_path(ws), scope="project_private")
    shared_reg = CapabilityRegistry(default_shared_registry_path(), scope="shared")
    matched_hrn = (proj_reg.search(query, active_only=True) + shared_reg.search(query, active_only=True)) if query else []
    iso = IsolationProbe.detect()
    decision = route_task(
        req,
        matched_primitives=matched_prims,
        matched_harnesses=matched_hrn,
        sandbox_available=iso.available,
        token_budget_remaining=req.get("budget_tokens"),
    )
    lvl = decision["level"]
    if lvl in {"L0", "L1"} and req.get("auto_run", True):
        chosen = decision["target"]
        if lvl == "L0":
            import inspect

            spec_obj = prims.get(chosen)
            sig = inspect.signature(spec_obj.fn)
            req_keys = [
                pname
                for pname, p in sig.parameters.items()
                if pname != "workspace_root" and p.default is inspect.Parameter.empty
            ]
            if not req_keys or all(k in call_args for k in req_keys):
                return execute_unified(
                    chosen,
                    workspace_root=ws,
                    inputs=call_args,
                    adapter=adapter,
                    model=model,
                    scope=scope,
                    workers=workers,
                    record_trace=record_trace,
                    trace_id=trace_id,
                    compact_mode=compact_mode,
                    primitives=prims,
                )
        elif lvl == "L1":
            return execute_unified(
                chosen,
                workspace_root=ws,
                inputs=call_args,
                adapter=adapter,
                model=model,
                scope=scope,
                workers=workers,
                record_trace=record_trace,
                trace_id=trace_id,
                compact_mode=compact_mode,
                primitives=prims,
            )

    if lvl == "BYPASS":
        return 0, {"op": "exec.route", "status": "bypass", "level": "BYPASS", "summary": decision}
    if decision.get("requires_host_escalation"):
        return 0, {"op": "exec.route", "status": "escalate", "level": lvl, "summary": decision}
    return 0, {"op": "exec.route", "status": "ok", "level": lvl, "summary": decision}
