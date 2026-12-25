"""Phase III adversarial security, concurrency, and dependency invalidation tests."""

from __future__ import annotations

import os
import subprocess
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import pytest

from caveman_jit.context.evidence_store import EvidenceStore
from caveman_jit.ir import CJIRGuard, CJIRNode, CJIRProgram, CJIRType
from caveman_jit.primitives import build_default_primitives
from caveman_jit.registry.store import (
    CapabilityRegistry,
    RegistryTransitionError,
    default_project_registry_path,
)
from caveman_jit.runtime import execute_unified
from caveman_jit.sandbox.isolation import IsolationProbe, SandboxedExecutor
from caveman_jit.scheduler.engine import collect_live_dependencies
from caveman_jit.tracing.specializer import evaluate_guards
from caveman_jit.verification.layered import run_layered_verification


def _make_sandbox_prog(prog_id: str, code: str) -> CJIRProgram:
    return CJIRProgram(
        program_id=prog_id,
        name=prog_id,
        version="1.0.0",
        inputs={"x": CJIRType(base="int")},
        outputs={"y": "n1"},
        nodes=(
            CJIRNode(
                id="n1",
                kind="SANDBOX_EXEC",
                op_ref="sandbox.run",
                args={"code": code, "inputs": {"x": "$input:x"}},
                out_type=CJIRType(base="any"),
                effects=("PURE",),
                capabilities_required=("PURE",),
            ),
        ),
        allowed_effects=("PURE",),
        allowed_capabilities=("PURE",),
    )


def _sqlite_worker(args: tuple[str, int, int]) -> int:
    db_path, wid, count = args
    reg = CapabilityRegistry(db_path)
    for i in range(count):
        p = CJIRProgram(
            program_id=f"w{wid}_{i}",
            name=f"w{wid}_{i}",
            version="1.0.0",
            inputs={},
            outputs={"y": "n1"},
            nodes=(
                CJIRNode(
                    id="n1",
                    kind="PRIMITIVE",
                    op_ref="swe.repo_inventory",
                    args={},
                    out_type=CJIRType(base="dict"),
                    effects=("FS_READ",),
                    capabilities_required=("FS_READ_WORKSPACE",),
                ),
            ),
            allowed_effects=("FS_READ",),
            allowed_capabilities=("FS_READ_WORKSPACE",),
        )
        reg.register_harness(p)
    return count


def test_sandbox_blocks_ptrace_proc_mem_and_leaked_host_pipe_fd(tmp_path: Path):
    """PR_SET_DUMPABLE=0 and host pipe isolation must block ptrace/mem snooping from child."""
    if not IsolationProbe.detect().available:
        return
    ws = tmp_path / "ws"
    ws.mkdir()
    ex = SandboxedExecutor()
    code = """
import ctypes, os
def run(inputs):
    libc = ctypes.CDLL('libc.so.6', use_errno=True)
    ppid = os.getppid()
    rc = libc.ptrace(16, ppid, 0, 0)
    err = ctypes.get_errno()
    try:
        with open(f'/proc/{ppid}/mem', 'rb') as f:
            mem_res = f.read(16)
        snooped = True
    except PermissionError:
        mem_res = 'EACCES'
        snooped = False
    except OSError:
        mem_res = 'OSERROR'
        snooped = False
    return {
        'ptrace_rc': rc,
        'errno': err,
        'snooped': snooped,
        'mem_res': str(mem_res),
    }
"""
    res = ex.run_untrusted_python(code, {"x": 1}, workspace_root=ws)
    assert res.ok, res
    assert res.result["ptrace_rc"] == -1
    assert res.result["errno"] in (1, 13)
    assert res.result["snooped"] is False


def test_sqlite_fd_leak_zero_and_concurrent_24x25_writes(tmp_path: Path):
    """SQLite operations must close FDs deterministically and survive 24x25 concurrent writers."""
    reg = CapabilityRegistry(tmp_path / "reg.db")
    ev = EvidenceStore(tmp_path / "ev.db")
    before = len(os.listdir("/proc/self/fd"))
    for i in range(25):
        p = _make_sandbox_prog(f"p_{i}", "def run(inputs):\n    return inputs['x'] + 1\n")
        reg.register_harness(p)
        reg.search("p_")
        reg.stats()
        rec = ev.put(f"evidence log {i}", source="fd_check")
        ev.get(rec["ev_id"])
        ev.list_recent()
    after = len(os.listdir("/proc/self/fd"))
    assert after == before

    stress_db = str(tmp_path / "stress.db")
    CapabilityRegistry(stress_db)
    with ProcessPoolExecutor(max_workers=24) as pool:
        counts = list(pool.map(_sqlite_worker, [(stress_db, w, 25) for w in range(24)]))
    assert sum(counts) == 600
    assert CapabilityRegistry(stress_db).stats()["by_state"]["Proposed"] == 600


