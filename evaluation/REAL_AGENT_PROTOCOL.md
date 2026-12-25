# Frozen Real-Agent Evaluation Protocol (Claude Code & OpenAI Codex)

> **Status:** `FROZEN_PROTOCOL` — Ready for local execution by user on machines with live `claude` and `codex` CLIs.
> Live host measurements must **never** be substituted with synthetic proxies (`tier1`/`tier2` remain clearly separated).

## 1. Configurations Evaluated (Paired Within Each Host: Claude Code & Codex)

| Config | Description | Expected Registry State |
|---|---|---|
| **A** | Vanilla host agent (`claude` / `codex` with zero extra skills) | None |
| **B** | Host agent + Caveman-style output compression only | None |
| **C** | Host agent + curated engineering skills (TDD/verification prose only) | None |
| **D** | Host agent + Caveman JIT (cold start, empty project + shared registries) | Cold |
| **E** | Host agent + Caveman JIT + warm verified registry (`Active` project/shared harnesses) | Warm |

## 2. Starting-State & Pairing Rules
- Each `(Host, Config, Workload)` run starts from a **fresh git worktree** pinned to identical commit SHA, clean temporary `CJIT_HOME` (except E inheriting D's verified shared/project registries), identical model version, identical permissions/sandbox settings, and hard wall/step limits.
- Record **actual host token telemetry** (`input_tokens`, `output_tokens`, `cache_read_tokens`, `cache_creation_tokens`) parsed from Claude Code JSONL transcripts or Codex CLI session logs via [`score_host_session.py`](score_host_session.py). Where a host build omits cached/reasoning breakdown, record observable proxies separately and flag `telemetry_incomplete=true`.
- Task correctness is graded strictly by **independent deterministic acceptance tests** (NOT simulated accuracy).

## 3. Representative 12-Workload Matrix

| # | Workload | Type | Cold vs Warm Goal |
|---:|---|---|---|
| W01 | Repository-wide code audit (`AST + dep cycles + LOC`) | Deterministic heavy | Compare multi-tool calls vs 1-call `cjit exec` batch |
| W02 | Regression investigation (failing commit + impact tests) | Mixed det + semantic | Compare `swe.change_impact` + traceback slicing vs full reads |
| W03 | Internal Python dependency cycle analysis | Deterministic graph | Compare AST Tarjan SCC primitive vs manual inspection |
| W04 | Repeated test suite execution across 4 incremental fixes | Recurring loop | Measure log filtering + evidence offload + warm cache |
| W05 | Large-scale evidence extraction (2,000-line noisy build/test log) | Context heavy | Measure precision/recall of critical error extraction without re-reads |
| W06 | Mathematical counterexample search + algebraic invariant check | Scientific/formal | Compare Z3/AST counterexample search vs model mental math |
| W07 | Scientific parameter sweep + bootstrap CI / Wilcoxon comparison | Scientific compute | Compare vectorized primitive vs manual Python script synthesis |
| W08 | Multi-file feature implementation + unit tests | Mixed dev | Verify real coding flow and zero interference regression |
| W09 | Novel architectural design & threat-model critique | Semantic / L5 | Verify L5 routing without inappropriate compilation overhead |
| W10 | Trivial single-turn typo/docstring edit | Unfavorable (bypass test) | Verify `BYPASS` rule prevents activation/CLI tax |
| W11 | Previously unseen repository (`repo_b`) using shared warm harness | Cross-repo reuse | Verify E warm discovery and zero synthesis tax on unseen repo |
| W12 | Repeated workflow under changed inputs + schema/dep drift | Specialization + deopt | Verify guard miss/live dependency invalidation recovers safely |

## 4. Bidirectional Cross-Model Transfer Experiment (Clause <-> Codex)
1. **Session 1 (Claude Code on `repo_a`):** Prompt Claude Code (`Config D`) to audit `repo_a` (file inventory + symbol extraction + complexity check) repeatedly across 3 sub-tasks, verify via `V2_contract`+, and promote the verified parameterized harness to `~/.cjit/shared_registry.sqlite` (`--scope shared --activate`). End Claude Code session.
2. **Session 2 (OpenAI Codex on unseen `repo_b`):** Start fresh Codex session (`$caveman-jit`). Ask Codex to audit `repo_b` with the same capability (`Config E`). Verify Codex:
   - Discovers the shared harness (`cjit find` / `cjit exec`),
   - Checks applicability guards and live dependencies on `repo_b`,
   - Executes with zero new compilation inference and passes independent acceptance check.
3. **Dependency Invalidation Check:** Modify a guarded file or bump dependency key (`cjit invalidate --dep-key schema --new-fingerprint v2 --scope shared` or mutate guarded `repo` state); confirm Codex detects `deoptimized` / `Invalidated` and escalates safely instead of running stale code.
4. **Reverse Direction (Codex -> Claude Code):** Repeat steps 1–3 creating a `sci.exact_stats` / dataset validation harness in Codex first (`Config D`), closing Codex, and executing on unseen CSV inputs in a fresh Claude Code session (`Config E`), followed by dependency invalidation.
