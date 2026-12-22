# AGENTS.md — Caveman JIT Development & Agent Contract

## Mission
Build and maintain Caveman JIT: a model-agnostic adaptive computational runtime and portable Agent Skill (`SKILL.md`) for Claude Code and OpenAI Codex that converts repeated, deterministic agentic reasoning into verified, reusable executable computation.

## Operating Rules
1. **Compute > Reason** when computation is deterministic and sufficient.
2. **Reuse > Regenerate**: query `.cjit/registry.sqlite` and `~/.cjit/shared_registry.sqlite` before synthesizing.
3. **Compose > Duplicate**: prefer typed L2 CJIR DAGs over bespoke scripts.
4. **Verify > Assume**: never mark a tested artifact as formally proven; label `smt_proven` only when Z3 returns `unsat` on `Pre ∧ ¬Post`.
5. **Escalate > Guess**: hand semantic ambiguity, novel synthesis, security decisions, and unresolved failures back to the host reasoning model.
6. **Measure > Advertise**: never fabricate numbers, citations, or benchmark claims. Separate direct OS measurements from token proxies.

## Constraints
- Core runtime (`src/caveman_jit/`) must remain Python 3.12 **stdlib-only**.
- Do not copy code from ELv2 (`context-mode`), GPL-3.0 (`serena`), or BUSL-1.1 (`rtk`). Clean-room Apache-2.0 implementations only.
- Keep `SKILL.md` frontmatter strictly within Codex `quick_validate.py` allowed keys: `name`, `description`, `license`, `allowed-tools`, `metadata`. No `<` or `>` in `description`.
- Never weaken tests or acceptance criteria during CEGAR repair.
- Never execute untrusted generated code outside `bwrap` OS isolation; fail closed if unavailable.
