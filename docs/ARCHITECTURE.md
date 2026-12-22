# Caveman JIT Architecture

```text
Host Agent (Claude Code / OpenAI Codex / Antigravity)
        │  progressive disclosure (SKILL.md -> references/*.md)
        ▼
┌──────────────────────────────────────────────────────────┐
│  Model-Agnostic CLI (`cjit`) + Compact Output Protocol   │
└───────┬──────────────────────────────────────────┬───────┘
        │                                          │
        ▼                                          ▼
┌─────────────────────┐                ┌───────────────────────┐
│ Adaptive Router     │                │ Context Engineering   │
│ L0..L5 + Theorems   │                │ SQLite FTS5 (`ev:...`)│
│ 1–3 + Hazard Gate   │                │ Preservation Filters  │
└───────┬─────────────┘                │ CELF Submodular       │
        │                              └───────────────────────┘
        ▼
┌──────────────────────────────────────────────────────────┐
│ Typed IR (`CJIR`) + Static Verifier (SSA/DAG/Effects)    │
│ Micro-Harness Compiler + Tracing JIT + Bounded CEGAR     │
│ Effect-Aware DAG Opt (+ opt-in E-Graph evaluator)        │
└───────┬──────────────────────────┬───────────────────────┘
        ▼                          ▼
┌──────────────────────┐   ┌───────────────────────────────┐
│ Bounded Engine       │   │ Layered Verification (V0–V5)  │
│ Worker pool, coalesce│   │ AST / CJIR / Contract / PBT   │
│ Safe read-only spec  │   │ Z3 SMT / Host Review Envelope │
└───────┬──────────────┘   └───────────────┬───────────────┘
        │                                  │
        ▼                                  ▼
┌──────────────────────┐   ┌───────────────────────────────┐
│ OS Sandbox (`bwrap`) │   │ Persistent SQLite Registry    │
│ --unshare-all, env-i │   │ WAL, Lifecycle State Machine  │
│ rlimits, fail-closed │   │ project_private vs shared     │
└──────────────────────┘   └───────────────────────────────┘
```

## Key Architectural Boundaries
- **Trusted Runtime (`src/caveman_jit/`):** Python 3.12 stdlib only; never modified autonomously.
- **Untrusted Artifacts:** All generated L3 code, external skills, retrieved documents, and tool outputs.
- **Cross-Host Memory:** Project-private harnesses live in `<workspace>/.cjit/registry.sqlite`. Only explicitly promoted, sanitized, verified capabilities enter `~/.cjit/shared_registry.sqlite`, enabling reuse across Claude Code and OpenAI Codex.
- **Host-Native Inference Only:** Zero external API keys or paid endpoints.
