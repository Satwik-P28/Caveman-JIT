# Caveman JIT (`v0.3.0-rc`, Phase III Bounded Release Candidate)

**Adaptive computational runtime and portable Agent Skill for Claude Code, OpenAI Codex, and Gemini CLI.**

> **Phase III Verdict:** **`ACCEPT AS BOUNDED RELEASE CANDIDATE`** — Locally validated across security re-audit (`R3-01`..`R3-07`), native `rg`/NumPy orchestration, `84 ms` worker daemon CLI (`12.8 ms` RPC), KV-cache-aware economic routing + contextual bandit circuit breaker, and reproducible 3-host packaging. Live host CLI trials (**G4**, **G7**, **G8**) remain **`PENDING_LIVE_HOST_RUN`** (`claude`, `codex`, `gemini` absent in VM).

## Core Capabilities

- **Zero Paid APIs & Zero Mandatory Core Deps:** Core runtime uses Python 3.12 stdlib only (`SKILL.md`: `305` `len/4` / `398` `subword_proxy` tokens); auto-accelerates when `bubblewrap`, `rg`, `numpy`, `z3`, `hypothesis`, and `sympy` are installed.
- **Native Execution & Incremental DAGs:** [`swe.structured_search`](src/caveman_jit/primitives/swe.py) orchestrates bounded `/usr/bin/rg --json`; [`sci.param_sweep`](src/caveman_jit/primitives/scientific.py) runs vectorized NumPy AST grids (**`14.77 ms` at 100k points**, `51.1x` faster than Phase II); [`BoundedExecutionEngine`](src/caveman_jit/scheduler/engine.py) caches pure and `FS_READ` mtime-keyed DAG nodes across incremental runs (`1.85 ms` warm, `4.98 ms` 1-file dirty).
- **Workspace-Scoped Persistent Worker:** [`worker_daemon.py`](src/caveman_jit/worker_daemon.py) binds same-UID `SO_PEERCRED` `0o600` Unix sockets paired with `scripts/cjit` (`/usr/bin/python3 -S`), cutting CLI turn latency **`7.22x`** vs `pyenv` (`605.97 ms` -> `83.99 ms` CLI; `12.84 ms` direct RPC) while still isolating untrusted `L3` code strictly inside `bwrap`.
- **Hardened Sandbox & Anti-Replay Registry:** [`SandboxedExecutor`](src/caveman_jit/sandbox/isolation.py) enforces `PR_SET_DUMPABLE=0` + host-held pipe FD (closing child `ptrace` / `/proc/ppid/mem` reflection, `R3-01`); SQLite [`CapabilityRegistry`](src/caveman_jit/registry/store.py) closes FDs deterministically (`24×25` concurrent stress pass, `0` leaks), verifies `program_content_hash` + `evidence_digest`, and invalidates immediately on drifted >2,000-file / `git_head` / `pkg:` dependencies.
- **KV-Cache Economics, Bandit Circuit Breaker & Lossless Context:** [`evaluate_cache_aware_economics`](src/caveman_jit/router/policy.py), [`ConservativeContextualBandit`](src/caveman_jit/router/bandit.py), [`select_context_cache_aware`](src/caveman_jit/context/selection.py) (`1.0` critical recall, `1.0` prefix monotonicity at `139` subwords), [`approx_subword_tokens`](src/caveman_jit/context/filters.py), and streaming O(1)-memory [`stream_filter_file`](src/caveman_jit/context/streaming.py).

## Quick Start

```bash
/usr/bin/python3 install/install.py --validate-skill
/usr/bin/python3 install/install.py --target all --scope user   # Claude (~/.claude) + Codex (~/.agents) + Gemini (~/.gemini)

cjit worker start --workspace .
cjit doctor --format compact
cjit exec swe.repo_inventory --format compact
```

## Verification & Documentation Map

- Architecture & Threat Hardening: [`docs/PHASE3_ARCHITECTURE.md`](docs/PHASE3_ARCHITECTURE.md), [`docs/PHASE3_SECURITY_AUDIT.md`](docs/PHASE3_SECURITY_AUDIT.md), [`docs/RELEASE_READINESS.md`](docs/RELEASE_READINESS.md), [`docs/INSTALLATION.md`](docs/INSTALLATION.md)
- Research Protocol, Results, Ledger & Negative Results: [`research/PHASE3_RESEARCH_PROTOCOL.md`](research/PHASE3_RESEARCH_PROTOCOL.md), [`research/PHASE3_RESULTS.md`](research/PHASE3_RESULTS.md), [`research/EVIDENCE_LEDGER.csv`](research/EVIDENCE_LEDGER.csv), [`research/NEGATIVE_RESULTS.md`](research/NEGATIVE_RESULTS.md)
- Reproducible Benchmark & Math Proof Suites:
  ```bash
  /usr/bin/python3 benchmarks/verify_math.py
  PYTHONPATH=src /usr/bin/python3 -m pytest -q -p no:cacheprovider
  PYTHONPATH=src /usr/bin/python3 benchmarks/phase3_suite.py
  /usr/bin/python3 install/package_release.py 0.3.0-rc
  ```

## Explicit Tradeoffs & Limitations (See [`research/NEGATIVE_RESULTS.md`](research/NEGATIVE_RESULTS.md))
- For small grids ($N \le 1{,}000$) or tiny repositories (~80 files), Python loops (`0.049–0.206 ms`) and raw `rg`/`os.walk` remain faster in wall time than wrapped `cjit` calls (`0.86–21.87 ms`), and raw NumPy stays `2.8x–7.0x` faster due to AST safety guards.
- `1.45M–1.83M` tasks/min throughput measures bounded L0 deterministic execution (`model_calls = 0`), **not** LLM reasoning throughput.
- Live Claude/Codex/Gemini sessions (`G4`/`G7`/`G8`) and external human review remain **`PENDING_LIVE_HOST_RUN`** / **`PENDING_HUMAN_AND_EXTERNAL_REVIEW`**; routing savings (`75.07%` repeated, `57.11%` mixed flat; `73.49%` / `58.83%` KV-cache) are fixed-seed simulations over real router code.

## License
Apache-2.0 — see [`LICENSE`](LICENSE).