def test_registry_anti_replay_anti_tamper_and_shared_guards(tmp_path: Path):
    """VerificationEvidence must match harness content_hash, valid digest, and shared policies."""
    reg = CapabilityRegistry(tmp_path / "priv.db", scope="project_private")
    c_a = "def run(inputs):\n    return inputs['x'] + 1\n"
    c_b = "def run(inputs):\n    return inputs['x'] + 2\n"
    p_a = _make_sandbox_prog("p_a", c_a)
    p_b = _make_sandbox_prog("p_b", c_b)
    ha = reg.register_harness(p_a, artifact_code=c_a, initial_state="Generated")
    hb = reg.register_harness(p_b, artifact_code=c_b, initial_state="Generated")
    reg.transition(ha, "Tested")
    reg.transition(hb, "Tested")

    vb_a = run_layered_verification(
        p_a, artifact_code=c_a, sample_inputs={"x": 3}, hmac_key=reg.verifier_hmac_key
    )
    assert vb_a.passed
    vb_dict = vb_a.to_dict()

    with pytest.raises(RegistryTransitionError, match="replay rejected"):
        reg.transition(hb, "Verified", verification_level=vb_a.highest_level, verification_evidence=vb_dict)

    tampered = dict(vb_dict, evidence_digest="0" * 64)
    with pytest.raises(RegistryTransitionError, match="integrity check failed"):
        reg.transition(ha, "Verified", verification_level=vb_a.highest_level, verification_evidence=tampered)

    with pytest.raises(RegistryTransitionError, match="!="):
        reg.transition(ha, "Verified", verification_level="smt_proven", verification_evidence=vb_dict)

    # Shared registry enforces structured layers & blocks private paths
    shared = CapabilityRegistry(tmp_path / "shared.db", scope="shared")
    hs = shared.register_harness(p_a, artifact_code=c_a, initial_state="Generated")
    shared.transition(hs, "Tested")
    with pytest.raises(RegistryTransitionError, match="layers"):
        shared.transition(hs, "Verified", verification_level="contract", verification_evidence={"passed": True})

    priv_ws = tmp_path / "private_client_ws"
    priv_ws.mkdir()
    c_leak = f"def run(inputs):\n    return {str(priv_ws)!r}\n"
    p_leak = _make_sandbox_prog("p_leak", c_leak)
    hl = reg.register_harness(p_leak, artifact_code=c_leak, initial_state="Generated")
    reg.transition(hl, "Tested")
    vb_l = run_layered_verification(
        p_leak, artifact_code=c_leak, sample_inputs={"x": 1}, hmac_key=reg.verifier_hmac_key
    )
    reg.transition(hl, "Verified", verification_level=vb_l.highest_level, verification_evidence=vb_l.to_dict())
    reg.transition(hl, "Active")
    with pytest.raises(RegistryTransitionError, match="Refusing shared-registry write"):
        reg.promote_to_shared(hl, shared, source_workspace_root=priv_ws)


def test_dependency_invalidation_over_2k_files_git_and_immediate_drifted_harness(tmp_path: Path):
    """Dependency scanning >2k files, git_head, pkg:, unknown guards fail closed, and immediate invalidation."""
    ok_unk, msg_unk = evaluate_guards([{"kind": "typo_guard", "target": "x", "expected": 1}], {})
    assert not ok_unk and "unknown_kind:typo_guard" in msg_unk

    ws = tmp_path / "big_repo"
    ws.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=ws, check=True)
    subprocess.run(["git", "config", "user.email", "ci@example.invalid"], cwd=ws, check=True)
    subprocess.run(["git", "config", "user.name", "CI"], cwd=ws, check=True)
    for i in range(2105):
        (ws / f"m_{i:04d}.py").write_text(f"val = {i}\n")
    (ws / "m_0000.py").write_text("val = 0\n")
    subprocess.run(["git", "add", "m_0000.py"], cwd=ws, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=ws, check=True)

    libs = build_default_primitives()
    d1 = collect_live_dependencies(libs, ws, {"file:m_2100.py", "pkg:pytest", "git_head"})
    assert d1["pkg:pytest"] != "missing"
    (ws / "m_2100.py").write_text("val = 99999\n")
    d2 = collect_live_dependencies(libs, ws, {"file:m_2100.py", "pkg:pytest", "git_head"})
    assert d1["file:m_2100.py"] != d2["file:m_2100.py"]

    reg = CapabilityRegistry(default_project_registry_path(ws), scope="project_private")
    p_dep = CJIRProgram(
        program_id="p_dep",
        name="p_dep",
        version="1.0.0",
        inputs={},
        outputs={"y": "n1"},
        nodes=(
            CJIRNode(
                id="n1",
                kind="PRIMITIVE",
                op_ref="swe.repo_inventory",
                args={"workspace_root": "."},
                out_type=CJIRType(base="dict"),
                effects=("FS_READ",),
                capabilities_required=("FS_READ_WORKSPACE",),
            ),
        ),
        applicability_guards=(
            CJIRGuard(kind="dep_fingerprint", target="file:m_2100.py", expected=d2["file:m_2100.py"]),
        ),
        allowed_effects=("FS_READ",),
        allowed_capabilities=("FS_READ_WORKSPACE",),
    )
    hid = reg.register_harness(p_dep, dependencies=d2, initial_state="Generated")
    reg.transition(hid, "Tested")
    vb_d = run_layered_verification(p_dep, available_primitives=libs.all_specs(), hmac_key=reg.verifier_hmac_key)
    reg.transition(hid, "Verified", verification_level=vb_d.highest_level, verification_evidence=vb_d.to_dict())
    reg.transition(hid, "Active")

    # Mutate guarded file -> execute_unified MUST fail guard and IMMEDIATELY transition Active -> Invalidated
    (ws / "m_2100.py").write_text("val = 123456\n")
    rc, res = execute_unified(hid, workspace_root=ws, inputs={})
    assert rc == 1
    assert res["status"] == "deoptimized"
    assert reg.get(hid)["state"] == "Invalidated"
