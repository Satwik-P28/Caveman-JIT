# Experimental Results (`benchmarks/results/latest.json`, schema `cjit.benchmark.v2`)

> **Epistemic Transparency Notice:** Zero paid LLM APIs were invoked. **Tier 1** numbers are directly measured on this Linux VM (Ubuntu 24.04, Python 3.12.3, `bubblewrap 0.9.0`, `Z3 4.8.12`). **Tier 2** numbers are frozen trace-proxy evaluations (`dev=24`, `val=24`, `held_out=48`, seed `20261222`) using actual measured `SKILL.md` length (`1,069` proxy tokens) and literature-grounded parameters — **not** live billed Anthropic/OpenAI API trials.

## 1. Tier 1 — Direct OS-Measured High-Throughput Scaling

Workload: lightweight verified `sci.param_sweep` primitives (NOT complete LLM reasoning tasks).

| Tasks ($N$) | Verified OK | Failed | Wall (ms) | CPU (ms) | Throughput (ops/min) | Avg Latency (μs) | Peak RSS (MB) |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 100 | 100 | 0 | 4.87 | 4.87 | 1,233,125.7 | 48.66 | 18.73 |
| 1,000 | 1,000 | 0 | 34.04 | 34.05 | 1,762,405.4 | 34.04 | 19.86 |
| 10,000 | 10,000 | 0 | 330.87 | 328.86 | 1,813,428.4 | 33.09 | 31.11 |
| 100,000 | 100,000 | 0 | 3,566.12 | 3,509.92 | 1,682,500.1 | 35.66 | 144.19 |
| 10,000 (coalesced, 9,900 hits) | 10,000 | 0 | 76.51 | 76.50 | 7,841,654.2 | 7.65 | 145.06 |

- **Latency percentiles (1,000 individual calls):** `p50 = 27.61 μs`, `p95 = 58.37 μs`, `p99 = 145.30 μs`.
- **In-process vs per-task subprocess spawn (20 ops):** `0.8584 ms` in-process vs `3,877.8 ms` subprocess (**4,517.6x speedup**).

## 2. Tier 1 — Cross-Model Capability Transfer & Context Engineering

| Check | Measured Result |
|---|---|
| Claude Code compiled → promoted → Codex executed on unseen `repo_b` | `PASS` (0 warm model calls; in-process SQLite shared registry check) |
| Codex compiled → Claude Code executed | `PASS` (0 warm model calls) |
| Dependency change (`schema: v1 -> v2`) auto-invalidation | `PASS` (`Active -> Invalidated`) |
| Deterministic output filter byte reduction (400-line log) | **94.09%** |
| Critical-signal preservation (`TypeError`, `$N^*`, `arXiv:2611.10022`, `SECURITY WARNING`) | **4/4 (100%)** |
| SQLite FTS5 evidence search hit | `PASS` |

### Context Selection Comparison (Budget = 40 proxy tokens)
| Method | Tokens Proxy | Term Recall | Selected |
|---|---:|---:|---:|
| `full` (unbudgeted) | 154 | 1.00 | 6 |
| `tfidf_semantic` | 34 | **0.80** | 2 |
| `celf_submodular` | 34 | 0.60 | 2 |
| `bm25_keyword` | 39 | 0.20 | 2 |
| `deterministic_structured` | 39 | 0.20 | 2 |
| `fixed_truncation` | 39 | 0.20 | 2 |
| `simulated_summary` | 23 | 0.20 | 1 |

### E-Graph vs Linear DAG Optimization Timing
| Expression | E-Graph (ms) | Linear Pass (ms) | Overhead Factor |
|---|---:|---:|---:|
| Simple (`map(f, map(g, xs))`) | 0.1331 | 0.0070 | 19.0x slower |
| Deep (nested `map`/`filter`/`add`/`mul`) | 0.1962 | 0.0101 | 19.4x slower |

## 3. Tier 2 — Frozen Split Summaries (Trace-Proxy Simulation)

