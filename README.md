# Caveman JIT

**Adaptive computational runtime and portable Agent Skill for Claude Code and OpenAI Codex.**

Converts repeated, deterministic agentic work into verified, reusable local micro-harnesses — keeping your host reasoning model focused on problems that actually require intelligence.

- **Zero paid APIs:** Uses only your existing Claude Code or Codex session.
- **Zero mandatory runtime deps:** Core runtime uses Python 3.12 stdlib only.
- **One portable skill, two hosts:** Single `SKILL.md` validated against both `agentskills.io` and OpenAI Codex `quick_validate.py`.
- **Fail-closed OS isolation:** Untrusted L3 Python executes inside `bubblewrap` (`bwrap --unshare-all`, scrubbed env, network unreachable, POSIX rlimits) or fails closed (`SandboxUnavailableError`).
- **Apache-2.0 clean-room:** Zero code copied from ELv2, GPL-3.0, or BUSL-1.1 repositories.

## Quick Start

```bash
# Validate skill package
python3 install/install.py --validate-skill

# Install for Claude Code, Codex, or both
python3 install/install.py --target all --scope user

# Check runtime health & sandbox status
cjit doctor --format compact

# Inspect current repo with FTS5 evidence offload
cjit inspect --format compact

# Route a task across L0–L5 using Theorems 1–3
cjit route '{"query":"repo inventory","expected_uses":5}' --format compact

# Search trusted primitives and verified harnesses
cjit find "stats" --format compact
```

In **Claude Code**, invoke `/caveman-jit` (or rely on description auto-discovery).
In **OpenAI Codex**, invoke `$caveman-jit` or `/skills` (see [`integrations/codex/README.md`](integrations/codex/README.md) for the Codex >= `0.176.0` catalog nuance).

## What's Inside

| Area | Location |
|---|---|
| Portable Skill & References | [`SKILL.md`](SKILL.md), [`references/`](references/), [`agents/openai.yaml`](agents/openai.yaml) |
| Typed Agentic IR (`CJIR`) | [`src/caveman_jit/ir/`](src/caveman_jit/ir/) |
| Fail-Closed `bwrap` Sandbox | [`src/caveman_jit/sandbox/`](src/caveman_jit/sandbox/) |
| 23 Trusted L0 Primitives | [`src/caveman_jit/primitives/`](src/caveman_jit/primitives/) (SWE, Scientific, Research, Infra) |
| Persistent SQLite Registry | [`src/caveman_jit/registry/`](src/caveman_jit/registry/) (`project_private` + `shared`) |
| Layered Verification (V0–V5) | [`src/caveman_jit/verification/`](src/caveman_jit/verification/) (incl. Z3 SMT & CRC/SPRT) |
| Context & Caveman Protocol | [`src/caveman_jit/context/`](src/caveman_jit/context/) (SQLite FTS5, filters, CELF) |
| Compiler, JIT & CEGAR | [`src/caveman_jit/compiler/`](src/caveman_jit/compiler/), [`src/caveman_jit/tracing/`](src/caveman_jit/tracing/) |
| DAG Opt & E-Graph Eval | [`src/caveman_jit/optimization/`](src/caveman_jit/optimization/) |
| Router, Economics & Scheduler | [`src/caveman_jit/router/`](src/caveman_jit/router/), [`src/caveman_jit/scheduler/`](src/caveman_jit/scheduler/) |
| Installer & CLI | [`install/install.py`](install/install.py), [`scripts/cjit`](scripts/cjit) |
| Research & Proofs | [`research/EVIDENCE_LEDGER.csv`](research/EVIDENCE_LEDGER.csv), [`research/FORMAL_MODEL.md`](research/FORMAL_MODEL.md), [`benchmarks/verify_math.py`](benchmarks/verify_math.py) |
| Results & Negative Findings | [`research/RESULTS.md`](research/RESULTS.md), [`research/NEGATIVE_RESULTS.md`](research/NEGATIVE_RESULTS.md) |
| Security & Threat Model | [`SECURITY.md`](SECURITY.md), [`docs/THREAT_MODEL.md`](docs/THREAT_MODEL.md) |

## Verification & Reproducibility

```bash
# 1. Machine-check Theorems 1–4 & Proposition 5 with SymPy + Z3
/usr/bin/python3 benchmarks/verify_math.py

# 2. Run full test suite (Hypothesis + Z3 + bwrap + concurrent SQLite + installer)
PYTHONPATH=src /usr/bin/python3 -m pytest -q

# 3. Validate SKILL.md compliance
/usr/bin/python3 install/install.py --validate-skill

# 4. Run end-to-end Claude -> Codex cross-repo demo
python3 examples/end_to_end_demo.py

# 5. Reproduce benchmark suite (Tier 1 OS-measured + Tier 2 frozen proxy)
/usr/bin/python3 benchmarks/run_all.py --verify-reproducibility
```

## Key Measured Highlights (See [`research/RESULTS.md`](research/RESULTS.md))
- **Tier 1 (Direct OS-Measured):** `1.68M` lightweight verified `sci.param_sweep` ops/min at `N=100,000` (`3.57s`, `144.2 MB` peak RSS), **4,517.6x** faster than per-task subprocess spawn (`7.84M` ops/min coalesced); **94.09%** deterministic log reduction with **4/4** critical signals preserved; verified in-process Claude↔Codex cross-repo reuse & dependency invalidation.
- **Tier 2 (Frozen Trace-Proxy Simulation — NOT live billed API runs):** `-67.75%` overall token proxy vs vanilla frontier (`-94.88%` recurring, `-23.18%` on `high_churn_shift` vs `+35.56%` worse for compile-always, `-18.35%` on `one_off_novel` vs `+60.54%` worse for compile-always; `0.8888` vs `0.8500` proxy accuracy). Per-host: `claude_code_jit` `-67.49%` vs `claude_vanilla`, `codex_jit` `-68.12%` vs `codex_vanilla`. Fixed `SKILL.md` load overhead is `1,069` proxy tokens.
- **Independent Audits & Release Readiness:** See [`docs/INDEPENDENT_AUDIT.md`](docs/INDEPENDENT_AUDIT.md) (post-audit remediations verified; human review pending `UNREVIEWED_BY_HUMAN`) and [`docs/RELEASE_READINESS.md`](docs/RELEASE_READINESS.md).

## License
Apache-2.0 — see [`LICENSE`](LICENSE).
