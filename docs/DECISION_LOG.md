# Architectural Decision Log

| ID | Decision | Rationale | Evidence / Reference |
|---|---|---|---|
| AD-001 | Stdlib-only Python 3.12 core runtime | Zero-friction installation into Claude Code and Codex; optional verification tools (`z3`, `hypothesis`, `sympy`) auto-detected. | `pyproject.toml`, `cjit doctor` |
| AD-002 | Clean-room Apache-2.0 implementations of FTS5 store, CLI output filter, and AST symbol indexing | Avoids license contamination from ELv2 (`context-mode`), GPL-3.0 (`serena`), and BUSL-1.1 (`rtk`). | `research/ECOSYSTEM_AUDIT.md` |
| AD-003 | Omit top-level `compatibility` key from `SKILL.md` frontmatter | Verified `openai/codex` `quick_validate.py` rejects any key outside `{name, description, license, allowed-tools, metadata}`. | `install/install.py --validate-skill` |
| AD-004 | Fail-closed `bwrap --unshare-all` sandbox (`SandboxUnavailableError`) | Python AST checks are not a security boundary; untrusted L3 code must never execute unisolated. | `tests/test_sandbox_security.py` |
| AD-005 | Compact formatting restricted to routine machine-to-model output | `CAVEWOMAN` (`arXiv:2606.24083`) proves linguistic input compression is a lose-lose; security warnings and proofs auto-override `compact`. | `context/protocol.py` |
| AD-006 | Ski-rental + hazard ceiling + consecutive-failure circuit breaker | Protects one-off tasks and high-churn dependencies from compilation tax and catches non-exchangeable regime shifts missed by Beta posteriors. | `research/FORMAL_MODEL.md`, `benchmarks/verify_math.py` |
| AD-007 | E-graph equality saturation kept opt-in | Simple linear DAG CSE/fusion runs in microseconds with lower overhead on routine pipelines; e-graph retained for rewrite-heavy terms. | `optimization/egraph_eval.py` |
| AD-008 | Fast inline path below 64 micro-tasks in `BoundedExecutionEngine` | Avoids thread-pool dispatch overhead exceeding microsecond-level primitive execution cost. | `scheduler/engine.py` |
