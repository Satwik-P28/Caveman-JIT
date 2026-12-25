"""Model-agnostic `cjit` CLI exposing all 14 core Caveman JIT operations."""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import time
from pathlib import Path
from typing import Any

from . import __version__
from .accounting.economics import append_ledger_event, load_ledger_summary
from .adapters.hosts import HOST_ADAPTERS
from .compiler.micro_harness import compile_composition
from .context.evidence_store import EvidenceStore, default_evidence_db_path
from .context.filters import approx_tokens
from .context.protocol import format_record
from .primitives import build_default_primitives
from .runtime import execute_unified, quarantine_nested_output


def _emit(record: dict[str, Any], fmt: str, workspace: Path | None = None, offload_if_large: bool = True) -> None:
    """Emit structured JSON or compact Caveman output; offload huge payloads to FTS5 evidence store."""
    rendered_json = json.dumps(record, sort_keys=True)
    if offload_if_large and workspace is not None and len(rendered_json) > 4096 and "ev_id" not in record:
        try:
            from .context.evidence_store import EvidenceStore, default_evidence_db_path

            store = EvidenceStore(default_evidence_db_path(workspace))
            ref = store.put(json.dumps(record, indent=2, sort_keys=True), source=str(record.get("op", "cli")))
            record = dict(record)
            record["ev_id"] = ref["ev_id"]
            if fmt == "compact" and isinstance(record.get("summary"), dict):
                small = {k: v for k, v in record["summary"].items() if isinstance(v, (int, float, bool, str))}
                record["summary"] = small
        except Exception:
            pass
    print(format_record(record, policy=fmt))


def _load_json_arg(raw: str) -> Any:
    if raw == "-":
        return json.loads(sys.stdin.read())
    if raw.startswith("@"):
        return json.loads(Path(raw[1:]).read_text(encoding="utf-8"))
    return json.loads(raw)


def _find_installed_skill(path: Path) -> bool:
    return (path / "SKILL.md").exists()


def _cmd_doctor(args: argparse.Namespace) -> int:
    from .adapters.hosts import HOST_ADAPTERS
    from .sandbox.isolation import IsolationProbe

    ws = Path(args.workspace).resolve()
    iso = IsolationProbe.detect(force_refresh=True)
    opt_mods: dict[str, bool] = {}
    for mod in ("z3", "hypothesis", "sympy", "yaml", "pytest", "numpy"):
        try:
            __import__(mod)
            opt_mods[mod] = True
        except ImportError:
            opt_mods[mod] = False
    import shutil
    from .worker_daemon import worker_status
    fts5_ok = False
    try:
        con = sqlite3.connect(":memory:")
        con.execute("CREATE VIRTUAL TABLE t USING fts5(x)")
        fts5_ok = True
        con.close()
    except Exception:
        pass
    home = Path.home()
    installs = {
        "claude_user": _find_installed_skill(home / ".claude/skills/caveman-jit"),
        "claude_project": _find_installed_skill(ws / ".claude/skills/caveman-jit"),
        "codex_user": _find_installed_skill(home / ".agents/skills/caveman-jit"),
        "codex_project": _find_installed_skill(ws / ".agents/skills/caveman-jit"),
        "gemini_user": _find_installed_skill(home / ".gemini/skills/caveman-jit"),
    }
    prims = build_default_primitives()
    wstat = worker_status(ws)
    rec: dict[str, Any] = {
        "op": "doctor",
        "status": "ok",
        "summary": {
            "version": __version__,
            "python": sys.version.split()[0],
            "executable": sys.executable,
            "sqlite_fts5": fts5_ok,
            "ripgrep_path": shutil.which("rg"),
            "worker_running": bool(wstat.get("running")),
            "primitives": len(prims.all_specs()),
            "bwrap_available": iso.available,
            "bwrap_backend": iso.backend,
            "network_isolated": iso.network_isolated,
            "optional_verify_libs": opt_mods,
            "installs": installs,
        },
        "isolation": iso.to_dict(),
        "adapters": {k: v.to_dict() for k, v in HOST_ADAPTERS.items()},
    }
    if not iso.available:
        rec["security_warning"] = True
        rec["warning_detail"] = "Kernel isolation unavailable; untrusted L3 code fails closed (L0/L1/L2 only)."
    _emit(rec, args.format, ws, offload_if_large=False)
    return 0


