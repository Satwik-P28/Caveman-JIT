# CAVEMAN JIT PHASE IV: FROZEN EMPIRICAL, LIFECYCLE & LEARNING PROTOCOL

**Status:** FROZEN PRIOR TO PHASE IV BENCHMARK EXECUTION  
**Frozen Phase III Archive Baseline:** `v0.3.0-rc` (`dist/caveman-jit-0.3.0-rc.tar.gz`, SHA-256 `812a2d873c57bddbadac0f59b72218ba98f9c08c3d41d3909aafcbf30add2d40`, reproduced in `evaluation/baseline_phase3/`)  
**Measurement Tagging Mandate:** Every reported number MUST carry an explicit epistemic tag:
- `[M]` Direct OS/hardware/SQLite/tokenizer measurement on executable code in this workspace.
- `[S]` Seeded workload/economic simulation using explicitly stated distributional and cost parameters (zero external API billing).
- `[P]` Live-host evaluation (`codex`, `gemini`, `claude`) marked `PENDING_LIVE_HOST_RUN` when the host binary/subscription runtime is absent locally — NEVER substituted with mock adapters or synthetic model accuracy.

## 1. Non-Regression & Evidence Preservation Rules

1. Freeze and preserve `benchmarks/results/latest.json` (Phase I), `benchmarks/results/phase2_baselines.json` (Phase II), and `evaluation/baseline_phase3/` (`v0.3.0-rc` snapshot) with zero byte modifications.
2. Separate development checks (`tests/`) from frozen Phase IV measurements written strictly to `benchmarks/results/phase4_results.json`.
3. Do not tune routing thresholds, safety margins, or learning curves on held-out evaluation tasks after freezing this protocol.
4. Report unfavorable outcomes (overhead losses, negative transfer, slow stages, pending host gates) alongside positive findings.

## 2. Full Micro-Harness Lifecycle Economics Benchmark (§2)

Measure wall-clock time (p50 / p95 / p99 in ms), CPU time (ms), peak RSS (`resource.getrusage` / `VmHWM`), and SQLite/HMAC overhead across all **10 lifecycle stages** on real `caveman_jit` runtime objects:

| Stage | Operation Under Measurement | Throughput / Latency Metric Reported |
| :--- | :--- | :--- |
| 1. Task Identification | `route_task` (`adaptive`, `cache_aware`, direct/reuse/compile selection) | Decision latency ($\mu$s / ms) |
| 2. Harness Synthesis | `compile_composition` DAG construction + typestate synthesis | **New syntheses / min** (deterministic assembly; separate from LLM generation time) |
| 3. Static Verification | `V0_syntactic` AST check + `V1_typed` CJIR verifier | ms per program |
| 4. Dynamic & Formal Verification | `V2_contract` + `V3_pbt` (`N=25` cases) + `V4_smt` (Z3 linear solver) + HMAC bundle signing | ms per program (with vs without Z3 isolated) |
| 5. Persistent Registration | `CapabilityRegistry` SQLite WAL register + `Tested -> Verified -> Active` | **Verified activations / min** |
| 6. Capability Retrieval | `search()` + `get()` across registry sizes $M \in \{10, 50, 200, 500\}$ | ms + false-match interference rate |
| 7. Harness Execution | `BoundedExecutionEngine.execute_cjir` (cold node vs warm LRU vs in-process loop) | **Primitive ops / s**, **Existing harnesses / s**, **Completed tasks / min** |
| 8. Live Dependency Check | `collect_live_dependencies` (`file:`, `pkg:`, `git_head`) + `evaluate_guards` | ms per activation |
| 9. Invalidation | `invalidate_by_dependency` + guard-triggered `Active -> Invalidated` | ms + state consistency check |
| 10. CEGAR Repair | `cegar_repair` counterexample classification + patch + re-verify + re-promote | ms + bounded retry count |

**Strict Metric Separation Rule:** Never conflate single-node `L0` primitive ops/sec (`sci.param_sweep`), cached `L1` DAG executions/sec, new harness syntheses/min, verified activations/min, and end-to-end user tasks/min. Every benchmark table must separate these five denominators explicitly.

## 3. Procedural Learning & Negative-Transfer Experiment (§5)

Test whether accumulating verified executable harnesses improves net efficiency and preserves correctness across sequential tasks ($N = 80$ tasks, fixed PRNG seed `2026122404`, spanning **5 heterogeneous task families**: `swe_audit`, `config_schema`, `citation_ledger`, `scientific_sweep`, `ast_security_scan`):

