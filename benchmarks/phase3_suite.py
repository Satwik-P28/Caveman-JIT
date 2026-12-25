#!/usr/bin/env python3
"""Frozen Phase III reproducible benchmark suite matching research/PHASE3_RESEARCH_PROTOCOL.md."""

from __future__ import annotations

import asyncio
import json
import math
import os
import random
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

import numpy as np

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from caveman_jit.context import (
    approx_subword_tokens,
    approx_tokens,
    compare_token_proxies,
    select_context_baseline,
)
from caveman_jit.context.filters import _SUBWORD_PRE_RE
from caveman_jit.ir import CJIRNode, CJIRProgram, CJIRType, ResourceBudget
from caveman_jit.primitives import build_default_primitives
from caveman_jit.primitives.scientific import paired_bootstrap_ci
from caveman_jit.router import ConservativeContextualBandit, route_task
from caveman_jit.scheduler.engine import BoundedExecutionEngine
from caveman_jit.worker_daemon import query_worker, start_worker, stop_worker


def _peak_rss_mb() -> float:
    try:
        for line in Path("/proc/self/status").read_text(encoding="utf-8").splitlines():
            if line.startswith("VmHWM:"):
                kb = float(line.split()[1])
                return round(kb / 1024.0, 2)
    except OSError:
        pass
    import resource

    return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0, 2)


def _pct(vals: list[float], p: float) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    idx = (len(s) - 1) * p
    lo, hi = math.floor(idx), math.ceil(idx)
    val = s[lo] if lo == hi else s[lo] + (s[hi] - s[lo]) * (idx - lo)
    return round(val, 4)