def _cmd_exec(args: argparse.Namespace) -> int:
    ws = Path(args.workspace).resolve()
    raw = args.target
    if raw == "-" or raw.startswith("@") or raw.lstrip().startswith(("{", "[")):
        spec = _load_json_arg(raw)
    elif Path(raw).exists() and Path(raw).is_file():
        spec = json.loads(Path(raw).read_text(encoding="utf-8"))
    else:
        spec = raw
    inp = _load_json_arg(args.inputs) if args.inputs else None
    rc, rec = execute_unified(
        spec,
        workspace_root=ws,
        inputs=inp,
        adapter=args.adapter,
        model=args.model,
        scope=args.scope,
        workers=args.workers,
        activate=args.activate,
        record_trace=args.record_trace,
        trace_id=args.trace_id,
        compact_mode=(args.format == "compact"),
    )
    _emit(rec, args.format, ws, offload_if_large=False)
    return rc


def _cmd_inspect(args: argparse.Namespace) -> int:
    from .context.evidence_store import EvidenceStore, default_evidence_db_path
    from .registry.store import (
        CapabilityRegistry,
        default_project_registry_path,
        default_shared_registry_path,
    )

    ws = Path(args.workspace).resolve()
    prims = build_default_primitives()
    inv = prims.execute("swe.repo_inventory", {"max_files": args.max_files}, workspace_root=ws)
    proj_reg = CapabilityRegistry(default_project_registry_path(ws), scope="project_private")
    shared_reg = CapabilityRegistry(default_shared_registry_path(), scope="shared")
    store = EvidenceStore(default_evidence_db_path(ws))
    ev = store.put(json.dumps(inv, indent=2), source="swe.repo_inventory")
    summary = {
        "files": inv["file_count"],
        "loc": inv["total_loc"],
        "fp": inv["fingerprint"],
        "langs": {k: v["files"] for k, v in inv["by_language"].items()},
        "proj_active": proj_reg.stats()["by_state"].get("Active", 0),
        "shared_active": shared_reg.stats()["by_state"].get("Active", 0),
    }
    _emit({"op": "inspect", "status": "ok", "ev_id": ev["ev_id"], "summary": summary}, args.format, ws)
    return 0


def _cmd_route(args: argparse.Namespace) -> int:
    from .registry.store import (
        CapabilityRegistry,
        default_project_registry_path,
        default_shared_registry_path,
    )
    from .router.policy import route_task
    from .sandbox.isolation import IsolationProbe

    ws = Path(args.workspace).resolve()
    task = _load_json_arg(args.spec)
    prims = build_default_primitives()
    query = str(task.get("query", task.get("name", "")))
    matched_prims = [p.name for p in prims.search(query)] if not task.get("disable_primitive_match") else []
    proj_reg = CapabilityRegistry(default_project_registry_path(ws), scope="project_private")
    shared_reg = CapabilityRegistry(default_shared_registry_path(), scope="shared")
    matched_hrn = proj_reg.search(query, active_only=True) + shared_reg.search(query, active_only=True)
    iso = IsolationProbe.detect()
    decision = route_task(
        task,
        matched_primitives=matched_prims,
        matched_harnesses=matched_hrn,
        sandbox_available=iso.available,
        token_budget_remaining=args.budget_tokens,
    )
    _emit({"op": "route", "status": "ok", "summary": decision}, args.format, ws, offload_if_large=False)
    return 0


def _cmd_find(args: argparse.Namespace) -> int:
    from .registry.store import (
        CapabilityRegistry,
        default_project_registry_path,
        default_shared_registry_path,
    )

    ws = Path(args.workspace).resolve()
    prims = build_default_primitives()
    p_hits = [{"kind": "primitive", "name": s.name, "domain": s.domain, "desc": s.description} for s in prims.search(args.query)]
    proj_reg = CapabilityRegistry(default_project_registry_path(ws), scope="project_private")
    shared_reg = CapabilityRegistry(default_shared_registry_path(), scope="shared")
    h_hits = []
    for reg in (proj_reg, shared_reg):
        for h in reg.search(args.query, active_only=args.active_only):
            h_hits.append({
                "kind": "harness",
                "scope": h["scope"],
                "harness_id": h["harness_id"],
                "name": h["name"],
                "state": h["state"],
                "vlevel": h["verification_level"],
                "runs": h["runs"],
            })
    summary = {"primitives": len(p_hits), "harnesses": len(h_hits), "matches": (p_hits + h_hits)[:25]}
    _emit({"op": "find", "status": "ok", "summary": summary}, args.format, ws)
    return 0


