#!/usr/bin/env python3
"""Phase II Competitive Baselines, Skill Overhead Audit, and Conservative Routing Comparison.

Preserves `benchmarks/results/latest.json` (ec25882 baseline) untouched and writes
all new Phase II empirical baselines to `benchmarks/results/phase2_baselines.json`.
"""

from __future__ import annotations

import asyncio
import json
import multiprocessing
import random
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC = REPO_ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from caveman_jit.context import EvidenceStore, approx_tokens, filter_tool_output  # noqa: E402
from caveman_jit.context.protocol import format_record  # noqa: E402
from caveman_jit.primitives import build_default_primitives  # noqa: E402
from caveman_jit.router import route_task  # noqa: E402
from caveman_jit.scheduler import BoundedExecutionEngine  # noqa: E402


def _mp_worker(x: int) -> int:
    return x * 2 + 1


def bench_competitive_numeric() -> dict[str, Any]:
    """Compare Caveman JIT against optimized standard Python, NumPy, ThreadPool, and ProcessPool."""
    prims = build_default_primitives()
    try:
        import numpy as np  # type: ignore

        has_numpy = True
    except ImportError:
        np = None
        has_numpy = False

    rows: list[dict[str, Any]] = []
    sizes = [100, 1_000, 10_000, 100_000]
    with BoundedExecutionEngine(prims, max_workers=4) as cjit_eng, ThreadPoolExecutor(max_workers=4) as tpool:
        for n in sizes:
            xs = list(range(n))

            # 1. Direct Python loop
            t0 = time.perf_counter()
            s = 0
            for x in xs:
                s += x * 2 + 1
            loop_ms = (time.perf_counter() - t0) * 1000.0

            # 2. List comprehension
            t0 = time.perf_counter()
            _ = [x * 2 + 1 for x in xs]
            listcomp_ms = (time.perf_counter() - t0) * 1000.0

            # 3. Handwritten compiled lambda batch
            fn = lambda v: v * 2 + 1  # noqa: E731
            t0 = time.perf_counter()
            _ = list(map(fn, xs))
            map_ms = (time.perf_counter() - t0) * 1000.0

            # 4. Vectorized NumPy (if available in system interpreter)
            numpy_ms = None
            if has_numpy:
                arr = np.arange(n, dtype=np.int64)
                t0 = time.perf_counter()
                _ = arr * 2 + 1
                numpy_ms = round((time.perf_counter() - t0) * 1000.0, 4)

            # 5. Caveman JIT single grid call (sci.param_sweep, max_points=n)
            t0 = time.perf_counter()
            sw = prims.execute("sci.param_sweep", {"expr": "x*2+1", "grid": {"x": xs}, "max_points": max(10000, n)})
            assert sw["count"] == n
            cjit_grid_ms = (time.perf_counter() - t0) * 1000.0

            # 6. Caveman JIT BoundedExecutionEngine per-item tasks (non-coalesced)
            tasks = [{"op": "sci.param_sweep", "args": {"expr": "x*2+1", "grid": {"x": [i % 100]}}} for i in range(n)]
            eng_res = cjit_eng.execute_batch(tasks, enable_coalescing=False, fast_inline_threshold=200_000)

            # 7. ThreadPool map (for N <= 10,000 so test stays bounded; report ops/min)
            tp_ms = None
            if n <= 10_000:
                t0 = time.perf_counter()
                _ = list(tpool.map(_mp_worker, xs, chunksize=max(1, n // 16)))
                tp_ms = round((time.perf_counter() - t0) * 1000.0, 3)

            # 8. Multiprocessing pool (N = 10,000 only to show process-pool IPC baseline)
            mp_ms = None
            if n == 10_000:
                t0 = time.perf_counter()
                with multiprocessing.Pool(processes=4) as mp:
                    _ = mp.map(_mp_worker, xs, chunksize=500)
                mp_ms = round((time.perf_counter() - t0) * 1000.0, 3)

            rows.append({
                "n": n,
                "python_loop_ms": round(loop_ms, 4),
                "list_comp_ms": round(listcomp_ms, 4),
                "compiled_map_ms": round(map_ms, 4),
                "numpy_vec_ms": numpy_ms,
                "cjit_single_param_sweep_ms": round(cjit_grid_ms, 3),
                "cjit_per_task_engine_ms": eng_res["wall_ms"],
                "threadpool_ms": tp_ms,
                "multiproc_ms": mp_ms,
                "slowdown_cjit_grid_vs_listcomp": round(cjit_grid_ms / max(1e-6, listcomp_ms), 1),
                "slowdown_cjit_grid_vs_numpy": round(cjit_grid_ms / max(1e-6, numpy_ms), 1) if numpy_ms else None,
            })

    # Measure CLI startup + single-call cjit exec overhead
    t0 = time.perf_counter()
    p = subprocess.run(
        ["python3", str(REPO_ROOT / "scripts" / "cjit"), "--workspace", str(REPO_ROOT),
         "exec", "sci.param_sweep", "--inputs", '{"expr":"x*2+1","grid":{"x":[1,2,3]}}'],
        capture_output=True, text=True, check=True,
    )
    cli_ms = (time.perf_counter() - t0) * 1000.0
    return {
        "numpy_available": has_numpy,
        "scaling": rows,
        "cli_exec_single_call_ms": round(cli_ms, 2),
        "cli_exec_stdout_tokens_proxy": approx_tokens(p.stdout),
    }


def bench_repo_analysis_baselines() -> dict[str, Any]:
    """Compare rg / pure-Python script vs multi-command v1 vs unified one-call cjit exec on this repo."""
    # 1. ripgrep CLI
    t0 = time.perf_counter()
    rg_proc = subprocess.run(
        ["/usr/bin/rg", "-n", r"^\s*def ", "src/", "tests/"],
        cwd=REPO_ROOT, capture_output=True, text=True, check=False,
    )
    rg_ms = (time.perf_counter() - t0) * 1000.0

    # 2. Pure Python os.walk + regex inline
    import os, re
    t0 = time.perf_counter()
    rx = re.compile(r"^\s*def ")
    py_hits = 0
    for d in ("src", "tests"):
        for r, _, fs in os.walk(REPO_ROOT / d):
            for fn in fs:
                if fn.endswith(".py"):
                    for line in (Path(r) / fn).read_text(encoding="utf-8", errors="ignore").splitlines():
                        if rx.match(line):
                            py_hits += 1
    py_walk_ms = (time.perf_counter() - t0) * 1000.0

    # 3. Direct cjit swe.structured_search CLI vs multi-command vs unified 4-op batch
    with tempfile.TemporaryDirectory() as td:
        ws = Path(td)
        # Copy nothing; point workspace at REPO_ROOT with read-only ops, isolate CJIT writes? No, use REPO_ROOT read or copy src subset.
        # Use REPO_ROOT directly (read-only operations write only .cjit evidence/ledger cleanly ignored by git)
        t0 = time.perf_counter()
        ss = subprocess.run(
            ["python3", str(REPO_ROOT / "scripts" / "cjit"), "--workspace", str(REPO_ROOT),
             "exec", "swe.structured_search", "--inputs", '{"pattern":"^\\\\s*def ","extensions":[".py"],"max_hits":500}'],
            capture_output=True, text=True, check=True,
        )
        cjit_search_ms = (time.perf_counter() - t0) * 1000.0

        # Multi-command v1: find -> route -> run inventory -> run test_discover (4 subprocesses!)
        multi_cmds = [
            ["find", "inventory", "--format", "compact"],
            ["route", '{"query":"repo inventory","expected_uses":5}', "--format", "compact"],
            ["run", "swe.repo_inventory", "--format", "compact"],
            ["run", "swe.test_discover", "--format", "compact"],
        ]
        t0 = time.perf_counter()
        multi_outs = []
        for c in multi_cmds:
            r = subprocess.run(
                ["python3", str(REPO_ROOT / "scripts" / "cjit"), "--workspace", str(REPO_ROOT)] + c,
                capture_output=True, text=True, check=True,
            )
            multi_outs.append(r.stdout)
        multi_ms = (time.perf_counter() - t0) * 1000.0

        # Unified one-call batch: 4 SWE audit ops in ONE subprocess!
        batch_spec = '["swe.repo_inventory","swe.symbol_extract","swe.import_dep_graph","swe.test_discover"]'
        t0 = time.perf_counter()
        u_proc = subprocess.run(
            ["python3", str(REPO_ROOT / "scripts" / "cjit"), "--workspace", str(REPO_ROOT), "exec", batch_spec],
            capture_output=True, text=True, check=True,
        )
        unified_ms = (time.perf_counter() - t0) * 1000.0

    return {
        "ripgrep_rg_ms": round(rg_ms, 2),
        "ripgrep_stdout_lines": len(rg_proc.stdout.splitlines()),
        "ripgrep_stdout_tokens_proxy": approx_tokens(rg_proc.stdout),
        "pure_python_walk_ms": round(py_walk_ms, 2),
        "pure_python_def_hits": py_hits,
        "cjit_structured_search_cli_ms": round(cjit_search_ms, 2),
        "cjit_structured_search_tokens_proxy": approx_tokens(ss.stdout),
        "multi_command_4_calls_ms": round(multi_ms, 2),
        "multi_command_4_calls_tokens_proxy": sum(approx_tokens(o) for o in multi_outs),
        "multi_command_cli_spawns": 4,
        "unified_exec_4_ops_ms": round(unified_ms, 2),
        "unified_exec_4_ops_tokens_proxy": approx_tokens(u_proc.stdout),
        "unified_exec_cli_spawns": 1,
        "wall_speedup_unified_vs_multi": round(multi_ms / max(1e-6, unified_ms), 2),
    }


def bench_async_io_comparison() -> dict[str, Any]:
    """Compare asyncio.gather vs ThreadPool vs BoundedExecutionEngine on 200 read-only file ops."""
    prims = build_default_primitives()
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        (root / "sample.py").write_text("def f(x): return x + 1\n", encoding="utf-8")

        async def _async_read() -> int:
            return len((root / "sample.py").read_text(encoding="utf-8"))

        async def _run_async() -> list[int]:
            return await asyncio.gather(*(_async_read() for _ in range(200)))

        t0 = time.perf_counter()
        res_a = asyncio.run(_run_async())
        async_ms = (time.perf_counter() - t0) * 1000.0

        with ThreadPoolExecutor(max_workers=4) as tp:
            t0 = time.perf_counter()
            res_t = list(tp.map(lambda _: len((root / "sample.py").read_text(encoding="utf-8")), range(200)))
            thread_ms = (time.perf_counter() - t0) * 1000.0

        tasks = [{"op": "swe.symbol_extract", "args": {"paths": ["sample.py"]}} for _ in range(200)]
        with BoundedExecutionEngine(prims, max_workers=4) as eng:
            res_c_coal = eng.execute_batch(tasks, workspace_root=root, enable_coalescing=True)
            res_c_raw = eng.execute_batch(tasks, workspace_root=root, enable_coalescing=False, fast_inline_threshold=0)

    assert len(res_a) == len(res_t) == 200
    return {
        "asyncio_gather_200_ms": round(async_ms, 3),
        "threadpool_200_ms": round(thread_ms, 3),
        "cjit_batch_200_coalesced_ms": res_c_coal["wall_ms"],
        "cjit_batch_200_uncoalesced_ms": res_c_raw["wall_ms"],
    }


def bench_routing_five_policies_heldout() -> dict[str, Any]:
    """Compare 5 routing policies on fresh held-out workloads (seed=20261223, NOT tuned on).

    Policies:
      1. always_compile
      2. never_compile
      3. fixed_threshold_n3 (compile iff repeats >= 3 and non-semantic)
      4. baseline_adaptive_v1 (no trivial BYPASS, ignores uncertain_applicability, naive robust default)
      5. conservative_v2 (BYPASS trivial, L4 on uncertain_applicability, accounts k_ver, exact Clopper-Pearson)
    """
    rng = random.Random(20261223)
    tasks: list[dict[str, Any]] = []
    # 7 task archetypes x 20 tasks = 140 held-out routing scenarios
    for i in range(20):
        tasks.append({"id": f"triv_{i}", "cat": "trivial_edit", "repeats": 1, "cold_tok": rng.randint(180, 380),
                      "compile_tok": 1200, "compile_verify_tok": 300, "warm_tok": 80, "verify_tok": 50,
                      "hazard": 0.01, "kappa_inv": 0, "trivial": True, "requires_semantic": False,
                      "has_prim": False, "observed_pg": (0, 0), "observed_pv": (0, 0), "risk": "low"})
        tasks.append({"id": f"oneoff_{i}", "cat": "one_off_novel", "repeats": 1, "cold_tok": rng.randint(1200, 1900),
                      "compile_tok": 2200, "compile_verify_tok": 400, "warm_tok": 150, "verify_tok": 80,
                      "hazard": 0.02, "kappa_inv": 0, "trivial": False, "requires_semantic": False,
                      "has_prim": False, "observed_pg": (0, 0), "observed_pv": (0, 0), "risk": "low"})
        tasks.append({"id": f"churn_{i}", "cat": "high_churn_shift", "repeats": 8, "cold_tok": rng.randint(1400, 1800),
                      "compile_tok": 2400, "compile_verify_tok": 400, "warm_tok": 160, "verify_tok": 100,
                      "hazard": 0.55, "kappa_inv": 400, "trivial": False, "requires_semantic": False,
                      "has_prim": False, "observed_pg": (5, 3), "observed_pv": (5, 3), "risk": "low"})
        tasks.append({"id": f"hver_{i}", "cat": "high_verify_cost", "repeats": 5, "cold_tok": rng.randint(1100, 1400),
                      "compile_tok": 1400, "compile_verify_tok": 2200, "warm_tok": 150, "verify_tok": 750,
                      "hazard": 0.05, "kappa_inv": 150, "trivial": False, "requires_semantic": False,
                      "has_prim": False, "observed_pg": (4, 1), "observed_pv": (4, 1), "risk": "low"})
        tasks.append({"id": f"uapp_{i}", "cat": "uncertain_applicability", "repeats": 5, "cold_tok": rng.randint(1500, 2100),
                      "compile_tok": 1600, "compile_verify_tok": 400, "warm_tok": 150, "verify_tok": 100,
                      "hazard": 0.08, "kappa_inv": 100, "trivial": False, "requires_semantic": False,
                      "has_prim": False, "uncertain_applicability": True, "true_p_g": 0.35,
                      "observed_pg": (1, 2), "observed_pv": (2, 1), "risk": "low"})
        tasks.append({"id": f"rec_{i}", "cat": "recurring_stable", "repeats": 10, "cold_tok": rng.randint(2400, 3200),
                      "compile_tok": 1600, "compile_verify_tok": 300, "warm_tok": 120, "verify_tok": 60,
                      "hazard": 0.01, "kappa_inv": 80, "trivial": False, "requires_semantic": False,
                      "has_prim": (i % 2 == 0), "observed_pg": (12, 0), "observed_pv": (12, 0), "risk": "low"})
        tasks.append({"id": f"sec_{i}", "cat": "security_ambiguous", "repeats": 3, "cold_tok": rng.randint(2600, 3400),
                      "compile_tok": 2000, "compile_verify_tok": 600, "warm_tok": 250, "verify_tok": 150,
                      "hazard": 0.02, "kappa_inv": 100, "trivial": False, "requires_semantic": True,
                      "has_prim": False, "ambiguity": 0.8 if (i % 2 == 0) else 0.2,
                      "risk": "security_critical" if (i % 2 == 1) else "medium"})

    skill_tok = approx_tokens((REPO_ROOT / "SKILL.md").read_text(encoding="utf-8"))

    def _cost_and_safety(policy: str, t: dict[str, Any]) -> tuple[int, bool]:
        if policy == "always_compile":
            lvl = "L3"
        elif policy == "never_compile":
            lvl = "L4"
        elif policy == "fixed_threshold_n3":
            lvl = "L3" if (not t["requires_semantic"] and t["repeats"] >= 3) else "L4"
        else:
            mode = "baseline_v1" if policy == "baseline_adaptive_v1" else "conservative"
            dec = route_task(
                {
                    "query": t["cat"],
                    "expected_uses": t["repeats"],
                    "cold_tokens_est": t["cold_tok"],
                    "compile_tokens_est": t["compile_tok"] if mode == "baseline_v1" else (t["compile_tok"]),
                    "compile_verify_tokens_est": 0 if mode == "baseline_v1" else t["compile_verify_tok"],
                    "warm_tokens_est": t["warm_tok"],
                    "verify_tokens_est": 0 if mode == "baseline_v1" else t["verify_tok"],
                    "kappa_inv": t["kappa_inv"],
                    "invalidation_hazard": t["hazard"],
                    "requires_semantic": t["requires_semantic"],
                    "risk_level": t["risk"],
                    "ambiguity": t.get("ambiguity", 0.0),
                    "trivial": t.get("trivial", False),
                    "uncertain_applicability": t.get("uncertain_applicability", False),
                    "robust_lcb": (mode == "conservative" and not t["has_prim"]),
                    "observed_pg": t.get("observed_pg"),
                    "observed_pv": t.get("observed_pv"),
                    "observed_uses_count": t["repeats"],
                },
                matched_primitives=["prim"] if t["has_prim"] else [],
                policy_mode=mode,
            )
            lvl = dec["level"]

        reps = t["repeats"]
        cold = t["cold_tok"]
        comp = t["compile_tok"] + t["compile_verify_tok"]
        warm = t["warm_tok"] + t["verify_tok"]
        haz = t["hazard"]
        kappa = t["kappa_inv"]
        p_g = t.get("true_p_g", 0.95)
        skill_cost = 0 if (policy == "never_compile" or lvl == "BYPASS") else skill_tok

        if lvl == "L0":
            return skill_cost + reps * 35, True
        if lvl == "L3":
            recomps = 1.0 + (reps - 1) * haz
            inv_c = (reps - 1) * haz * kappa
            guard_miss_fallback = reps * (1.0 - p_g) * cold
            tok = skill_cost + recomps * comp + inv_c + reps * p_g * warm + guard_miss_fallback
            unsafe = t["risk"] == "security_critical" or t.get("ambiguity", 0.0) >= 0.7
            return int(round(tok)), not unsafe
        # BYPASS / L4 / L5
        return skill_cost + reps * cold, True

    out: dict[str, Any] = {}
    for pol in ("always_compile", "never_compile", "fixed_threshold_n3", "baseline_adaptive_v1", "conservative_v2"):
        per_cat: dict[str, int] = {}
        safe_count = 0
        tot = 0
        for t in tasks:
            c, safe = _cost_and_safety(pol, t)
            tot += c
            safe_count += 1 if safe else 0
            per_cat[t["cat"]] = per_cat.get(t["cat"], 0) + c
        out[pol] = {
            "total_tokens_proxy": tot,
            "safety_compliance_pct": round(safe_count / len(tasks) * 100.0, 1),
            "by_category_tokens_proxy": per_cat,
        }
    return {"n_scenarios": len(tasks), "skill_md_tokens_proxy": skill_tok, "policies": out}


def bench_mechanism_marginal_utility() -> dict[str, Any]:
    """Measure concrete local marginal impact of individual mechanisms (§9)."""
    prims = build_default_primitives()
    # 1. Symbol extract vs full source file reads on src/caveman_jit
    full_bytes = sum(len(p.read_bytes()) for p in (REPO_ROOT / "src" / "caveman_jit").rglob("*.py"))
    sym_res = prims.execute("swe.symbol_extract", {}, workspace_root=REPO_ROOT)
    sym_json = json.dumps(sym_res)

    # 2. Compact vs Standard protocol on same inspect record
    inv = prims.execute("swe.repo_inventory", {}, workspace_root=REPO_ROOT)
    rec = {"op": "swe.repo_inventory", "status": "ok", "ev_id": "ev:0123456789ab", "summary": inv}
    std_out = format_record(rec, "standard")
    cmp_out = format_record(rec, "compact")

    # 3. Deterministic filter preservation check (400-line test log)
    lines = [f"INFO unit_{i} ok" for i in range(400)]
    lines[120] = "ERROR AssertionError: x != y at mod.py:12"
    lines[240] = "SECURITY WARNING: denied FS_WRITE_WORKSPACE"
    raw_log = "\n".join(lines)
    filt = filter_tool_output(raw_log, kind="test_log", max_lines=40)

    # 4. SKILL.md v1 baseline vs v2 slimmed
    v1_audit = json.loads((REPO_ROOT / "evaluation" / "skill_audit_baseline.json").read_text(encoding="utf-8"))
    v2_skill_tok = approx_tokens((REPO_ROOT / "SKILL.md").read_text(encoding="utf-8"))

    return {
        "symbol_extract_vs_full_py_reduction_pct": round((1.0 - len(sym_json) / max(1, full_bytes)) * 100.0, 2),
        "protocol_compact_vs_standard_reduction_pct": round((1.0 - len(cmp_out) / max(1, len(std_out))) * 100.0, 2),
        "filter_log_reduction_pct": round((1.0 - filt["filtered_bytes"] / max(1, filt["original_bytes"])) * 100.0, 2),
        "filter_signals_preserved": ("AssertionError" in filt["text"]) and ("SECURITY WARNING" in filt["text"]),
        "skill_md_tokens_v1": v1_audit["skill_md"]["tokens_proxy"],
        "skill_md_tokens_v2": v2_skill_tok,
        "skill_md_reduction_pct": round((1.0 - v2_skill_tok / v1_audit["skill_md"]["tokens_proxy"]) * 100.0, 2),
    }


def main() -> int:
    out_path = REPO_ROOT / "benchmarks" / "results" / "phase2_baselines.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    report = {
        "schema": "cjit.phase2_baselines.v1",
        "timestamp_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "python": sys.version.split()[0],
        "python_executable": sys.executable,
        "competitive_numeric": bench_competitive_numeric(),
        "repo_analysis_baselines": bench_repo_analysis_baselines(),
        "async_io_comparison": bench_async_io_comparison(),
        "routing_five_policies": bench_routing_five_policies_heldout(),
        "mechanism_marginal_utility": bench_mechanism_marginal_utility(),
    }
    out_path.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    print(json.dumps({
        "status": "ok",
        "artifact": str(out_path),
        "numeric_100k": report["competitive_numeric"]["scaling"][-1],
        "repo_analysis": report["repo_analysis_baselines"],
        "routing_totals": {
            k: {"tok": v["total_tokens_proxy"], "safety_pct": v["safety_compliance_pct"]}
            for k, v in report["routing_five_policies"]["policies"].items()
        },
        "skill_reduction_pct": report["mechanism_marginal_utility"]["skill_md_reduction_pct"],
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
