"""Tests for SQLite registry lifecycle gates, concurrency, cross-model reuse, and isolation."""

from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import pytest

from caveman_jit.compiler import compile_composition
from caveman_jit.ir import CJIRNode, CJIRProgram, CJIRType
from caveman_jit.primitives import build_default_primitives
from caveman_jit.registry import CapabilityRegistry, RegistryTransitionError


def _make_harness(name: str = "stats_hrn", adapter: str = "claude-code") -> CJIRProgram:
    prims = build_default_primitives()
    return compile_composition(
        name=name,
        steps=[{"id": "n0", "kind": "PRIMITIVE", "op_ref": "sci.exact_stats", "args": {"values": "$input:vals"}}],
        inputs={"vals": "list"},
        outputs={"result": "n0"},
        primitives=prims,
        origin_adapter=adapter,
        origin_model="test-model",
    )


def test_lifecycle_blocks_silent_activation_and_promotion(tmp_path: Path):
    reg = CapabilityRegistry(tmp_path / "reg.sqlite", scope="project_private")
    p = _make_harness()
    with pytest.raises(RegistryTransitionError):
        reg.register_harness(p, initial_state="Active")
    hid = reg.register_harness(p, initial_state="Generated")
    with pytest.raises(RegistryTransitionError):
        reg.transition(hid, "Active")
    reg.transition(hid, "Tested")
    with pytest.raises(RegistryTransitionError):
        reg.transition(hid, "Verified", verification_level="unverified")
    reg.transition(hid, "Verified", verification_level="pbt", verification_evidence={"passed": True})
    reg.transition(hid, "Active")
    assert reg.get(hid)["state"] == "Active"


def test_cross_model_claude_to_codex_and_shared_sanitization(tmp_path: Path):
    proj_reg = CapabilityRegistry(tmp_path / "proj.sqlite", scope="project_private")
    shared_reg = CapabilityRegistry(tmp_path / "shared.sqlite", scope="shared")

    # Clean harness created by Claude Code -> promoted -> retrieved by Codex
    p = _make_harness("portable_stats", adapter="claude-code")
    hid = proj_reg.register_harness(p, dependencies={"schema": "v1"}, origin_adapter="claude-code")
    proj_reg.transition(hid, "Generated")
    proj_reg.transition(hid, "Tested")
    proj_reg.transition(hid, "Verified", verification_level="pbt", verification_evidence={"ok": True})
    proj_reg.transition(hid, "Active")
    proj_reg.promote_to_shared(hid, shared_reg)
    fetched = shared_reg.get(hid)
    assert fetched is not None
    assert fetched["state"] == "Active"
    assert fetched["origin_adapter"] == "claude-code"

    # Dependency invalidation works
    inv = shared_reg.invalidate_by_dependency("schema", "v2")
    assert inv == [hid]
    assert shared_reg.get(hid)["state"] == "Invalidated"

    # Secret or hardcoded home path MUST be rejected by shared registry
    leaky = CJIRProgram(
        program_id="leaky_1",
        name="leaky",
        version="1.0.0",
        inputs={},
        outputs={"o": "n0"},
        nodes=(CJIRNode(id="n0", kind="CONST", op_ref="c", args={"value": "/home/alice/private/secret.txt"}),),
    )
    with pytest.raises(RegistryTransitionError):
        shared_reg.register_harness(leaky)


def test_circuit_breaker_and_import_quarantine(tmp_path: Path):
    reg = CapabilityRegistry(tmp_path / "r1.sqlite")
    p = _make_harness("cb_test")
    hid = reg.register_harness(p)
    reg.transition(hid, "Generated")
    reg.transition(hid, "Tested")
    reg.transition(hid, "Verified", verification_level="contract", verification_evidence={"ok": True})
    reg.transition(hid, "Active")

    r1 = reg.record_execution(hid, success=False, guard_failed=True, max_consecutive_failures=2)
    assert not r1["circuit_breaker_tripped"]
    r2 = reg.record_execution(hid, success=False, guard_failed=True, max_consecutive_failures=2)
    assert r2["circuit_breaker_tripped"]
    assert reg.get(hid)["state"] == "Quarantined"

    # Export/import ALWAYS lands in Quarantined state
    bundle = reg.export_bundle([hid])
    reg2 = CapabilityRegistry(tmp_path / "r2.sqlite")
    imported = reg2.import_bundle(bundle)
    assert imported == [hid]
    assert reg2.get(hid)["state"] == "Quarantined"


def _concurrent_worker(args: tuple[str, int]) -> str:
    db_path, idx = args
    reg = CapabilityRegistry(db_path)
    p = _make_harness(f"conc_{idx}")
    return reg.register_harness(p)


def test_concurrent_multiprocess_registry_writes(tmp_path: Path):
    db = str(tmp_path / "conc.sqlite")
    CapabilityRegistry(db)  # ensure schema init
    with ProcessPoolExecutor(max_workers=4) as ex:
        ids = list(ex.map(_concurrent_worker, [(db, i) for i in range(12)]))
    assert len(set(ids)) == 12
    assert len(CapabilityRegistry(db).search()) == 12