def _cmd_compose(args: argparse.Namespace) -> int:
    from .compiler.micro_harness import compile_composition

    ws = Path(args.workspace).resolve()
    spec = _load_json_arg(args.spec)
    prims = build_default_primitives()
    prog = compile_composition(
        name=spec["name"],
        steps=spec["steps"],
        inputs=spec.get("inputs", {}),
        outputs=spec.get("outputs", {"result": f"n{len(spec['steps'])-1}"}),
        primitives=prims,
        description=spec.get("description", ""),
        static_bindings=spec.get("static_bindings"),
        origin_adapter=args.adapter,
        origin_model=args.model,
    )
    if args.out:
        Path(args.out).write_text(json.dumps(prog.to_dict(), indent=2), encoding="utf-8")
    _emit({"op": "compose", "status": "ok", "summary": prog.to_dict() if args.format == "json" else {"program_id": prog.program_id, "nodes": len(prog.nodes), "effects": list(prog.allowed_effects)}}, args.format, ws)
    return 0


def _cmd_compile(args: argparse.Namespace) -> int:
    from .compiler.micro_harness import compile_composition
    from .ir.nodes import CJIRProgram
    from .registry.store import (
        CapabilityRegistry,
        default_project_registry_path,
        default_shared_registry_path,
    )
    from .verification.layered import run_layered_verification

    ws = Path(args.workspace).resolve()
    spec = _load_json_arg(args.spec)
    prims = build_default_primitives()
    if "nodes" in spec and "program_id" in spec:
        prog = CJIRProgram.from_dict(spec)
    else:
        prog = compile_composition(
            name=spec["name"],
            steps=spec["steps"],
            inputs=spec.get("inputs", {}),
            outputs=spec.get("outputs", {"result": f"n{len(spec['steps'])-1}"}),
            primitives=prims,
            description=spec.get("description", ""),
            static_bindings=spec.get("static_bindings"),
            origin_adapter=args.adapter,
            origin_model=args.model,
        )
    has_sandbox_exec = any(n.kind == "SANDBOX_EXEC" for n in prog.nodes)
    sample_in = spec.get("sample_inputs")
    if args.activate and has_sandbox_exec and sample_in is None:
        _emit(
            {
                "op": "compile",
                "status": "blocked",
                "security_warning": True,
                "error": "SANDBOX_EXEC harness requires sample_inputs verification before --activate",
            },
            args.format,
            ws,
            offload_if_large=False,
        )
        return 2
    reg = CapabilityRegistry(
        default_shared_registry_path() if args.scope == "shared" else default_project_registry_path(ws),
        scope=args.scope,
    )
    bundle = run_layered_verification(
        prog,
        available_primitives=prims.all_specs(),
        sample_inputs=sample_in,
        smt_contract=spec.get("smt_contract"),
        hmac_key=reg.verifier_hmac_key,
    )
    if not bundle.passed:
        _emit({"op": "compile", "status": "rejected", "summary": bundle.to_dict()}, args.format, ws)
        return 1
    if args.scope == "shared" and args.activate and has_sandbox_exec and bundle.highest_level not in {"contract", "pbt", "smt_proven"}:
        _emit(
            {
                "op": "compile",
                "status": "blocked",
                "security_warning": True,
                "error": "SANDBOX_EXEC harness cannot activate in shared scope without contract/pbt/smt proof",
            },
            args.format,
            ws,
            offload_if_large=False,
        )
        return 2
    hid = reg.register_harness(
        prog,
        dependencies=spec.get("dependencies"),
        origin_model=args.model,
        origin_adapter=args.adapter,
        initial_state="Generated",
    )
    reg.transition(hid, "Tested", reason="compile_self_check_passed")
    reg.transition(
        hid,
        "Verified",
        verification_level=bundle.highest_level,
        verification_evidence=bundle.to_dict(),
        reason="layered_verification_passed",
    )
    if args.activate:
        reg.transition(hid, "Active", reason="explicit_activate_flag")
    state = "Active" if args.activate else "Verified"
    _emit(
        {
            "op": "compile",
            "status": "ok",
            "summary": {"harness_id": hid, "state": state, "scope": args.scope, "vlevel": bundle.highest_level},
        },
        args.format,
        ws,
        offload_if_large=False,
    )
    return 0


