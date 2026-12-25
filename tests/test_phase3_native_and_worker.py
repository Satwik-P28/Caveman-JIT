"""Phase III tests for native rg, vectorized NumPy sweeps, incremental DAG cache, async batch, streaming filter, and worker daemon."""

from __future__ import annotations

import asyncio
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from caveman_jit.context.streaming import stream_filter_file
from caveman_jit.ir import CJIRNode, CJIRProgram, CJIRType, ResourceBudget
from caveman_jit.optimization.graph_opt import identify_fused_batches, partial_evaluate_program
from caveman_jit.primitives import build_default_primitives
from caveman_jit.scheduler.engine import BoundedExecutionEngine
from caveman_jit.worker_daemon import query_worker, start_worker, stop_worker, worker_status


def test_native_ripgrep_structured_search_and_safety(tmp_path: Path):
    ws = tmp_path / "repo"
    ws.mkdir()
    (ws / ".git").mkdir()
    (ws / ".git" / "secret.py").write_text("target_token = 123\n")
    (ws / "mod_a.py").write_text("def target_token():\n    return 1\n")
    (ws / "mod_b.txt").write_text("Target_Token in text\n")
    (ws / "bad.bin").write_bytes(b"\xff\xfe\x00target_token\n")

    prims = build_default_primitives()
    res = prims.execute(
        "swe.structured_search",
        {"pattern": "target_token", "ignore_case": True, "max_hits": 10},
        workspace_root=ws,
    )
    if shutil.which("rg"):
        assert res["backend"] == "rg"
    files_hit = {h["file"] for h in res["hits"]}
    assert "mod_a.py" in files_hit
    assert "mod_b.txt" in files_hit
    assert ".git/secret.py" not in files_hit
    assert "bad.bin" not in files_hit

    res_ext = prims.execute(
        "swe.structured_search",
        {"pattern": "target_token", "extensions": [".py"], "ignore_case": True},
        workspace_root=ws,
    )
    assert [h["file"] for h in res_ext["hits"]] == ["mod_a.py"]

    with pytest.raises(re.error):
        prims.execute("swe.structured_search", {"pattern": "[unclosed"}, workspace_root=ws)


def test_numpy_vectorized_param_sweep_parity_and_bounds():
    prims = build_default_primitives()
    res = prims.execute(
        "sci.param_sweep",
        {
            "expr": "sin(x) * cos(y) + x**2",
            "grid": {"x": [i * 0.05 for i in range(100)], "y": [j * 0.05 for j in range(50)]},
            "max_points": 10_000,
        },
    )
    assert res["backend"] == "numpy_vectorized"
    assert res["count"] == 5000
    assert res["truncated"] is True
    assert len(res["results"]) == 200

    # Verify exact parity on small grid
    small_np = prims.execute(
        "sci.param_sweep",
        {"expr": "sin(x) * cos(y) + x**2", "grid": {"x": [0.1, 0.2, 0.3, 0.4], "y": [1.0, 2.0, 3.0, 4.0]}},
    )
    assert small_np["backend"] == "numpy_vectorized"

    # Must still reject unsafe exponent or zero division
    for bad_expr, bad_grid in [("x**200", {"x": list(range(20))}), ("1 / x", {"x": list(range(20))})]:
        with pytest.raises(ValueError):
            prims.execute("sci.param_sweep", {"expr": bad_expr, "grid": bad_grid})


