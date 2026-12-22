# Prior-Art Investigation & Comparison Matrix

All claims below are grounded exclusively in primary sources verified during Stage 0 and recorded in [`EVIDENCE_LEDGER.csv`](EVIDENCE_LEDGER.csv). Unverified candidate claims are excluded rather than speculated.

## 1. Runtime-Level vs. Model/Provider-Internal Mechanisms

| Layer | Examples | Implementable by Portable Agent Skill (Zero Paid API)? | Caveman JIT Scope |
|---|---|---|---|
| **Agent-runtime / host CLI layer** | Trace recording, typed IR, deterministic primitives, harness reuse, DAG scheduling, parallel batching, observation masking, SQLite FTS5 evidence offload, output filtering, OS sandbox isolation, risk-aware verification allocation | **Yes** (100% local, host-native) | **In scope (Core)** |
| **Host-model orchestration layer** | Escalating ambiguous semantic steps to Claude Code / Codex, progressive disclosure via `SKILL.md`, terse output formatting | **Yes** (via host session only) | **In scope (Adapter)** |
| **Model-weight / provider-internal layer** | MoE token routing, speculative token decoding, KV-cache prefix eviction, RL fine-tuning, hidden CoT pruning | **No** (requires model weights or provider inference stack) | **Out of scope** (explicitly documented boundary) |

## 2. Prior-Art Comparison Matrix

| System / Paper | Typed IR / Contracts | Execution-Trace Grounding | Amortized Break-Even & Invalidation | OS Kernel Isolation (Fail-Closed) | Layered Verification (PBT + SMT) | FTS5 Context Offload & Output Filter | Dual Claude Code + Codex Portable Skill |
|---|:---:|:---:|:---:|:---:|:---:|:---:|:---:|
| **SkillCache** (`2611.10022`) | Partial (capsule) | **Yes** (1-trace + replay) | Empirical aggregate (1.1–1.5) | Task sandbox | Replay only | No | Claude Code focus |
| **SIGIL** (`2607.27309`) | **Yes** (AG-IR/AIS) | No (prose SKILL.md) | No | Jac runtime | Structural gates | No | No (Jac target) |
| **Agentic Compilation** (`2604.09718`) | JSON blueprint | One-shot DOM | Informal $O(1)$ | Browser | HITL gate | DOM sanitization | No |
| **SWIFT** (`2604.25012`) | Output contracts | Contrastive priors | Search amortization | Python exec | Benchmark eval | No | No |
| **LATM / Voyager** | No | Env feedback | No | No | Unit/env retry | Vector memory | No |
| **CodeAct / I-PTC** | Python AST | Stateful loop | No | External container | Runtime exceptions | Partial | No |
| **LLMCompiler / ReWOO** | DAG plan | No | No | No | No | No | No |
| **DSPy / AFlow** | LM Signatures / graphs | Search/eval | Offline search | No | Metric eval | No | No |
| **Caveman** (`JuliusBrussee/caveman`) | No | No | Cache math | Local proxy | No | Output + trim-2 | **Yes** |
| **Context Mode** (`mksglu/context-mode`) | No | No | No | Sandbox | No | **Yes** (SQLite FTS5) | **Yes** (ELv2) |
| **RTK** (`rtk-ai/rtk`) | No | No | No | CLI proxy | No | **Yes** (CLI filters) | **Yes** (BUSL-1.1) |
| **Caveman JIT (this work)** | **Yes (CJIR)** | **Yes (trace + replay + ski-rental)** | **Yes (Theorems 1–3 + hazard ceiling)** | **Yes (`bwrap` + fail-closed)** | **Yes (V0–V4 incl. Z3 SMT)** | **Yes (clean-room FTS5 + CELF)** | **Yes (Apache-2.0, zero paid API)** |

## 3. Critical Negative Findings Shaping Caveman JIT

1. **Zero-shot skill compilation fails without execution evidence (`SkillCache`, E-01):** Guessing runtime bindings from prose alone produces brittle programs whose recovery exceeds direct execution cost (`1.34x` tokens on failed programs). **Design response:** Never admit synthesized harnesses without execution-trace replay & concrete verification.
2. **Most public/self-generated skills do not help (`SkillsBench`, E-05; `SWE-Skills-Bench`, E-06):** Self-generated prose skills yield ~0 or negative average lift; **92 of 98** public SWE skills show zero statistically significant pass-rate gain, while harmful skills anchor agents onto stale templates (**-17.0 pts**) and inflate tokens (**up to +451%**). **Design response:** Mandatory paired marginal-benefit admission (`skill_admission.py`), quarantine/eviction, and compact executable harnesses over verbose prose.
3. **Linguistic input compression is a lose-lose (`CAVEWOMAN`, E-07):** Output compression cuts cost `1.4–2.4x`, whereas compressing user/task input prompts raises net cost `~1.15x` (up to `2.7x`) while harming accuracy. **Design response:** Caveman JIT applies compact formatting strictly to *machine-to-model routine tool outputs and status records*, NEVER to task specifications, mathematical proofs, citations, error traces, or security warnings.
4. **LLM summarization is often unnecessary overhead (`Complexity Trap`, E-08):** Simple deterministic observation masking matches or outperforms expensive LLM summarization. **Design response:** Offload large outputs to SQLite FTS5 (`ev:...`) with deterministic structural summaries and lossless line/FTS recovery.
5. **Unnecessary multi-agent fan-out underperforms (`MAST`, E-09; `Scaling Agent Systems`, E-10):** Coordination overhead, reasoning-action mismatches (`13.2%`), and specification drift make single-agent + deterministic runtime strictly better for most sequential/coupled engineering tasks. **Design response:** Parallelize deterministic L0–L2 tasks in a worker pool rather than spawning LLM subagents.

## 4. Honest Novelty Positioning

Caveman JIT does **not** claim to invent tracing JIT compilation, typed agentic IRs, skill compilation, FTS5 context offloading, or conformal risk control individually — all exist in prior art (E-01 through E-26). Its contribution is an **engineering synthesis and formal economic integration**:
- Unifying SIGIL-style typed IR (**CJIR**, separating pure/deterministic ops from explicit `MODEL_SEMANTIC` effect nodes), SkillCache-style one-trace replay specialization, **nonstationary hazard-ceiling break-even & ski-rental admission theorems** (Theorems 1–3, machine-checked with SymPy + Z3), **fail-closed OS kernel sandboxing (`bwrap`)**, **Z3 SMT/Hypothesis verification**, **clean-room FTS5 context offload + optional CELF selector** (noting TF-IDF outperformed CELF on our small 6-chunk test), and **cross-host Claude Code / OpenAI Codex shared executable memory** in one Apache-2.0 stdlib-only portable skill.
- No broad academic novelty claim is asserted beyond the formally verified bounds in [`FORMAL_MODEL.md`](FORMAL_MODEL.md) and the empirical measurements in [`RESULTS.md`](RESULTS.md).