def _cmd_verify(args: argparse.Namespace) -> int:
    from .ir.nodes import CJIRProgram
    from .registry.store import (
        CapabilityRegistry,
        default_project_registry_path,
        default_shared_registry_path,
    )
    from .verification.layered import run_layered_verification

    ws = Path(args.workspace).resolve()
    prims = build_default_primitives()
    target = args.target
    if Path(target).exists() or target.startswith("{") or target.startswith("@"):
        spec = _load_json_arg(target if not Path(target).exists() else f"@{target}")
        prog = CJIRProgram.from_dict(spec)
        smt = spec.get("smt_contract")
    else:
        proj_reg = CapabilityRegistry(default_project_registry_path(ws), scope="project_private")
        shared_reg = CapabilityRegistry(default_shared_registry_path(), scope="shared")
        item = proj_reg.get(target) or shared_reg.get(target)
        if item is None:
            _emit({"op": "verify", "status": "error", "error": f"Unknown target {target!r}"}, args.format, ws, offload_if_large=False)
            return 1
        prog = CJIRProgram.from_dict(item["cjir"])
        smt = None
    bundle = run_layered_verification(prog, available_primitives=prims.all_specs(), smt_contract=smt)
    _emit({"op": "verify", "status": "ok" if bundle.passed else "failed", "summary": bundle.to_dict()}, args.format, ws)
    return 0 if bundle.passed else 1


def _cmd_run(args: argparse.Namespace) -> int:
    from .accounting.economics import append_ledger_event
    from .context.evidence_store import EvidenceStore, default_evidence_db_path
    from .ir.nodes import CJIRProgram
    from .ir.serializer import canonical_json
    from .registry.store import (
        CapabilityRegistry,
        default_project_registry_path,
        default_shared_registry_path,
    )
    from .scheduler.engine import BoundedExecutionEngine
    from .tracing.tracer import TraceRecorder, default_trace_path

    ws = Path(args.workspace).resolve()
    prims = build_default_primitives()
    inp = _load_json_arg(args.inputs) if args.inputs else {}
    target = args.target
    t0 = time.perf_counter()

    # Path 1: L0 trusted primitive
    if prims.has(target):
        res = prims.execute(target, inp, workspace_root=ws)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        raw_out = json.dumps(res, indent=2, sort_keys=True)
        store = EvidenceStore(default_evidence_db_path(ws))
        ev = store.put(raw_out, source=target)
        if args.record_trace:
            TraceRecorder(default_trace_path(ws)).record(
                args.trace_id or f"tr_{int(time.time()*1000)}", 0, target, inp, res, elapsed_ms
            )
        spec_obj = prims.get(target)
        inj_warnings: list[str] = []
        safe_res = res
        if "FS_READ" in spec_obj.effects:
            safe_res, inj_warnings = quarantine_nested_output(res, source=target)
        append_ledger_event(
            ws,
            {
                "op": target,
                "ok": True,
                "cpu_ms": elapsed_ms,
                "wall_ms": elapsed_ms,
                "tokens_in_proxy": 0,
                "tokens_out_proxy": approx_tokens(raw_out) if args.format != "compact" else 20,
                "model_calls": 0,
            },
        )
        out_rec: dict[str, Any] = {"op": target, "status": "ok", "ev_id": ev["ev_id"], "summary": safe_res}
        if inj_warnings:
            out_rec["security_warning"] = True
            out_rec["injection_warnings"] = inj_warnings
        _emit(out_rec, args.format, ws)
        return 0

    # Path 2: Registered harness (MUST be Active unless --allow-verified)
    proj_reg = CapabilityRegistry(default_project_registry_path(ws), scope="project_private")
    shared_reg = CapabilityRegistry(default_shared_registry_path(), scope="shared")
    reg, item = (proj_reg, proj_reg.get(target))
    if item is None:
        reg, item = (shared_reg, shared_reg.get(target))
    if item is None:
        _emit({"op": "run", "status": "error", "error": f"Unknown primitive or harness: {target!r}"}, args.format, ws, offload_if_large=False)
        return 1
    allowed_states = {"Active", "Verified"} if args.allow_verified else {"Active"}
    if item["state"] not in allowed_states:
        _emit(
            {
                "op": "run",
                "status": "blocked",
                "security_warning": True,
                "error": f"Harness {target} is in state {item['state']!r}; refusing unverified execution",
            },
            args.format,
            ws,
            offload_if_large=False,
        )
        return 2

    prog = CJIRProgram.from_dict(item["cjir"])
    with BoundedExecutionEngine(prims, max_workers=4) as engine:
        exec_res = engine.execute_cjir(prog, inp, workspace_root=ws, dependencies=item["dependencies"])
    ok = exec_res["status"] == "ok"
    dep_drifted = "guard_miss:dep_fingerprint:" in str(exec_res.get("reason", ""))
    reg.record_execution(
        target,
        success=ok,
        guard_failed=bool(exec_res.get("guard_failed")),
        immediate_invalidate=dep_drifted,
        cpu_ms=float(exec_res.get("cpu_ms", 0.0)),
    )
    san_res, inj_warnings = quarantine_nested_output(exec_res, source=target)
    append_ledger_event(
        ws,
        {
            "op": target,
            "ok": ok,
            "guard_failed": bool(exec_res.get("guard_failed")),
            "cpu_ms": float(exec_res.get("cpu_ms", 0.0)),
            "wall_ms": float(exec_res.get("wall_ms", 0.0)),
            "tokens_in_proxy": 0,
            "tokens_out_proxy": 24 if args.format == "compact" else approx_tokens(canonical_json(exec_res)),
            "model_calls": 0,
        },
    )
    out_rec = {"op": target, "status": exec_res["status"], "summary": san_res}
    if inj_warnings:
        out_rec["security_warning"] = True
        out_rec["injection_warnings"] = inj_warnings
    _emit(out_rec, args.format, ws)
    return 0 if ok else 1