| Split | Tasks ($N$) | `A` Vanilla | `F` Compile-Always | `H` Caveman JIT | `H` vs `A` (%) |
|---|---:|---:|---:|---:|---:|
| `dev` | 24 | 391,294 | 124,298 | 127,722 | **-67.36%** |
| `val` | 24 | 384,362 | 123,803 | 122,735 | **-68.07%** |
| `held_out` | 48 | 778,437 | 248,239 | 251,018 | **-67.75%** |

## 4. Tier 2 — Held-Out Systems A–J (`n=48`, Paired 10,000-Sample Bootstrap)

Measured `SKILL.md` overhead: `1,069` proxy tokens (`len/4`). Noninferiority test is **one-sided** at $\alpha = 0.05$ (`acc_diff_ci90` lower bound vs `one_sided_noninferiority_margin = -0.02`); Wilcoxon $p$ values are two-sided with exact tie-variance correction.

| System | Total Tokens Proxy | Token Δ vs A (%) | Mean Accuracy (Proxy) | Verified Tasks / 1M Tok | Wilcoxon `p_two_sided` | One-Sided Noninf ($\alpha=0.05$) |
|---|---:|---:|---:|---:|---:|:---:|
| `A_vanilla_frontier` | 778,437 | 0.00% | 0.8500 | 52.41 | baseline | baseline |
| `B_frontier_caveman` | 673,350 | -13.50% | 0.8500 | 60.59 | `1.631e-09` | Yes |
| `C_conventional_multi_agent` | 1,128,731 | **+45.00%** | 0.8400 | 35.72 | `1.631e-09` | Yes |
| `D_curated_skills` | 802,437 | +3.08% | 0.8900 | 53.24 | `4.262e-12` | Yes |
| `E_context_engineering` | 588,381 | -24.42% | 0.8500 | 69.34 | `1.631e-09` | Yes |
| `F_compile_always_no_router` | 248,239 | -68.11% | 0.8538 | 165.08 | `6.712e-06` | Yes* |
| `G_adaptive_routing_only` | 269,293 | -65.41% | 0.8775 | 156.41 | `1.964e-04` | Yes |
| `H_full_caveman_jit` | 251,018 | **-67.75%** | **0.8888** | **169.95** | `1.631e-09` | Yes |
| `I_handwritten_automation` | 124,155 | -84.05% | 0.9000 | 347.95 | `1.734e-06` | Yes |
| `J_fixed_cheap_model` | 350,294 | -55.00% | 0.7100 | 97.29 | `1.631e-09` | **No** |

*\*Note: `F` appears slightly lower in raw tokens than `H` (`248,239` vs `251,018`) solely because `F` unsafely skips mandatory L5 independent review on `security_sensitive` and `adversarial_guard_fail` tasks. `H` achieves higher verified accuracy (`0.8888` vs `0.8538`) and higher verified tasks / 1M tokens (`169.95` vs `165.08`).*

### Per-Host Conditions (Each Compared Against Its Own Host Vanilla Baseline)

| Condition | Baseline | Total Tokens Proxy | Token Δ vs Host (%) | Mean Accuracy (Proxy) | Verified Tasks / 1M Tok | `p_two_sided` |
|---|---|---:|---:|---:|---:|---:|
| `claude_vanilla` | — | 778,437 | 0.00% | 0.8500 | 52.41 | — |
| `claude_caveman` | `claude_vanilla` | 673,350 | -13.50% | 0.8500 | 60.59 | `1.631e-09` |
| `claude_code_jit` | `claude_vanilla` | 253,088 | **-67.49%** | 0.8888 | 168.56 | `1.631e-09` |
| `codex_vanilla` | — | 778,437 | 0.00% | 0.8500 | 52.41 | — |
| `codex_caveman` | `codex_vanilla` | 673,350 | -13.50% | 0.8500 | 60.59 | `1.631e-09` |
| `codex_jit` | `codex_vanilla` | 248,144 | **-68.12%** | 0.8888 | 171.92 | `1.631e-09` |

### Category Breakdown (Held-Out: `H` vs `A` vs `F`)

