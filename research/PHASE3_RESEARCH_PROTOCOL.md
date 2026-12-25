# CAVEMAN JIT PHASE III: FROZEN EXPERIMENTAL & BENCHMARK PROTOCOL

**Status:** FROZEN PRIOR TO DATA COLLECTION  
**Baseline Commit:** `ec25882d92c55a5067b610c5b7d56e1ca4c59fb3` (+ verified Phase II & Phase III patches)  
**Measurement Rule:** Distinguish (M) live measured deterministic timings/counts, (S) explicit workload simulations, and (P) pending live host agent runs (`PENDING_LIVE_HOST_RUN`). Zero simulated host runs may be labeled as native Claude/Codex/Gemini sessions.

## 1. Research Hypotheses & Pre-Registered Targets (§8)

- **H3.1 (Native Execution Parity & Wrapper Overhead):** Wrapping native `ripgrep` (`rg`) and vectorized NumPy eliminates multi-second Python AST bottlenecks on large repositories and $N \le 100{,}000$ sweeps while preserving path isolation and domain bounds (`backend` ratio vs raw native CLI/NumPy reported directly, including losses).
- **H3.2 (Startup & Worker Daemon Amortization):** Direct `/usr/bin/python3 -S` + same-UID Unix-socket persistent worker cuts CLI turn latency substantially relative to Phase II `pyenv` cold invocations (~510 ms) and sustains $\ge 10{,}000$ verified deterministic L0/L1 ops/min in-process (`LLM calls = 0`).
- **H3.3 (Symmetric Fair Routing & Regret Control):** Under symmetric L0 primitive availability and equal baseline skill-load overhead across all compilation policies (`always_compile`, `fixed_n3`, `conservative_v2`, `bandit_phase3`), `bandit_phase3` + `conservative_v2` strictly outperform `always_compile` on unfavorable/high-churn/distribution-shift mixes and stay non-inferior on repeated workloads under **both** flat pricing and **cache-aware KV pricing** (`c_read=0.10, c_write=1.0, c_out=5.0`).
- **H3.4 (KV-Stable Context Preservation):** `select_context_cache_aware` matches or beats baselines on critical evidence recall while eliminating duplicate noise and preserving append-only KV prefix invariance across consecutive turns (`prefix_unchanged_ratio == 1.0`).
- **H3.5 (Release Targets Assessment):** Test honestly against §8 targets: $\ge 30\%$ token cost reduction on repeated deterministic workflows, $\ge 15\%$ reduction across mixed workloads (reporting both flat and cache-aware regimes), non-inferiority on task success ($\Delta_{\text{succ}} \ge -2.0\%$), zero critical security defects, and reproducible installation/packaging.

## 2. Frozen Baseline Parity & Symmetry Fixes (Phase II Remediation)

Phase II's routing simulation (`benchmarks/phase2_baselines.py`) had two documented methodological biases that are **fixed symmetrically** here:
1. All active agent configurations wearing the skill pay equal catalog/activation overhead unless explicitly flagged as `A. Vanilla Unmodified Host`; `BYPASS` removes runtime compilation overhead (`K_setup = 0`) cleanly without artificially erasing shared skill discovery tokens (`S_skill = 398` subword tokens amortizing across a session).
2. All harness compilation policies share equal access to existing verified `L0` primitives (`has_prim`) and verified `L1` harnesses; policies differ strictly in their admission (`compile` vs `direct_model`), shift detection, and cache-aware threshold logic.

## 3. Experimental Suites & Sample Sizes

1. **Suite B1 (Native & Competitive Execution):** `N in {100, 1000, 10000, 100000}` parameter sweeps (`cjit` NumPy vs raw NumPy vs raw Python comprehension vs scalar AST); repository structured search across a real multi-hundred-file codebase (`cjit rg` vs raw `rg` CLI vs Python walk); async vs threadpool batch coalescing ($N=200$, $50\%$ duplicate args).
2. **Suite B2 (Startup & Worker Throughput):** Paired `N=5` CLI latency trials comparing `pyenv`, `/usr/bin/python3`, `/usr/bin/python3 -S`, warm worker CLI (`scripts/cjit`), and direct Unix-socket RPC; sustained in-process L0 throughput sweep (`100`, `1,000`, `10,000`, `100,000`) reporting cold/warm ms, p50/p95/p99 tail latency, tasks/min, and peak RSS (`VmHWM`).
3. **Suite B3 (Incremental DAG & Cache-Aware Context):** 3-phase multi-node DAG (`cold -> warm -> 1-file mutation`); 20-turn trace context benchmark comparing 6 selectors (`full`, `fixed_truncation`, `bm25_keyword`, `tfidf_semantic`, `celf_submodular`, `cache_aware`) over critical signal recall (errors, citations, security warnings), dedup compression, KV prefix preservation, and calibrated subword tokens.
4. **Suite B4 (Symmetric Routing & Unfavorable Sensitivity Matrix — Fixed Seed 20261224):** 4 synthetic workload regimes x 500 episodes each (`repeated_heavy_80pct`, `mixed_50pct`, `unfavorable_high_churn_20pct`, `distribution_shift_midpoint`) evaluated under **both** Flat Token Cost and Cache-Aware KV Cost (`c_read=0.10, c_write=1.0, c_out=5.0`, prefix=4,000). Report paired bootstrap 95% CIs over per-episode normalized cost and success rate.
5. **Suite B5 (Token Proxy Calibration):** Cross-modality comparison of `len/4` (`approx_tokens`), `approx_subword_tokens`, and GPT-style `_SUBWORD_PRE_RE` subword baseline across `SKILL.md`, Python source, compact status pipe, dense JSON, and verbose test logs.
6. **Suite B6 (Cross-Session & Live-Host Matrix A–E):** Execute real cross-adapter (`claude-code -> codex -> gemini-cli`) SQLite/FS verification if host binaries exist; when `claude`/`codex`/`gemini` CLIs are `MISSING`, mark live-model rows explicitly `PENDING_LIVE_HOST_RUN`.

## 4. Stopping Rules & Integrity Guarantees

- Never tune simulator thresholds on test outputs after collection.
- Preserve `benchmarks/results/latest.json` (Phase I) and `benchmarks/results/phase2_baselines.json` (Phase II) unmodified (`git diff` zero bytes).
- Write frozen Phase III outputs exclusively to `benchmarks/results/phase3_results.json`.