- **Phase A (Tasks 1–40, Training / Seen Repository `repo_alpha`):** Initial task compilation, verification, registration, and reuse within `repo_alpha`.
- **Phase B (Tasks 41–60, Unseen Held-Out Repository `repo_beta`):** Evaluates **genuine cross-repository transfer vs output memorization**. Argument-parameterized harnesses referencing generic workspace inputs transfer cleanly; absolute/cached-output mechanisms miss or drift.
- **Phase C (Tasks 61–80, Dependency Drift + Registry Bloat Shock):** Two underlying dependency schemas/files (`schema_cfg.json`, `ledger_contract_v2`, `git_head`) mutate mid-stream AND irrelevant harnesses bloat the registry ($M = 10 \to 50 \to 200 \to 500$) to quantify stale-harness error rate and retrieval interference.

Compare **6 distinct persistent-memory regimes** executing real filesystem/AST/Z3/NumPy workloads (`[M]` runtime latency + `[S]` calibrated token model from real payload lengths):
1. **`M0_no_memory`**: Stateless fresh invocation per task (full baseline inference + full cold execution).
2. **`M1_textual_memory`**: Persistent `EvidenceStore` FTS5 textual summary retrieval (cuts search context slightly, zero executable skip).
3. **`M2_output_cache`**: Exact content-addressed `ContentAddressedNodeCache` memoization (zero inference on identical workspace+args, `0%` generalization to `repo_beta` unseen files).
4. **`M3_fixed_skills`**: Static curated `L0` primitives only (low error, zero multi-step amortized composition).
5. **`M4_unguarded_proc_memory`**: Auto-synthesizes and caches multi-step harnesses **without** dependency guards (`collect_live_dependencies` disabled) — directly exposes **negative transfer / silent stale-result acceptance** after Phase C dependency drift.
6. **`M5_cjit_verified_adaptive`**: Verified `CapabilityRegistry` (`V0`–`V4` HMAC-bound) + live dependency guards + `cegar_repair` + interference-aware retrieval cutoff.

**Learning Endpoints:** Cumulative verified correctness ($\%$), silent stale error rate ($\%$), retrieval + guard latency (ms), net calibrated token savings vs `M0` across Phases A/B/C, and empirical crossover task index $n^*$.

## 4. Live-Host Evaluation Protocol A–E (§3, §4, §8)

Prepared as a standalone turnkey evaluation kit under `evaluation/live_host_kit/`:
- **Prioritized Hosts:** Codex CLI (`codex`), Gemini CLI (`gemini`), plus backward-compatible Claude Code (`claude`).
- **5 Configurations Evaluated on Identical Frozen Fixtures (`evaluation/live_host_kit/fixtures/tasks.json`):**
  - `A`: Vanilla host agent (no Caveman JIT skill, default prompt/tools).
  - `B`: Concise / compression-only instructions (no JIT execution/registry).
  - `C`: Host agent + optimized native CLI tools (`rg`, Python helpers, `jq`) without persistent harness registry.
  - `D`: Caveman JIT Phase II multi-command workflow (baseline comparison reference).
  - `E`: Caveman JIT Phase IV unified `cjit exec` minimal progressive-disclosure skill + warm/cold verified registry.
- **7 Held-Out Representative Task Domains:** (1) repository investigation, (2) debugging & regression repair, (3) Z3 mathematical proof verification, (4) scientific parameter sweeps, (5) literature citation evidence ledger auditing, (6) multi-session cross-file implementation, (7) repeated cross-session workflow (transfer `Claude <-> Codex <-> Gemini` + dependency-drift invalidation).
- **Endpoints:**
  - **Primary Endpoint:** Total inference token cost per correctly completed task ($C_{\text{total}} / \text{Success}$), analyzed separately under flat input+output tokens and KV cache-aware accounting (`cached_input`, `uncached_input`, `output`).
  - **Secondary Endpoints:** End-to-end wall-clock latency (s), verified pass rate ($\%$), retries / repair count, human intervention count, trivial-task unnecessary activation rate ($\%$), and security/sandbox violations ($0$ tolerance).
- **Statistical Rules (Frozen):** Paired two-sided Wilcoxon signed-rank tests with Holm-Bonferroni correction across comparisons, stratified 5,000-resample paired bootstrap $95\%$ CIs, and explicit one-sided non-inferiority requirement ($\text{CI}_{95,\text{low}}(\text{Success}_E - \text{Success}_A) \ge -2.0\%$); nonsignificance is NEVER treated as equivalence. Minimum stopping rule: $\ge 1$ complete run per `(host, config, task_id)` matrix (`35` runs per host; stop immediately on critical security escape).

## 5. Mathematical Audit & Extension Criteria (§6)

Independently verify Phase II–III proofs and extend only where genuine open gaps exist:
1. Establish exact hypotheses, quantifier scope, closed-form/tight inequalities, counterexamples where hypotheses fail (especially correlated verifiers, high dependency hazard, KV cache prefix invalidation, and $O(M)$ registry scan cost), and symbolic verification via SymPy + Z3.
2. Every theorem must explicitly cite its closest primary-source prior work and isolate its strict technical delta rather than relabeling prior theory.