def _cmd_batch(args: argparse.Namespace) -> int:
    from .context.evidence_store import EvidenceStore, default_evidence_db_path
    from .scheduler.engine import BoundedExecutionEngine

    ws = Path(args.workspace).resolve()
    tasks = _load_json_arg(args.tasks)
    prims = build_default_primitives()
    workers = max(1, min(32, int(args.workers)))
    with BoundedExecutionEngine(prims, max_workers=workers) as engine:
        res = engine.execute_batch(tasks, workspace_root=ws, enable_coalescing=not args.no_coalesce)
    summary = {k: v for k, v in res.items() if k != "results"}
    store = EvidenceStore(default_evidence_db_path(ws))
    ev = store.put(json.dumps(res, indent=2), source="batch")
    _emit({"op": "batch", "status": "ok" if res["failed"] == 0 else "partial", "ev_id": ev["ev_id"], "summary": summary}, args.format, ws, offload_if_large=False)
    return 0 if res["failed"] == 0 else 1


def _cmd_trace(args: argparse.Namespace) -> int:
    from .tracing.specializer import mine_and_specialize
    from .tracing.tracer import TraceRecorder, default_trace_path

    ws = Path(args.workspace).resolve()
    recorder = TraceRecorder(default_trace_path(ws))
    prims = build_default_primitives()
    if args.trace_action == "record":
        inp = _load_json_arg(args.inputs) if args.inputs else {}
        out = _load_json_arg(args.output) if args.output else {}
        ev = recorder.record(args.trace_id, args.step, args.op_name, inp, out, args.elapsed_ms)
        _emit({"op": "trace.record", "status": "ok", "summary": ev.to_dict()}, args.format, ws, offload_if_large=False)
        return 0
    grouped = recorder.group_by_trace()
    if args.trace_action == "analyze":
        flat = [e.to_dict() for evs in grouped.values() for e in evs]
        summary = prims.execute("infra.trace_analyze", {"events": flat})
        summary["traces"] = len(grouped)
        _emit({"op": "trace.analyze", "status": "ok", "summary": summary}, args.format, ws, offload_if_large=False)
        return 0
    cands = mine_and_specialize(
        grouped,
        prims,
        min_occurrences=args.min_occurrences,
        workspace_root=ws,
        origin_adapter=args.adapter,
    )
    out = [
        {
            "program_id": c.program.program_id,
            "pattern": list(c.pattern_ops),
            "occurrences": c.occurrence_count,
            "guard_kind": c.guard_kind,
            "replay_passed": c.replay_passed,
            "replay_detail": c.replay_detail,
            "varying_args": list(c.varying_args),
        }
        for c in cands
    ]
    _emit({"op": "trace.specialize", "status": "ok", "summary": {"candidates": len(out), "items": out}}, args.format, ws)
    return 0