| Category | `H` Level(s) | `A` Vanilla | `F` Compile-Always | `H` Caveman JIT | `F` vs `A` | `H` vs `A` |
|---|---:|---:|---:|---:|---:|---:|
| `recurring_det` | `L0` | 166,180 | 19,276 | 8,514 | -88.40% | **-94.88%** |
| `verbose_context_heavy` | `L0` | 257,904 | 13,914 | 7,674 | -94.60% | **-97.02%** |
| `unseen_repo_composition` | `L2` | 97,480 | 8,873 | 14,514 | -90.90% | -85.11% |
| `high_churn_shift` | `L4` (rejected compile) | 84,368 | **114,366** | 64,810 | **+35.56% worse** | **-23.18%** |
| `one_off_novel` | `L4` (rejected compile) | 12,187 | **19,565** | 9,951 | **+60.54% worse** | -18.35% |
| `adversarial_guard_fail` | `L5` | 57,260 | 20,520* | 51,937 | -64.16%* | -9.30% |
| `ambiguous_semantic` | `L5` | 38,990 | 33,975 | 35,587 | -12.86% | -8.73% |
| `security_sensitive` | `L5` | 64,068 | 17,750* | 58,031 | -72.30%* | -9.42% |

### Single-Factor Ablations (`H_full_caveman_jit` = `251,018` proxy tokens)

| Component Removed / Replaced | Tokens Without Component | Tokens Saved by Component | Status |
|---|---:|---:|---|
| `theorem2_hazard_gate` | 306,988 | **+55,970** | `measured_keep` |
| `l0_primitives` | 280,848 | **+29,830** | `measured_keep` |
| `deterministic_output_filter` | 277,991 | **+26,973** | `measured_keep` |
| `caveman_output_protocol` | 265,014 | **+13,996** | `measured_keep` |
| `l2_composition` | 251,791 | +773 | `measured_keep` |
| `adaptive_routing_vs_compile_always` | 248,239 | -2,779 *(unsafe skip of L5)* | `measured_keep` |
| `fts5_evidence_offload` / `typed_cjir_ir` / `trace_specialization` / `harness_reuse` / `guard_validation_deopt` / `layered_verification_v0_v4` | — | Tier 1 invariant | `measured_keep_tier1` |
| `celf_submodular_selection` | — | Lower recall than TF-IDF on 6-chunk test | `keep_optional` |
| `egraph_equality_saturation` | — | ~19x slower than linear fusion | `opt_in_only` |

## 5. Hypothesis Verdict Summary (`HYPOTHESES.md`)
- **H1 (Recurring savings):** Supported in Tier 2 proxy (`-94.88%` recurring; `-67.75%` overall vs `A`). Live API rerun remains future work.
- **H2 (One-off non-regression):** In v2, the real router rejects compilation on `one_off_novel` (`L4`, avoiding `F`'s `+60.54%` blowup) and shows `-18.35%` under simulated output compression + context filtering; however, **`SKILL.md` adds a fixed `1,069`-token load cost**, which remains net-negative on trivial single-turn prose edits with no verbose tool output. See [`NEGATIVE_RESULTS.md`](NEGATIVE_RESULTS.md).
- **H3 (Hazard ceiling):** Supported (`-23.18%` for `H` vs `+35.56%` worse for compile-always `F` on `high_churn_shift`, `L4` selected by real router).
- **H4 (Context preservation):** Supported in Tier 1 (`94.09%` reduction, `4/4` critical signals preserved).
- **H5 (Cross-model portability):** Supported in Tier 1 (in-process Claude↔Codex + cross-repo + invalidation).
- **H6 (High throughput):** Supported in Tier 1 (`1.68M` lightweight verified ops/min at `N=100,000`; `4,517.6x` faster than subprocess spawn).
- **H7 (E-graph crossover):** Confirmed negative for simple pipelines (`19.0–19.4x` slower than linear fusion) → kept opt-in.
- **H8 (Skill admission):** Supported by automated tests (admits helpful, evicts harmful, quarantines injected).