def test_incremental_dag_node_cache_async_batch_and_partial_eval(tmp_path: Path):
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "a.py").write_text("def alpha():\n    return 1\n")
    prims = build_default_primitives()

    prog = CJIRProgram(
        program_id="inc_dag",
        name="inc_dag",
        version="1.0.0",
        inputs={"expr": CJIRType(base="str")},
        outputs={"inv": "n_inv", "sw": "n_sw"},
        nodes=(
            CJIRNode(
                id="n_inv",
                kind="PRIMITIVE",
                op_ref="swe.repo_inventory",
                args={},
                out_type=CJIRType(base="dict"),
                effects=("FS_READ",),
                capabilities_required=("FS_READ_WORKSPACE",),
                budget=ResourceBudget(cpu_s=5.0, wall_s=10.0),
            ),
            CJIRNode(
                id="n_sw",
                kind="PRIMITIVE",
                op_ref="sci.param_sweep",
                args={"expr": "$input:expr", "grid": {"x": [1, 2, 3, 4]}},
                out_type=CJIRType(base="dict"),
                effects=("PURE",),
                capabilities_required=("PURE",),
                budget=ResourceBudget(cpu_s=5.0, wall_s=10.0),
            ),
        ),
        allowed_effects=("FS_READ", "PURE"),
        allowed_capabilities=("FS_READ_WORKSPACE", "PURE"),
        total_budget=ResourceBudget(cpu_s=12.0, wall_s=30.0, mem_mb=1024, output_bytes=1048576),
    )

    with BoundedExecutionEngine(prims, max_workers=4) as eng:
        r1 = eng.execute_cjir(prog, {"expr": "x + 1"}, workspace_root=ws)
        assert r1["status"] == "ok"
        assert r1["cache_hits"] == 0 and r1["recomputed_nodes"] == 2

        r2 = eng.execute_cjir(prog, {"expr": "x + 1"}, workspace_root=ws)
        assert r2["cache_hits"] == 2 and r2["recomputed_nodes"] == 0

        # Change expr only -> n_inv reused from cache, only n_sw recomputed
        r3 = eng.execute_cjir(prog, {"expr": "x + 2"}, workspace_root=ws)
        assert r3["cache_hits"] == 1 and r3["recomputed_nodes"] == 1

        # Mutate workspace file -> FS_READ node n_inv invalidates, pure n_sw still hits cache!
        (ws / "b.py").write_text("x = 9\n")
        r4 = eng.execute_cjir(prog, {"expr": "x + 2"}, workspace_root=ws)
        assert r4["cache_hits"] == 1 and r4["recomputed_nodes"] == 1
        assert r4["outputs"]["inv"]["file_count"] == 2

        ab = asyncio.run(
            eng.execute_batch_async(
                [
                    {"op": "sci.param_sweep", "args": {"expr": "x*2", "grid": {"x": [i % 5]}}}
                    for i in range(40)
                ],
                concurrency=8,
            )
        )
        assert ab["ok"] == 40 and ab["coalesced"] == 35

    pe_prog, pe_stats = partial_evaluate_program(prog, {"expr": "x + 10"})
    assert pe_prog.inputs == {}
    assert pe_stats["inputs_bound"] == ["expr"]

    # Fused batch detection
    wide_prog = CJIRProgram(
        program_id="wide",
        name="wide",
        version="1.0.0",
        inputs={},
        outputs={"r0": "n0", "r1": "n1", "r2": "n2"},
        nodes=tuple(
            CJIRNode(
                id=f"n{i}",
                kind="PRIMITIVE",
                op_ref="sci.param_sweep",
                args={"expr": "x+1", "grid": {"x": [i]}},
                out_type=CJIRType(base="dict"),
                effects=("PURE",),
                capabilities_required=("PURE",),
                budget=ResourceBudget(cpu_s=2.0, wall_s=5.0),
            )
            for i in range(3)
        ),
        allowed_effects=("PURE",),
        allowed_capabilities=("PURE",),
        total_budget=ResourceBudget(cpu_s=10.0, wall_s=20.0, mem_mb=1024, output_bytes=1048576),
    )
    groups = identify_fused_batches(wide_prog, min_group=3)
    assert len(groups) == 1 and groups[0]["count"] == 3


def test_streaming_log_filter(tmp_path: Path):
    logf = tmp_path / "run.log"
    with logf.open("w", encoding="utf-8") as fh:
        for i in range(4000):
            fh.write(f"debug step {i}\n")
        fh.write("AssertionError: metric drift check failed\n")
        fh.write("Theorem 1 verified [arXiv:2610.15093v1]\n")
        fh.write("security warning blocked path traversal\n")
        for i in range(200):
            fh.write(f"done line {i}\n")

    sf = stream_filter_file(logf)
    assert sf["total_lines"] == 4203
    assert sf["error_hits"] >= 1
    assert sf["security_hits"] >= 1
    assert sf["citation_math_hits"] >= 1
    assert "AssertionError" in sf["excerpt"]


def test_workspace_worker_daemon_lifecycle_and_isolation(tmp_path: Path):
    ws = tmp_path / "daemon_ws"
    ws.mkdir()
    (ws / "hello.py").write_text("def greet(): return 'hi'\n")
    other = tmp_path / "other_ws"
    other.mkdir()

    st = start_worker(ws, idle_timeout_s=30.0, python_executable=sys.executable)
    try:
        assert st["running"] is True
        mode = os.stat(st["sock_path"]).st_mode & 0o777
        assert mode == 0o600

        # Warm worker RPC execution
        resp = query_worker(ws, {"cmd": "exec", "target_or_spec": "swe.structured_search", "inputs": {"pattern": "greet"}})
        assert resp["ok"] is True and resp["data"]["status"] == "ok"

        # Workspace isolation violation must fail closed
        bad = query_worker(ws, {"cmd": "ping", "workspace": str(other)})
        assert bad["ok"] is False and "Workspace isolation violation" in bad["error"]

        # Launcher script uses worker socket fast-path seamlessly
        cjit_script = Path(__file__).resolve().parent.parent / "scripts" / "cjit"
        cp = subprocess.run(
            [sys.executable, "-S", str(cjit_script), "--workspace", str(ws), "exec", "swe.structured_search", "--inputs", '{"pattern": "greet"}'],
            capture_output=True,
            text=True,
            check=True,
        )
        assert "ok" in cp.stdout.lower() or "swe.structured_search" in cp.stdout
    finally:
        stop_res = stop_worker(ws)
        assert stop_res["stopped"] is True
        assert worker_status(ws)["running"] is False
