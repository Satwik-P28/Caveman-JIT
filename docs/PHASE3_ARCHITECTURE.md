# Caveman JIT Phase III Architecture (`v0.3.0-rc`)

```text
Host Agents (Claude Code ~/.claude | OpenAI Codex ~/.agents | Gemini CLI ~/.gemini & .agents)
        │  progressive disclosure (`SKILL.md`: 305 len/4, 398 subword -> references/*.md)
        ▼
┌────────────────────────────────────────────────────────────────────────────┐
│ Thin Fast-Path Client (`scripts/cjit` + `/usr/bin/python3 -S`)             │
│   └─ stdlib-only `AF_UNIX` IPC to live worker -> ~84 ms CLI / ~13 ms RPC    │
└───────┬────────────────────────────────────────────────────────────┬───────┘
        │ (or direct local lazy-import fallback)                     │
        ▼                                                            ▼
┌────────────────────────────────────────────────────────┐ ┌─────────────────┐
│ Workspace-Scoped Persistent Worker (`worker_daemon.py`)│ │ Context & KV    │
│ • `SO_PEERCRED` same-UID verify + `0o600` socket       │ │ • `approx_      │
│ • Immutable workspace confinement + idle TTL auto-exit │ │   subword_tokens│
│ • Hot `PrimitiveLibrary`, pool & `ContentAddressedCache`│ │ • Streaming log │
└───────┬────────────────────────────────────────────────┘ │   O(1)-mem ext. │
        │                                                  │ • `cache_aware` │
        ▼                                                  │   KV-tail order │
┌────────────────────────────────────────────────────────┐ └─────────────────┘
│ Cache-Aware Router + Conservative Contextual Bandit    │
│ • Unified 6 actions (`direct_model`, `native_tool`,    │
│   `harness_reuse`, `compose`, `compile`, `escalate`)   │
│ • `evaluate_cache_aware_economics` (c_read vs c_write) │
│ • Ridge LCB safety gate + shift circuit breaker        │
└───────┬────────────────────────────────────────────────┘
        │
        ▼
┌────────────────────────────────────────────────────────────────────────────┐
│ Native-Accelerated Execution & Incremental DAG Compiler                    │
│ • `swe.structured_search` -> bounded `/usr/bin/rg --json` + Python guard   │
│ • `sci.param_sweep` -> safe vectorized NumPy C grid (`N>=16`) + AST checks │
│ • `graph_opt.py` -> constant prop, CSE, DCE, partial eval, batch fusion    │
│ • `BoundedExecutionEngine` -> `ContentAddressedNodeCache` (FS mtime keyed) │
│   + bounded `asyncio` batch concurrency + work-pool fallback               │
└───────┬────────────────────────────┬───────────────────────────────────────┘
        ▼                            ▼
┌──────────────────────┐   ┌─────────────────────────────────────────────────┐
│ Two-Stage `bwrap`    │   │ Hardened Registry & Evidence Store (SQLite)     │
│ • `PR_SET_DUMPABLE=0`│   │ • `closing()` connections + BUSY timeout+WAL    │
│ • Host-only pipe FD  │   │ • Anti-replay `program_content_hash` + `digest` │
│ • No env/ptrace leak │   │ • Live >2k dep scan & immediate invalidation    │
└──────────────────────┘   └─────────────────────────────────────────────────┘
```

## Key Phase III Upgrades

1. **Native Tool Orchestration Without Bypassing Guards (`swe.py`, `scientific.py`):**
   - [`structured_search`](../src/caveman_jit/primitives/swe.py) orchestrates bounded `rg --json --no-config --no-ignore --hidden --no-follow` when `/usr/bin/rg` is present, placing positive extension globs ahead of negative ignore globs and validating every returned path with `SafePathResolver` + directory exclusion checks (`_IGNORE_DIRS`), seamlessly falling back to Python `_iter_workspace_files` (up to `50,000` files) on unsupported PCRE patterns.
   - [`param_sweep`](../src/caveman_jit/primitives/scientific.py) evaluates safe pure arithmetic ASTs over vectorized 1D NumPy arrays when `grid` points $\ge 16$, preserving scalar overflow, exponent (`|r| <= 100`), bit-magnitude (`<= 1024`), and `errstate(divide='raise', over='raise', invalid='raise')` safety guarantees while deferring preview dict allocation solely to the returned `[:200]` slice.

2. **Incremental Content-Addressed DAG & Async Batching (`graph_opt.py`, `scheduler/engine.py`):**
   - [`graph_opt.py`](../src/caveman_jit/optimization/graph_opt.py) adds [`partial_evaluate_program`](../src/caveman_jit/optimization/graph_opt.py) (specializing static `$input:` values then chaining constant prop + CSE + DCE) and [`identify_fused_batches`](../src/caveman_jit/optimization/graph_opt.py).
   - [`BoundedExecutionEngine`](../src/caveman_jit/scheduler/engine.py) maintains a thread-safe LRU [`ContentAddressedNodeCache`](../src/caveman_jit/scheduler/engine.py) keying `PURE` nodes on `(op_ref, canonical_args)` and `FS_READ` nodes additionally on live file/workspace `os.scandir` `(mtime_ns, size, inode)` digests, enabling dirty-only incremental recomputation alongside bounded `asyncio` execution (`execute_batch_async`).

3. **Workspace-Scoped Persistent Worker & Thin Client (`worker_daemon.py`, `scripts/cjit`):**
   - Eliminates `~320 ms` `pyenv` shim tax via direct `/usr/bin/python3 -S` CLI shims and eliminates `~200 ms` module/SQLite bootstrap when a single-workspace same-UID daemon is active via `cjit worker start`. Untrusted `SANDBOX_EXEC` code NEVER executes inside the worker process—it continues delegating to fail-closed `SandboxedExecutor` (`bwrap` + `PR_SET_DUMPABLE=0`).

4. **Cache-Aware Economics, Conservative Bandit, & KV-Stable Context (`router/`, `context/`):**
   - [`evaluate_cache_aware_economics`](../src/caveman_jit/router/policy.py) models `TurnCost`/`CAPC` asymmetric prompt-cache economics (`c_read` prefix reads vs `c_write` writes vs `c_out` outputs + cache-break penalties).
   - [`ConservativeContextualBandit`](../src/caveman_jit/router/bandit.py) enforces risk/capability masks, full-rank warmup (`8` features), Lower Confidence Bound gating against safe baseline, and a failure-window distribution-shift circuit breaker.
   - [`select_context_cache_aware`](../src/caveman_jit/context/selection.py) combines numeric-preserving deduplication (`>=0.95` similarity with identical numeric/line literals), dependency boosting, [`approx_subword_tokens`](../src/caveman_jit/context/filters.py) costing, and chronological prefix-stable tail ordering alongside [`stream_filter_file`](../src/caveman_jit/context/streaming.py).

5. **Three-Host Skill Packaging & Determinism (`SKILL.md`, `install/`):**
   - [`SKILL.md`](../SKILL.md) shrunk further to `305` `len/4` / `398` `subword_proxy` tokens (`1,218` chars); [`install/install.py`](../install/install.py) adds native `--target gemini` (`~/.gemini/skills/caveman-jit` and shared `.agents/skills/caveman-jit`); [`install/package_release.py`](../install/package_release.py) builds deterministic byte-for-byte reproducible archives (`mtime`, numeric `0:0`, gzip `mtime=0`).