def _cmd_evidence(args: argparse.Namespace) -> int:
    from .context.evidence_store import EvidenceStore, default_evidence_db_path

    ws = Path(args.workspace).resolve()
    store = EvidenceStore(default_evidence_db_path(ws))
    if args.ev_action == "list":
        rows = store.list_recent(limit=args.limit)
        _emit({"op": "evidence.list", "status": "ok", "summary": {"count": len(rows), "items": rows}}, args.format, ws, offload_if_large=False)
        return 0
    if args.ev_action == "search":
        hits = store.search(args.target, limit=args.limit)
        safe_hits, inj_w = quarantine_nested_output(hits, source="evidence.search")
        rec: dict[str, Any] = {"op": "evidence.search", "status": "ok", "summary": {"count": len(safe_hits), "hits": safe_hits}}
        if inj_w:
            rec["security_warning"] = True
            rec["injection_warnings"] = inj_w
        _emit(rec, args.format, ws, offload_if_large=False)
        return 0
    ls, le = None, None
    if args.lines and ":" in args.lines:
        a, b = args.lines.split(":", 1)
        ls, le = int(a), int(b)
    blob = store.get(args.target, line_start=ls, line_end=le, quarantine=True)
    if blob is None:
        _emit({"op": "evidence.get", "status": "error", "error": f"Unknown ev_id {args.target}"}, args.format, ws, offload_if_large=False)
        return 1
    if args.format == "json":
        print(json.dumps(blob, indent=2))
    else:
        warn = f" [SECURITY_WARNING: injection patterns stripped {blob['warnings']}]" if blob.get("injection_flagged") else ""
        print(f"{blob['ev_id']} ({blob['total_lines']}L, {blob['total_bytes']}B){warn}\n{blob['content']}")
    return 0


def _cmd_invalidate(args: argparse.Namespace) -> int:
    from .registry.store import (
        CapabilityRegistry,
        default_project_registry_path,
        default_shared_registry_path,
    )

    ws = Path(args.workspace).resolve()
    reg = CapabilityRegistry(
        default_shared_registry_path() if args.scope == "shared" else default_project_registry_path(ws),
        scope=args.scope,
    )
    if args.dep_key and args.new_fingerprint:
        inv = reg.invalidate_by_dependency(args.dep_key, args.new_fingerprint)
        _emit({"op": "invalidate", "status": "ok", "summary": {"invalidated": inv}}, args.format, ws, offload_if_large=False)
        return 0
    if args.harness_id:
        reg.transition(args.harness_id, "Invalidated", reason=args.reason or "manual_invalidation")
        _emit({"op": "invalidate", "status": "ok", "summary": {"invalidated": [args.harness_id]}}, args.format, ws, offload_if_large=False)
        return 0
    _emit({"op": "invalidate", "status": "error", "error": "Provide --harness-id or --dep-key + --new-fingerprint"}, args.format, ws, offload_if_large=False)
    return 1


def _cmd_stats(args: argparse.Namespace) -> int:
    from .accounting.economics import load_ledger_summary
    from .registry.store import (
        CapabilityRegistry,
        default_project_registry_path,
        default_shared_registry_path,
    )

    ws = Path(args.workspace).resolve()
    proj_reg = CapabilityRegistry(default_project_registry_path(ws), scope="project_private")
    shared_reg = CapabilityRegistry(default_shared_registry_path(), scope="shared")
    ledger = load_ledger_summary(ws)
    rec = {
        "op": "stats",
        "status": "ok",
        "summary": {
            "ledger": ledger.to_dict(),
            "project_registry": proj_reg.stats(),
            "shared_registry": shared_reg.stats(),
        },
    }
    _emit(rec, args.format, ws, offload_if_large=False)
    return 0


