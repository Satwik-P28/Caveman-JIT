"""Phase IV forensic security regression suite covering R4-01 through R4-08."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import socket
import stat
from pathlib import Path

import pytest

from caveman_jit.ir import CJIRNode, CJIRProgram, CJIRType
from caveman_jit.ir.serializer import canonical_json, compute_content_hash
from caveman_jit.primitives import build_default_primitives
from caveman_jit.registry.store import (
    CapabilityRegistry,
    RegistryTransitionError,
    default_project_registry_path,
)
from caveman_jit.scheduler.engine import BoundedExecutionEngine
from caveman_jit.verification.layered import (
    compute_evidence_hmac,
    current_env_fingerprint,
    run_layered_verification,
)
from caveman_jit.worker_daemon import query_worker, start_worker, stop_worker


def _sandbox_prog(prog_id: str, code: str) -> CJIRProgram:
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


def _decl_prog(prog_id: str) -> CJIRProgram:
    return CJIRProgram(
        program_id=prog_id,
        name=prog_id,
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


def test_r4_01_reject_omitted_hash_and_digest_replay(tmp_path: Path):
    """Omitting content_hash, artifact_sha256, or evidence_digest must fail closed."""
    code = "def run(inputs):\n    return inputs['x'] + 1\n"
    prog = _sandbox_prog("p_r401", code)
    shared = CapabilityRegistry(tmp_path / "shared.db", scope="shared")
    hs = shared.register_harness(prog, artifact_code=code, initial_state="Generated")
    shared.transition(hs, "Tested")

    vb = run_layered_verification(prog, artifact_code=code, sample_inputs={"x": 2}, hmac_key=shared.verifier_hmac_key)
    base_ev = vb.to_dict()

    # Omit program_content_hash
    no_hash = dict(base_ev)
    no_hash.pop("program_content_hash", None)
    with pytest.raises(RegistryTransitionError, match="replay rejected"):
        shared.transition(hs, "Verified", verification_level=vb.highest_level, verification_evidence=no_hash)

    # Omit artifact_sha256 when artifact_code exists
    no_art = dict(base_ev)
    no_art.pop("artifact_sha256", None)
    with pytest.raises(RegistryTransitionError, match="artifact_sha256"):
        shared.transition(hs, "Verified", verification_level=vb.highest_level, verification_evidence=no_art)

    # Omit evidence_digest in structured bundle
    priv = CapabilityRegistry(tmp_path / "priv.db", scope="project_private")
    hp = priv.register_harness(prog, artifact_code=code, initial_state="Generated")
    priv.transition(hp, "Tested")
    no_dig = run_layered_verification(prog, artifact_code=code, sample_inputs={"x": 2}, hmac_key=priv.verifier_hmac_key).to_dict()
    no_dig.pop("evidence_digest", None)
    with pytest.raises(RegistryTransitionError, match="evidence_digest"):
        priv.transition(hp, "Verified", verification_level="contract", verification_evidence=no_dig)


def test_r4_02_reject_forged_unkeyed_digest_cross_key_hmac_and_env_mismatch(tmp_path: Path):
    """Unkeyed SHA-256 bundles, wrong-key HMACs, and Python env mismatches fail in shared scope."""
    code = "def run(inputs):\n    return inputs['x'] * 2\n"
    prog = _sandbox_prog("p_r402", code)
    c_hash = compute_content_hash(prog)
    art_hash = f"sha256:{hashlib.sha256(code.encode('utf-8')).hexdigest()}"
    layers = [
        {"layer": "V0_syntactic", "passed": True, "detail": "forged", "evidence": {}},
        {"layer": "V1_typed", "passed": True, "detail": "forged", "evidence": {}},
        {"layer": "V4_smt", "passed": True, "detail": "forged_unsat", "evidence": {}},
    ]
    env_fp = current_env_fingerprint()
    dig = "sha256:" + hashlib.sha256(
        canonical_json(
            {
                "program_content_hash": c_hash,
                "artifact_sha256": art_hash,
                "highest_level": "smt_proven",
                "layers": layers,
                "env_fingerprint": env_fp,
            }
        ).encode("utf-8")
    ).hexdigest()

    forged_unkeyed = {
        "passed": True,
        "highest_level": "smt_proven",
        "program_content_hash": c_hash,
        "artifact_sha256": art_hash,
        "env_fingerprint": env_fp,
        "evidence_digest": dig,
        "layers": layers,
        "counterexamples": [],
    }
    shared = CapabilityRegistry(tmp_path / "shared.db", scope="shared")
    hs = shared.register_harness(prog, artifact_code=code, initial_state="Generated")
    shared.transition(hs, "Tested")
    with pytest.raises(RegistryTransitionError, match="HMAC authenticity"):
        shared.transition(hs, "Verified", verification_level="smt_proven", verification_evidence=forged_unkeyed)

    # Bundle signed by a *different* registry's key must be rejected
    other = CapabilityRegistry(tmp_path / "other.db", scope="project_private")
    vb_other = run_layered_verification(prog, artifact_code=code, sample_inputs={"x": 3}, hmac_key=other.verifier_hmac_key).to_dict()
    with pytest.raises(RegistryTransitionError, match="HMAC authenticity"):
        shared.transition(hs, "Verified", verification_level="contract", verification_evidence=vb_other)

    # Wrong Python version env_fingerprint rejected
    bad_env = run_layered_verification(prog, artifact_code=code, sample_inputs={"x": 3}, hmac_key=shared.verifier_hmac_key).to_dict()
    bad_env["env_fingerprint"] = {"python": "3.9.0", "platform": "linux"}
    bad_env["evidence_digest"] = "sha256:" + hashlib.sha256(
        canonical_json(
            {
                "program_content_hash": bad_env["program_content_hash"],
                "artifact_sha256": bad_env["artifact_sha256"],
                "highest_level": bad_env["highest_level"],
                "layers": bad_env["layers"],
                "env_fingerprint": bad_env["env_fingerprint"],
            }
        ).encode("utf-8")
    ).hexdigest()
    bad_env["evidence_hmac"] = compute_evidence_hmac(bad_env, shared.verifier_hmac_key)
    with pytest.raises(RegistryTransitionError, match="env_fingerprint mismatch"):
        shared.transition(hs, "Verified", verification_level="contract", verification_evidence=bad_env)

    # Unstructured Z3 claim rejected even in project_private
    hp = other.register_harness(prog, artifact_code=code, initial_state="Generated")
    other.transition(hp, "Tested")
    with pytest.raises(RegistryTransitionError, match="V4_smt"):
        other.transition(hp, "Verified", verification_level="smt_proven", verification_evidence={"solver": "z3", "passed": True})


def test_r4_03_promote_to_shared_blocks_laundering_and_sanitizes_without_ws_arg(tmp_path: Path):
    """promote_to_shared must not launder unauthenticated levels and always sanitizes private paths/secrets."""
    proj = CapabilityRegistry(tmp_path / "proj.db", scope="project_private")
    shared = CapabilityRegistry(tmp_path / "shared.db", scope="shared")

    # Case 1: unauthenticated declarative pbt/contract cannot launder to shared as 'pbt' (demoted to live typed)
    decl = _decl_prog("p_decl_launder")
    hd = proj.register_harness(decl, initial_state="Generated")
    proj.transition(hd, "Tested")
    proj.transition(hd, "Verified", verification_level="pbt", verification_evidence={"ok": True})
    proj.transition(hd, "Active")
    proj.promote_to_shared(hd, shared)  # no source_workspace_root supplied
    promoted = shared.get(hd)
    assert promoted is not None
    assert promoted["verification_level"] == "typed"
    assert "evidence_hmac" in promoted["verification_evidence"]

    # Case 2: unauthenticated custom SANDBOX_EXEC code with hand-rolled SHA-256 must fail promotion
    code = "def run(inputs):\n    return inputs['x'] + 10\n"
    sb = _sandbox_prog("p_sb_unauth", code)
    hsb = proj.register_harness(sb, artifact_code=code, initial_state="Generated")
    proj.transition(hsb, "Tested")
    unauth = run_layered_verification(sb, artifact_code=code, sample_inputs={"x": 1}).to_dict()
    proj.transition(hsb, "Verified", verification_level="contract", verification_evidence=unauth)
    proj.transition(hsb, "Active")
    with pytest.raises(RegistryTransitionError, match="HMAC authenticity"):
        proj.promote_to_shared(hsb, shared)

    # Case 3: private path inside CJIR rejected even when source_workspace_root=None
    priv_code = "def run(inputs):\n    return '/home/alice/secret/data'\n"
    leak = _sandbox_prog("p_path_leak", priv_code)
    hl = proj.register_harness(leak, artifact_code=priv_code, initial_state="Generated")
    proj.transition(hl, "Tested")
    vb_l = run_layered_verification(leak, artifact_code=priv_code, sample_inputs={"x": 1}, hmac_key=proj.verifier_hmac_key).to_dict()
    proj.transition(hl, "Verified", verification_level="contract", verification_evidence=vb_l)
    proj.transition(hl, "Active")
    with pytest.raises(RegistryTransitionError, match="Refusing shared-registry write"):
        proj.promote_to_shared(hl, shared)  # omitted source_workspace_root

    # Case 4: import_bundle rejects private path into shared registry
    with pytest.raises(RegistryTransitionError, match="Refusing shared-registry write"):
        shared.import_bundle({"items": [{"cjir": leak.to_dict(), "artifact_code": priv_code}]})

    # Case 5: genuine HMAC-authenticated SANDBOX_EXEC harness preserves earned contract level
    good = _sandbox_prog("p_good_sb", code)
    hg = proj.register_harness(good, artifact_code=code, initial_state="Generated")
    proj.transition(hg, "Tested")
    vb_g = run_layered_verification(good, artifact_code=code, sample_inputs={"x": 4}, hmac_key=proj.verifier_hmac_key).to_dict()
    proj.transition(hg, "Verified", verification_level="contract", verification_evidence=vb_g)
    proj.transition(hg, "Active")
    proj.promote_to_shared(hg, shared)
    g_shared = shared.get(hg)
    assert g_shared is not None and g_shared["verification_level"] == "contract"


def test_r4_04_worker_ipc_enforces_per_workspace_auth_token(tmp_path: Path):
    """Persistent worker daemon must reject unauthenticated or wrong-token Unix socket requests."""
    ws = tmp_path / "ws_worker"
    ws.mkdir()
    info = start_worker(ws)
    try:
        assert info.get("ok") is True
        meta_path = ws / ".cjit" / "worker.meta.json"
        st = os.lstat(meta_path)
        assert (st.st_mode & 0o077) == 0
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        assert len(meta.get("auth_token", "")) >= 32
        sock_path = meta["sock_path"]
        sock_dir_st = os.lstat(Path(sock_path).parent)
        assert (sock_dir_st.st_mode & 0o077) == 0

        # Raw socket RPC without token
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(2.0)
            s.connect(sock_path)
            s.sendall(b'{"cmd": "ping"}\n')
            resp = json.loads(s.makefile("r", encoding="utf-8").readline())
        assert resp["ok"] is False and resp["rc"] == 2
        assert "authentication failed" in resp["error"].lower()

        # Query helper without meta token
        no_tok = query_worker(ws, {"cmd": "ping"}, include_meta_token=False)
        assert no_tok["ok"] is False and no_tok["rc"] == 2

        # Wrong token
        bad_tok = query_worker(ws, {"cmd": "ping", "auth_token": "deadbeef"}, include_meta_token=False)
        assert bad_tok["ok"] is False and bad_tok["rc"] == 2

        # Genuine query_worker passes token cleanly
        ping = query_worker(ws, {"cmd": "ping"})
        assert ping["ok"] is True and ping["rc"] == 0
    finally:
        stop_worker(ws)


def test_r4_05_fs_node_cache_tracks_path_paths_and_mutations(tmp_path: Path):
    """FS_READ cache must invalidate when files referenced via 'path' or 'paths' change."""
    ws = tmp_path / "ws_cache"
    ws.mkdir()
    cfg = ws / "app.json"
    cfg.write_text('{"alpha": 1}\n', encoding="utf-8")
    mod = ws / "mod.py"
    mod.write_text("def f_v1():\n    return 1\n", encoding="utf-8")

    prims = build_default_primitives()
    p_cfg = CJIRProgram(
        program_id="p_cfg",
        name="p_cfg",
        version="1.0.0",
        inputs={},
        outputs={"c": "n1"},
        nodes=(
            CJIRNode(
                id="n1",
                kind="PRIMITIVE",
                op_ref="swe.config_validate",
                args={"path": "app.json"},
                out_type=CJIRType(base="dict"),
                effects=("FS_READ",),
                capabilities_required=("FS_READ_WORKSPACE",),
            ),
        ),
        allowed_effects=("FS_READ",),
        allowed_capabilities=("FS_READ_WORKSPACE",),
    )
    p_sym = CJIRProgram(
        program_id="p_sym",
        name="p_sym",
        version="1.0.0",
        inputs={},
        outputs={"s": "n1"},
        nodes=(
            CJIRNode(
                id="n1",
                kind="PRIMITIVE",
                op_ref="swe.symbol_extract",
                args={"paths": ["mod.py"]},
                out_type=CJIRType(base="dict"),
                effects=("FS_READ",),
                capabilities_required=("FS_READ_WORKSPACE",),
            ),
        ),
        allowed_effects=("FS_READ",),
        allowed_capabilities=("FS_READ_WORKSPACE",),
    )
    with BoundedExecutionEngine(prims, max_workers=2) as eng:
        c1 = eng.execute_cjir(p_cfg, {}, workspace_root=ws)
        assert c1["outputs"]["c"]["top_keys"] == ["alpha"]
        os.utime(cfg, (cfg.stat().st_atime, cfg.stat().st_mtime + 2))
        cfg.write_text('{"alpha": 1, "beta": 2}\n', encoding="utf-8")
        c2 = eng.execute_cjir(p_cfg, {}, workspace_root=ws)
        assert c2["outputs"]["c"]["top_keys"] == ["alpha", "beta"]

        s1 = eng.execute_cjir(p_sym, {}, workspace_root=ws)
        assert [x["name"] for x in s1["outputs"]["s"]["symbols"]] == ["f_v1"]
        mod.write_text("def f_v2_renamed():\n    return 2\n", encoding="utf-8")
        s2 = eng.execute_cjir(p_sym, {}, workspace_root=ws)
        assert [x["name"] for x in s2["outputs"]["s"]["symbols"]] == ["f_v2_renamed"]


def test_r4_06_node_cache_prevents_mutable_output_aliasing(tmp_path: Path):
    """Caller mutating a cached node output must not corrupt subsequent cache hits."""
    ws = tmp_path / "ws_alias"
    ws.mkdir()
    (ws / "a.py").write_text("x = 1\n", encoding="utf-8")
    prims = build_default_primitives()
    prog = _decl_prog("p_alias")
    with BoundedExecutionEngine(prims, max_workers=2) as eng:
        r1 = eng.execute_cjir(prog, {}, workspace_root=ws)
        orig_count = r1["outputs"]["y"]["file_count"]
        r1["outputs"]["y"]["file_count"] = -999
        r1["outputs"]["y"]["files"].append({"path": "injected"})
        r2 = eng.execute_cjir(prog, {}, workspace_root=ws)
        assert r2["outputs"]["y"]["file_count"] == orig_count
        assert all(f["path"] != "injected" for f in r2["outputs"]["y"]["files"])


def test_r4_07_param_sweep_hard_cap_blocks_unbounded_grid():
    prims = build_default_primitives()
    with pytest.raises(ValueError, match="max_points"):
        prims.execute(
            "sci.param_sweep",
            {"expr": "x + 1", "grid": {"x": [1, 2, 3]}, "max_points": 10**9},
        )


def test_r4_08_nofollow_rejects_symlinks_in_primitives_and_verifier_key(tmp_path: Path):
    """Primitives and verifier key loader must refuse symlink targets."""
    secret = tmp_path / "outside_secret.txt"
    secret.write_text('{"secret": "top"}\n', encoding="utf-8")
    ws = tmp_path / "ws_sym"
    ws.mkdir()
    (ws / "leak.json").symlink_to(secret)

    prims = build_default_primitives()
    with pytest.raises((PermissionError, ValueError, OSError)):
        prims.execute("swe.config_validate", {"path": "leak.json"}, workspace_root=ws)

    # Symlinked verifier key file must fail closed rather than follow link
    db_dir = tmp_path / "key_sym"
    db_dir.mkdir()
    target_key = tmp_path / "decoy.key"
    target_key.write_text("00" * 32, encoding="utf-8")
    (db_dir / ".bad.verifier.key").symlink_to(target_key)
    with pytest.raises(RegistryTransitionError, match="non-regular"):
        CapabilityRegistry(db_dir / "bad.db", scope="project_private")