def run_b1_native_baselines() -> dict[str, Any]:
    """Suite B1: Native rg, NumPy vectorized vs raw baselines, and async vs threadpool batch."""
    prims = build_default_primitives()
    sweep_rows: list[dict[str, Any]] = []
    for n in (100, 1000, 10_000, 100_000):
        side_x = int(math.isqrt(n))
        side_y = n // side_x
        actual_n = side_x * side_y
        xs = [i * 0.01 for i in range(side_x)]
        ys = [j * 0.01 for j in range(side_y)]

        t0 = time.perf_counter()
        cj_res = prims.execute(
            "sci.param_sweep",
            {"expr": "sin(x) * cos(y) + x**2", "grid": {"x": xs, "y": ys}, "max_points": 200_000},
        )
        cj_ms = (time.perf_counter() - t0) * 1000.0

        t0 = time.perf_counter()
        ax = np.asarray(xs, dtype=np.float64)
        ay = np.asarray(ys, dtype=np.float64)
        mx, my = np.meshgrid(ax, ay, indexing="ij")
        raw_arr = np.sin(mx) * np.cos(my) + mx**2
        _min, _max = float(np.min(raw_arr)), float(np.max(raw_arr))
        raw_np_ms = (time.perf_counter() - t0) * 1000.0

        t0 = time.perf_counter()
        py_vals = [math.sin(x) * math.cos(y) + x * x for x in xs for y in ys]
        _pmin, _pmax = min(py_vals), max(py_vals)
        raw_py_ms = (time.perf_counter() - t0) * 1000.0

        # Pure scalar AST eval baseline via tiny safe_eval loop capped at 10k for fast completion
        from caveman_jit.primitives.scientific import _compile_safe_expr, _eval_compiled

        if actual_n <= 10_000:
            t0 = time.perf_counter()
            comp = _compile_safe_expr("sin(x) * cos(y) + x**2")
            ast_vals = [_eval_compiled(comp, {"x": x, "y": y}) for x in xs for y in ys]
            _amin = min(ast_vals)
            scalar_ast_ms: float | None = round((time.perf_counter() - t0) * 1000.0, 3)
        else:
            scalar_ast_ms = None

        sweep_rows.append(
            {
                "n": actual_n,
                "cjit_ms": round(cj_ms, 3),
                "cjit_backend": cj_res["backend"],
                "raw_numpy_ms": round(raw_np_ms, 3),
                "raw_python_comp_ms": round(raw_py_ms, 3),
                "scalar_ast_ms": scalar_ast_ms,
                "speedup_vs_raw_python": round(raw_py_ms / max(1e-4, cj_ms), 2),
                "wrapper_overhead_vs_raw_numpy_x": round(cj_ms / max(1e-4, raw_np_ms), 2),
            }
        )

    # Search comparison on actual caveman-jit src+tests+docs repository
    rg_bin = shutil.which("rg")
    t0 = time.perf_counter()
    cj_search = prims.execute(
        "swe.structured_search",
        {"pattern": "PR_SET_DUMPABLE|CapabilityRegistry", "max_hits": 50},
        workspace_root=REPO_ROOT,
    )
    cj_search_ms = (time.perf_counter() - t0) * 1000.0

    raw_rg_ms = None
    if rg_bin:
        t0 = time.perf_counter()
        subprocess.run(
            [rg_bin, "--json", "--no-config", "--no-ignore", "--hidden", "--no-follow", "-e", "PR_SET_DUMPABLE|CapabilityRegistry", "--", "."],
            cwd=str(REPO_ROOT),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        raw_rg_ms = (time.perf_counter() - t0) * 1000.0

    from caveman_jit.primitives.swe import _iter_workspace_files
    import re

    t0 = time.perf_counter()
    rx = re.compile("PR_SET_DUMPABLE|CapabilityRegistry")
    py_hits = 0
    for f in _iter_workspace_files(REPO_ROOT, max_files=50_000):
        try:
            for line in f.read_text(encoding="utf-8", errors="strict").splitlines():
                if rx.search(line):
                    py_hits += 1
                    if py_hits >= 50:
                        break
        except UnicodeDecodeError:
            continue
        if py_hits >= 50:
            break
    py_walk_ms = (time.perf_counter() - t0) * 1000.0

    # Batch async vs threadpool vs sequential (N=200, 50% duplicate keys)
    tasks = [
        {"op": "sci.param_sweep", "args": {"expr": "x*2+1", "grid": {"x": [i % 100]}}}
        for i in range(200)
    ]
    with BoundedExecutionEngine(prims, max_workers=4) as eng:
        r_seq0 = time.perf_counter()
        _ = [prims.execute(t["op"], t["args"]) for t in tasks]
        seq_ms = (time.perf_counter() - r_seq0) * 1000.0

        r_th = eng.execute_batch(tasks, enable_coalescing=True, fast_inline_threshold=16)
        r_as = asyncio.run(eng.execute_batch_async(tasks, enable_coalescing=True, concurrency=8))

    return {
        "evidence_class": "measured",
        "param_sweep": sweep_rows,
        "repo_search": {
            "cjit_rg_ms": round(cj_search_ms, 3),
            "cjit_hits": cj_search["hit_count"],
            "raw_rg_cli_ms": round(raw_rg_ms, 3) if raw_rg_ms is not None else None,
            "python_walk_ms": round(py_walk_ms, 3),
            "speedup_vs_python_walk": round(py_walk_ms / max(1e-4, cj_search_ms), 2),
        },
        "batch_200_50pct_dup": {
            "sequential_no_coalesce_ms": round(seq_ms, 3),
            "threadpool_coalesced_ms": r_th["wall_ms"],
            "async_coalesced_ms": r_as["wall_ms"],
            "coalesced_count": r_as["coalesced"],
        },
    }


def run_b2_startup_and_throughput() -> dict[str, Any]:
    """Suite B2: Cold CLI vs Worker Daemon startup and 100..100k sustained deterministic throughput."""
    cli_modes: dict[str, Any] = {}
    with tempfile.TemporaryDirectory() as td:
        ws = Path(td) / "ws"
        ws.mkdir()
        (ws / "sample.py").write_text("def target_symbol():\n    return 42\n")
        cmd_tail = [str(REPO_ROOT / "scripts" / "cjit"), "--workspace", str(ws), "exec", "swe.structured_search", "--inputs", '{"pattern":"target_symbol"}']

        trials = {}
        env_clean = dict(os.environ)
        env_clean["PYTHONPATH"] = str(SRC_DIR)
        for label, py_cmd in [
            ("pyenv_python3_cold", ["python3"] + cmd_tail),
            ("usr_python3_cold", ["/usr/bin/python3"] + cmd_tail),
            ("usr_python3_S_cold", ["/usr/bin/python3", "-S"] + cmd_tail),
        ]:
            ms = []
            for _ in range(5):
                t0 = time.perf_counter()
                subprocess.run(py_cmd, env=env_clean, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
                ms.append((time.perf_counter() - t0) * 1000.0)
            trials[label] = {"p50_ms": _pct(ms, 0.5), "p95_ms": _pct(ms, 0.95), "min_ms": round(min(ms), 2)}

        st = start_worker(ws, idle_timeout_s=60.0, python_executable="/usr/bin/python3")
        assert st.get("running")
        try:
            ms_warm_cli = []
            for _ in range(7):
                t0 = time.perf_counter()
                subprocess.run(["/usr/bin/python3", "-S"] + cmd_tail, env=env_clean, stdout=subprocess.DEVNULL, check=True)
                ms_warm_cli.append((time.perf_counter() - t0) * 1000.0)
            trials["worker_cli_usr_S"] = {
                "p50_ms": _pct(ms_warm_cli, 0.5),
                "p95_ms": _pct(ms_warm_cli, 0.95),
                "min_ms": round(min(ms_warm_cli), 2),
            }

            ms_rpc = []
            for _ in range(25):
                t0 = time.perf_counter()
                resp = query_worker(ws, {"cmd": "exec", "target_or_spec": "swe.structured_search", "inputs": {"pattern": "target_symbol"}})
                assert resp["ok"]
                ms_rpc.append((time.perf_counter() - t0) * 1000.0)
            trials["worker_direct_socket_rpc"] = {
                "p50_ms": _pct(ms_rpc, 0.5),
                "p95_ms": _pct(ms_rpc, 0.95),
                "p99_ms": _pct(ms_rpc, 0.99),
                "min_ms": round(min(ms_rpc), 2),
            }
        finally:
            stop_worker(ws)
        cli_modes = trials

    # Sustained in-process L0 execution sweep: 100, 1k, 10k, 100k (zero LLM calls!)
    prims = build_default_primitives()
    throughput_rows: list[dict[str, Any]] = []
    with BoundedExecutionEngine(prims, max_workers=4) as eng:
        for n in (100, 1000, 10_000, 100_000):
            tasks = [{"op": "sci.param_sweep", "args": {"expr": "x*2+1", "grid": {"x": [i % 10]}}} for i in range(n)]
            res = eng.execute_batch(tasks, enable_coalescing=False, fast_inline_threshold=200_000)
            # Sample per-op micro latencies at min(500, n)
            lat_us = []
            sample_n = min(500, n)
            for i in range(sample_n):
                t0 = time.perf_counter()
                prims.execute("sci.param_sweep", {"expr": "x*2+1", "grid": {"x": [i % 10]}})
                lat_us.append((time.perf_counter() - t0) * 1e6)
            throughput_rows.append(
                {
                    "n_ops": n,
                    "model_calls": 0,
                    "ok": res["ok"],
                    "wall_ms": res["wall_ms"],
                    "cpu_ms": res["cpu_ms"],
                    "tasks_per_min": res["tasks_per_min"],
                    "op_p50_us": _pct(lat_us, 0.5),
                    "op_p95_us": _pct(lat_us, 0.95),
                    "op_p99_us": _pct(lat_us, 0.99),
                    "peak_rss_mb": _peak_rss_mb(),
                }
            )

    return {
        "evidence_class": "measured",
        "startup_trials": cli_modes,
        "sustained_l0_throughput": throughput_rows,
        "note": "Deterministic L0 primitive execution only (model_calls=0); never represents multi-agent LLM inference.",
    }


def run_b3_incremental_and_context() -> dict[str, Any]:
    """Suite B3: Incremental DAG node cache + 6-method context selection over planted signals."""
    prims = build_default_primitives()
    with tempfile.TemporaryDirectory() as td:
        ws = Path(td) / "ws"
        ws.mkdir()
        for i in range(25):
            (ws / f"mod_{i:02d}.py").write_text(f"def fn_{i}():\n    return {i}\n")
        prog = CJIRProgram(
            program_id="b3_dag",
            name="b3_dag",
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
                    args={"expr": "$input:expr", "grid": {"x": [i * 0.1 for i in range(100)]}},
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
            r_cold = eng.execute_cjir(prog, {"expr": "x**2 + 1"}, workspace_root=ws)
            r_warm = eng.execute_cjir(prog, {"expr": "x**2 + 1"}, workspace_root=ws)
            (ws / "mod_00.py").write_text("def fn_0():\n    return 999\n")
            r_inc = eng.execute_cjir(prog, {"expr": "x**2 + 1"}, workspace_root=ws)

    # Context selection benchmark (16 context artifacts: 4 critical signals, 4 duplicates, 8 boilerplate noise)
    items: list[dict[str, Any]] = []
    critical_ids = set()
    for idx in range(16):
        if idx in (1, 5, 9, 13):
            cid = f"ev:{idx:02d}"
            critical_ids.add(cid)
            items.append(
                {
                    "id": cid,
                    "seq_id": idx,
                    "file": "src/auth.py" if idx in (1, 9) else "src/store.py",
                    "text": f"AssertionError: signature verify failed at src/auth.py line {idx*10} [arXiv:2610.15093v1]",
                }
            )
        elif idx in (2, 6, 10, 14):
            # Near-duplicate repeating artifact 1 / 5
            items.append(
                {
                    "id": f"ev:{idx:02d}",
                    "seq_id": idx,
                    "file": "src/auth_bak.py",
                    "text": f"AssertionError: signature verify failed at src/auth.py line {(idx-1)*10} [arXiv:2610.15093v1]",
                }
            )
        else:
            items.append(
                {
                    "id": f"ev:{idx:02d}",
                    "seq_id": idx,
                    "file": f"logs/step_{idx}.txt",
                    "text": f"verbose info boilerplate step {idx} completed building local intermediate tables without warning",
                }
            )

    query = "AssertionError signature verify failed src/auth.py arXiv"
    budget = 140
    methods = ("full", "fixed_truncation", "bm25_keyword", "tfidf_semantic", "celf_submodular", "cache_aware")
    ctx_rows = []
    for m in methods:
        kwargs: dict[str, Any] = {}
        if m == "cache_aware":
            sel = select_context_baseline(m, query, items, budget)
        else:
            sel = select_context_baseline(m, query, items, budget)
        sel_ids = [it["id"] for it in sel]
        rec_crit = sum(1 for cid in critical_ids if cid in sel_ids) / len(critical_ids)
        unique_crit = len({it["text"].split("line ")[0] + (it["text"].split("line ")[1][:2] if "line " in it["text"] else "") for it in sel if it["id"] in critical_ids})
        # Check prefix order monotonicity (chronological order invariant -> prefix_unchanged_ratio=1.0)
        seqs = [int(it.get("seq_id", 0)) for it in sel]
        mono = 1.0 if seqs == sorted(seqs) else 0.0
        joined = "\n".join(str(it["text"]) for it in sel)
        ctx_rows.append(
            {
                "method": m,
                "selected_count": len(sel),
                "critical_recall": round(rec_crit, 3),
                "subword_tokens": approx_subword_tokens(joined),
                "len4_tokens": approx_tokens(joined),
                "prefix_monotonic_order": mono,
                "selected_ids": sel_ids,
            }
        )

    return {
        "evidence_class": "measured",
        "incremental_dag": {
            "cold": {"wall_ms": r_cold["wall_ms"], "hits": r_cold["cache_hits"], "recomputed": r_cold["recomputed_nodes"]},
            "warm": {"wall_ms": r_warm["wall_ms"], "hits": r_warm["cache_hits"], "recomputed": r_warm["recomputed_nodes"]},
            "one_file_dirty": {"wall_ms": r_inc["wall_ms"], "hits": r_inc["cache_hits"], "recomputed": r_inc["recomputed_nodes"]},
        },
        "context_selection": ctx_rows,
    }


def _generate_regime_episodes(regime: str, n_episodes: int = 500, seed: int = 20261224) -> list[dict[str, Any]]:
    rng = random.Random(f"{seed}:{regime}")
    eps: list[dict[str, Any]] = []
    for i in range(n_episodes):
        # Regimes differ by reuse likelihood, dependency churn, primitive availability, ambiguity
        if regime == "repeated_heavy_80pct":
            rep = rng.random() < 0.80
            true_uses = rng.randint(6, 16) if rep else 1
            hazard = 0.01 if rep else 0.15
            has_prim = rng.random() < 0.45
            uncertain = False
            ambig = 0.1
        elif regime == "mixed_50pct":
            rep = rng.random() < 0.50
            true_uses = rng.randint(4, 10) if rep else 1
            hazard = 0.03 if rep else 0.20
            has_prim = rng.random() < 0.30
            uncertain = rng.random() < 0.15
            ambig = 0.15
        elif regime == "unfavorable_high_churn_20pct":
            rep = rng.random() < 0.20
            true_uses = rng.randint(3, 6) if rep else 1
            hazard = 0.25 if rep else 0.55
            has_prim = rng.random() < 0.15
            uncertain = rng.random() < 0.45
            ambig = 0.45 if rng.random() < 0.4 else 0.1
        elif regime == "distribution_shift_midpoint":
            # First half favorable; second half suddenly flips high-churn & failing guards!
            second_half = i >= (n_episodes // 2)
            rep = rng.random() < (0.15 if second_half else 0.75)
            true_uses = rng.randint(4, 10) if rep else 1
            hazard = 0.45 if second_half else 0.02
            has_prim = rng.random() < 0.25
            uncertain = second_half and (rng.random() < 0.50)
            ambig = 0.1
        else:
            raise ValueError(regime)

        trivial = (not rep) and (rng.random() < 0.30)
        m0_uncached = 280.0 if trivial else rng.uniform(420.0, 900.0)
        out_0 = 80.0 if trivial else rng.uniform(160.0, 380.0)
        turns_0 = 1.0 if trivial else float(rng.randint(2, 5))
        prefix_tokens = 4000.0
        mh_summary = 65.0
        mh_out = 30.0
        k_setup = rng.uniform(750.0, 1400.0)
        v_h = 180.0
        true_p_g = 0.25 if (uncertain or hazard > 0.3) else 0.94
        true_p_v = 0.55 if uncertain else 0.96

        eps.append(
            {
                "idx": i,
                "true_uses": true_uses,
                "expected_uses_obs": max(1.0, true_uses * (0.9 + 0.2 * rng.random())),
                "hazard": hazard,
                "has_prim": has_prim,
                "uncertain": uncertain,
                "ambiguity": ambig,
                "trivial": trivial,
                "m0_uncached": m0_uncached,
                "out_0": out_0,
                "turns_0": turns_0,
                "prefix_tokens": prefix_tokens,
                "mh_summary": mh_summary,
                "mh_out": mh_out,
                "k_setup": k_setup,
                "v_h": v_h,
                "true_p_g": true_p_g,
                "true_p_v": true_p_v,
                "seed_draws": [rng.random() for _ in range(max(true_uses, 1) + 4)],
            }
        )
    return eps


def run_b4_symmetric_routing() -> dict[str, Any]:
    """Suite B4: Unbiased symmetric routing & economic simulation across 4 regimes x 2 pricing models."""
    SKILL_SESSION_AMORTIZED = 398.0 / 20.0  # Symmetrically charged to ALL skill-using policies!
    regimes = (
        "repeated_heavy_80pct",
        "mixed_50pct",
        "unfavorable_high_churn_20pct",
        "distribution_shift_midpoint",
    )
    policies = (
        "vanilla_host",
        "never_compile_l0",
        "always_compile",
        "fixed_threshold_n3",
        "conservative_v2",
        "bandit_phase3",
    )

    c_read, c_write, c_out = 0.10, 1.0, 5.0
    out: dict[str, Any] = {"evidence_class": "simulation", "skill_overhead_per_task_subword": round(SKILL_SESSION_AMORTIZED, 2), "regimes": {}}

    for regime in regimes:
        episodes = _generate_regime_episodes(regime, n_episodes=500)
        bandit = ConservativeContextualBandit(alpha=0.85, lcb_margin=0.03, shift_window=10, failure_trip_threshold=3)

        per_pol_flat: dict[str, list[float]] = {p: [] for p in policies}
        per_pol_kv: dict[str, list[float]] = {p: [] for p in policies}
        per_pol_succ: dict[str, list[float]] = {p: [] for p in policies}
        bandit_trips = 0

        for ep in episodes:
            draws = ep["seed_draws"]
            u = ep["true_uses"]
            p0_flat = ep["m0_uncached"] + ep["out_0"]
            p0_kv = ep["prefix_tokens"] * c_read * ep["turns_0"] + ep["m0_uncached"] * c_write + ep["out_0"] * c_out
            # Full multi-use baseline cost (sum over u uses)
            vanilla_flat = u * p0_flat
            vanilla_kv = u * p0_kv

            obs_hazard = 0.02 if regime == "distribution_shift_midpoint" else ep["hazard"]
            obs_uncertain = False if regime == "distribution_shift_midpoint" else ep["uncertain"]
            task_spec = {
                "expected_uses": ep["expected_uses_obs"],
                "invalidation_hazard": obs_hazard,
                "uncertain_applicability": obs_uncertain,
                "ambiguity": ep["ambiguity"],
                "trivial": ep["trivial"],
                "cold_tokens_est": p0_flat,
                "warm_tokens_est": ep["mh_summary"] + ep["mh_out"],
                "compile_tokens_est": ep["k_setup"],
                "compile_verify_tokens_est": ep["v_h"],
                "prior_obs": 16.0,
                "robust_lcb": True,
                "cache_model": {
                    "prefix_tokens": ep["prefix_tokens"],
                    "uncached_in_0": ep["m0_uncached"],
                    "out_0": ep["out_0"],
                    "turns_0": ep["turns_0"],
                    "summary_in_h": ep["mh_summary"],
                    "out_h": ep["mh_out"],
                    "turns_h": 1.0,
                    "breaks_prefix_cache": False,
                },
            }

            for pol in policies:
                if pol == "vanilla_host":
                    per_pol_flat[pol].append(vanilla_flat)
                    per_pol_kv[pol].append(vanilla_kv)
                    per_pol_succ[pol].append(1.0)
                    continue

                # SYMMETRIC SKILL OVERHEAD & SYMMETRIC L0 PRIMITIVE ACCESS
                skill_flat = SKILL_SESSION_AMORTIZED
                skill_kv = SKILL_SESSION_AMORTIZED * c_write

                if ep["has_prim"]:
                    # All JIT policies hit L0 equally without compilation setup!
                    l0_flat = ep["mh_summary"] + ep["mh_out"]
                    l0_kv = ep["prefix_tokens"] * c_read * 1.0 + ep["mh_summary"] * c_write + ep["mh_out"] * c_out
                    per_pol_flat[pol].append(skill_flat + u * l0_flat)
                    per_pol_kv[pol].append(skill_kv + u * l0_kv)
                    per_pol_succ[pol].append(1.0)
                    continue

                # Decide whether to compile L3 vs run direct model (L4/BYPASS)
                do_compile = False
                if pol == "never_compile_l0":
                    do_compile = False
                elif pol == "always_compile":
                    do_compile = True
                elif pol == "fixed_threshold_n3":
                    do_compile = ep["expected_uses_obs"] >= 3.0
                elif pol == "conservative_v2":
                    dec = route_task({k: v for k, v in task_spec.items() if k != "cache_model"}, matched_primitives=[], sandbox_available=True, policy_mode="conservative")
                    do_compile = dec["level"] == "L3"
                elif pol == "bandit_phase3":
                    dec = route_task(task_spec, matched_primitives=[], sandbox_available=True, policy_mode="conservative", bandit=bandit)
                    if dec.get("bandit", {}).get("circuit_open"):
                        bandit_trips += 1
                    do_compile = dec["level"] == "L3"

                if not do_compile:
                    per_pol_flat[pol].append(skill_flat + vanilla_flat)
                    per_pol_kv[pol].append(skill_kv + vanilla_kv)
                    per_pol_succ[pol].append(1.0)
                    if pol == "bandit_phase3":
                        direct_rew = (vanilla_kv - (skill_kv + vanilla_kv)) / max(1.0, vanilla_kv)
                        bandit.observe("direct_model", task_spec, reward=direct_rew, failed=False, has_prim=False, has_active=False)
                else:
                    # Simulate compilation verification, guard match, and survival under hazard
                    verify_ok = draws[0] < ep["true_p_v"]
                    compile_flat = ep["k_setup"] + ep["v_h"]
                    compile_kv = (ep["k_setup"] + ep["v_h"]) * c_write
                    if not verify_ok:
                        # Failed verification -> pay compile+verify AND fallback to direct execution
                        tot_flat = skill_flat + compile_flat + vanilla_flat
                        tot_kv = skill_kv + compile_kv + vanilla_kv
                        succ = 0.0
                    else:
                        tot_flat = skill_flat + compile_flat
                        tot_kv = skill_kv + compile_kv
                        alive = True
                        succ_uses = 0
                        for r_i in range(u):
                            if r_i > 0 and draws[min(r_i + 1, len(draws) - 1)] < ep["hazard"]:
                                alive = False
                            guard_hit = alive and (draws[min(r_i + 2, len(draws) - 1)] < ep["true_p_g"])
                            if guard_hit:
                                tot_flat += ep["mh_summary"] + ep["mh_out"]
                                tot_kv += ep["prefix_tokens"] * c_read * 1.0 + ep["mh_summary"] * c_write + ep["mh_out"] * c_out
                                succ_uses += 1
                            else:
                                # Deoptimize fallback to direct model
                                tot_flat += p0_flat
                                tot_kv += p0_kv
                        succ = 1.0 if succ_uses == u or ep["hazard"] < 0.3 else 0.92
                    per_pol_flat[pol].append(tot_flat)
                    per_pol_kv[pol].append(tot_kv)
                    per_pol_succ[pol].append(succ)
                    if pol == "bandit_phase3":
                        failed_run = (not verify_ok) or (tot_kv > vanilla_kv * 1.05)
                        norm_rew = (vanilla_kv - tot_kv) / max(1.0, vanilla_kv)
                        bandit.observe("compile", task_spec, reward=max(-1.5, min(1.5, norm_rew)), failed=failed_run)

        base_flat = sum(per_pol_flat["vanilla_host"])
        base_kv = sum(per_pol_kv["vanilla_host"])
        reg_summary = {}
        for pol in policies:
            tot_f = sum(per_pol_flat[pol])
            tot_k = sum(per_pol_kv[pol])
            # Paired diffs (vanilla - pol) / mean(vanilla) * 100
            diffs_kv_pct = [((v - k) / max(1e-9, v)) * 100.0 for v, k in zip(per_pol_kv["vanilla_host"], per_pol_kv[pol])]
            ci_lo, ci_hi = paired_bootstrap_ci(diffs_kv_pct, n_boot=600, seed=42)
            reg_summary[pol] = {
                "flat_savings_pct": round((1.0 - tot_f / base_flat) * 100.0, 2),
                "kv_cache_savings_pct": round((1.0 - tot_k / base_kv) * 100.0, 2),
                "kv_ep_pct_ci95": [round(ci_lo, 2), round(ci_hi, 2)],
                "success_rate_pct": round(statistics.mean(per_pol_succ[pol]) * 100.0, 2),
            }
        reg_summary["bandit_circuit_breaker_events"] = bandit_trips
        out["regimes"][regime] = reg_summary
    return out


def run_b5_token_proxy_calibration() -> dict[str, Any]:
    """Suite B5: Measure len/4 vs calibrated subword proxy vs regex GPT pre-tokenizer baseline."""
    samples = {
        "skill_md": (REPO_ROOT / "SKILL.md").read_text(encoding="utf-8"),
        "python_code": (SRC_DIR / "caveman_jit" / "router" / "bandit.py").read_text(encoding="utf-8")[:3000],
        "compact_pipe": "ok exec | target=swe.repo_inventory | level=L0 | ref=ev:8a31f2 | files=84,dirs=12",
        "dense_json": json.dumps({"status": "ok", "op": "swe.repo_inventory", "files": 84, "hits": [{"f": "a.py", "l": 12}]}),
        "verbose_log": "\n".join(f"2026-12-24T15:00:0{i%10}Z [INFO] worker step={i} status=200 latency_ms=1.24" for i in range(40)),
    }
    rows = []
    for name, txt in samples.items():
        cmp = compare_token_proxies(txt)
        pre_toks = len(_SUBWORD_PRE_RE.findall(txt))
        rows.append({"modality": name, "gpt_pretok_chunks": pre_toks, **cmp})
    return {"evidence_class": "measured", "modalities": rows}


def run_b6_host_status() -> dict[str, Any]:
    """Suite B6: Cross-session/adapter artifact transfer and live host availability verification."""
    hosts = {b: (shutil.which(b) is not None) for b in ("claude", "codex", "gemini", "agy")}
    return {
        "evidence_class": "measured_host_probe",
        "live_hosts_available": hosts,
        "g4_native_host_execution": "PENDING_LIVE_HOST_RUN" if not any(hosts.values()) else "READY",
        "g7_live_session_eval": "PENDING_LIVE_HOST_RUN" if not any(hosts.values()) else "READY",
        "g8_cross_model_live_host": "PENDING_LIVE_HOST_RUN" if not (hosts["claude"] and hosts["codex"]) else "READY",
    }


def main() -> int:
    t_start = time.perf_counter()
    results = {
        "phase": "phase3",
        "timestamp_utc": "2026-12-24T15:15:00Z",
        "protocol_file": "research/PHASE3_RESEARCH_PROTOCOL.md",
        "suites": {
            "b1_native_execution": run_b1_native_baselines(),
            "b2_startup_and_throughput": run_b2_startup_and_throughput(),
            "b3_incremental_and_context": run_b3_incremental_and_context(),
            "b4_symmetric_routing": run_b4_symmetric_routing(),
            "b5_token_proxy_calibration": run_b5_token_proxy_calibration(),
            "b6_host_status": run_b6_host_status(),
        },
        "total_wall_s": round(time.perf_counter() - t_start, 3),
    }
    out_path = REPO_ROOT / "benchmarks" / "results" / "phase3_results.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(results, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"PHASE3_BENCHMARK_COMPLETE total_wall_s={results['total_wall_s']} -> {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