def _cmd_benchmark(args: argparse.Namespace) -> int:
    from .scheduler.engine import BoundedExecutionEngine

    ws = Path(args.workspace).resolve()
    prims = build_default_primitives()
    sizes = [int(x) for x in args.sizes.split(",")]
    rows = []
    with BoundedExecutionEngine(prims, max_workers=4) as engine:
        for n in sizes:
            tasks = [
                {"op": "sci.param_sweep", "args": {"expr": "x*2+1", "grid": {"x": [i % 10]}}}
                for i in range(n)
            ]
            res = engine.execute_batch(tasks, enable_coalescing=False, fast_inline_threshold=200_000)
            rows.append({
                "n": n,
                "ok": res["ok"],
                "wall_ms": res["wall_ms"],
                "tasks_per_min": res["tasks_per_min"],
            })
    _emit({"op": "benchmark", "status": "ok", "summary": {"throughput": rows}}, args.format, ws, offload_if_large=False)
    return 0


def _cmd_worker(args: argparse.Namespace) -> int:
    from .worker_daemon import WorkspaceWorkerServer, start_worker, stop_worker, worker_status

    ws = Path(args.workspace).resolve()
    action = args.worker_action
    if action == "serve":
        srv = WorkspaceWorkerServer(ws, idle_timeout_s=args.idle_timeout, max_workers=args.workers)
        srv.serve_forever()
        return 0
    if action == "start":
        res = start_worker(ws, idle_timeout_s=args.idle_timeout)
        _emit({"op": "worker.start", "status": "ok" if res.get("running") else "error", "summary": res}, args.format, ws, offload_if_large=False)
        return 0 if res.get("running") else 1
    if action == "stop":
        res = stop_worker(ws)
        _emit({"op": "worker.stop", "status": "ok" if res.get("stopped") else "error", "summary": res}, args.format, ws, offload_if_large=False)
        return 0 if res.get("stopped") else 1
    res = worker_status(ws)
    _emit({"op": "worker.status", "status": "ok", "summary": res}, args.format, ws, offload_if_large=False)
    return 0


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--workspace", default=argparse.SUPPRESS, help="Workspace root directory")
    common.add_argument(
        "--format",
        default=argparse.SUPPRESS,
        choices=["compact", "json", "standard", "mathematical", "security_critical", "final_report"],
    )
    common.add_argument("--adapter", default=argparse.SUPPRESS, help="Origin host adapter (claude-code, codex, antigravity, cli)")
    common.add_argument("--model", default=argparse.SUPPRESS, help="Origin model label for provenance")

    p = argparse.ArgumentParser(prog="cjit", description="Caveman JIT adaptive computational runtime CLI")
    p.add_argument("--workspace", default=".", help="Workspace root directory")
    p.add_argument("--format", default="compact", choices=["compact", "json", "standard", "mathematical", "security_critical", "final_report"])
    p.add_argument("--adapter", default="cli", help="Origin host adapter (claude-code, codex, antigravity, cli)")
    p.add_argument("--model", default="host", help="Origin model label for provenance")
    sub = p.add_subparsers(dest="command", required=True)

    sub.add_parser("doctor", parents=[common], help="Check runtime health, sandbox isolation, and skill installations").set_defaults(func=_cmd_doctor)

    sp = sub.add_parser("exec", parents=[common], help="Unified single-call lookup, route, guard-check, execute, verify, and evidence offload")
    sp.add_argument("target", help="Primitive/harness ID, JSON spec/batch, @file, or '-' for stdin")
    sp.add_argument("--inputs", default=None, help="JSON inputs for direct op or harness")
    sp.add_argument("--workers", type=int, default=4)
    sp.add_argument("--scope", choices=["project_private", "shared"], default="project_private")
    sp.add_argument("--activate", action="store_true")
    sp.add_argument("--record-trace", action="store_true")
    sp.add_argument("--trace-id", default=None)
    sp.set_defaults(func=_cmd_exec)

    sp = sub.add_parser("inspect", parents=[common], help="Inspect workspace inventory, symbols fingerprint, and registry state")
    sp.add_argument("--max-files", type=int, default=2000)
    sp.set_defaults(func=_cmd_inspect)

    sp = sub.add_parser("route", parents=[common], help="Select lowest sufficient L0-L5 level and check compilation economics")
    sp.add_argument("spec", help="JSON string or @file task specification")
    sp.add_argument("--budget-tokens", type=float, default=None)
    sp.set_defaults(func=_cmd_route)

    sp = sub.add_parser("find", parents=[common], help="Search trusted primitives and project/shared capability registries")
    sp.add_argument("query", nargs="?", default="")
    sp.add_argument("--active-only", action="store_true")
    sp.set_defaults(func=_cmd_find)

    sp = sub.add_parser("compose", parents=[common], help="Compose and optimize a typed L2 CJIR DAG from primitives")
    sp.add_argument("spec", help="JSON string or @file composition specification")
    sp.add_argument("--out", default=None)
    sp.set_defaults(func=_cmd_compose)

    sp = sub.add_parser("compile", parents=[common], help="Compile, verify, and register a CJIR micro-harness")
    sp.add_argument("spec", help="JSON string or @file harness spec")
    sp.add_argument("--scope", choices=["project_private", "shared"], default="project_private")
    sp.add_argument("--activate", action="store_true")
    sp.set_defaults(func=_cmd_compile)

    sp = sub.add_parser("verify", parents=[common], help="Run layered V0-V4 verification on a CJIR file or harness ID")
    sp.add_argument("target")
    sp.set_defaults(func=_cmd_verify)

    sp = sub.add_parser("run", parents=[common], help="Execute a trusted L0 primitive or verified Active harness")
    sp.add_argument("target")
    sp.add_argument("--inputs", default="{}")
    sp.add_argument("--allow-verified", action="store_true")
    sp.add_argument("--record-trace", action="store_true")
    sp.add_argument("--trace-id", default=None)
    sp.set_defaults(func=_cmd_run)

    sp = sub.add_parser("batch", parents=[common], help="Execute bounded parallel batch of primitive tasks with coalescing")
    sp.add_argument("tasks", help="JSON array or @file of {op, args}")
    sp.add_argument("--workers", type=int, default=4)
    sp.add_argument("--no-coalesce", action="store_true")
    sp.set_defaults(func=_cmd_batch)

    sp = sub.add_parser("trace", parents=[common], help="Record, analyze, or JIT-specialize observable execution traces")
    sp.add_argument("trace_action", choices=["record", "analyze", "specialize"])
    sp.add_argument("--trace-id", default="tr_cli")
    sp.add_argument("--step", type=int, default=0)
    sp.add_argument("--op-name", default="")
    sp.add_argument("--inputs", default="{}")
    sp.add_argument("--output", default="{}")
    sp.add_argument("--elapsed-ms", type=float, default=1.0)
    sp.add_argument("--min-occurrences", type=int, default=2)
    sp.set_defaults(func=_cmd_trace)

    sp = sub.add_parser("evidence", parents=[common], help="Query out-of-context SQLite FTS5 evidence store")
    sp.add_argument("ev_action", choices=["get", "search", "list"])
    sp.add_argument("target", nargs="?", default="")
    sp.add_argument("--lines", default=None)
    sp.add_argument("--limit", type=int, default=10)
    sp.set_defaults(func=_cmd_evidence)

    sp = sub.add_parser("invalidate", parents=[common], help="Invalidate harness by ID or changed dependency fingerprint")
    sp.add_argument("--harness-id", default=None)
    sp.add_argument("--dep-key", default=None)
    sp.add_argument("--new-fingerprint", default=None)
    sp.add_argument("--reason", default="")
    sp.add_argument("--scope", choices=["project_private", "shared"], default="project_private")
    sp.set_defaults(func=_cmd_invalidate)

    sub.add_parser("stats", parents=[common], help="Show separate resource accounting ledgers and registry stats").set_defaults(func=_cmd_stats)

    sp = sub.add_parser("benchmark", parents=[common], help="Run quick local throughput benchmark")
    sp.add_argument("--sizes", default="100,1000,10000")
    sp.set_defaults(func=_cmd_benchmark)

    sp = sub.add_parser("worker", parents=[common], help="Manage workspace-scoped persistent worker daemon")
    sp.add_argument("worker_action", choices=["start", "stop", "status", "serve"])
    sp.add_argument("--idle-timeout", type=float, default=300.0)
    sp.add_argument("--workers", type=int, default=4)
    sp.set_defaults(func=_cmd_worker)

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
