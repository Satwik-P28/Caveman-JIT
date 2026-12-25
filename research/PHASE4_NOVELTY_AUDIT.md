# CAVEMAN JIT PHASE IV: PRIMARY-SOURCE SCIENTIFIC NOVELTY AUDIT

**Governing Rule (§7):** Do not claim scientific novelty based on terminology, branding, or assembling familiar components. Isolate the exact technical or mathematical delta beyond verified primary sources (see [`research/EVIDENCE_LEDGER.csv`](EVIDENCE_LEDGER.csv)) and state candidly where Caveman JIT is **engineering integration** versus a **defensible research contribution**.

---

## 1. Primary-Source Architectural Comparison Matrix

| Research / System | Citation / Ledger ID | Core Mechanism | What Caveman JIT Adapts / Shares | What Remains Distinct in Caveman JIT | Novelty Verdict |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **SkillCache** | Ni et al., arXiv:2611.10022 (`E-01`) | Trace-grounded branch specialization + replay qualification in sandbox + hybrid code/NL executor loop | Trace mining + replay gate + warm zero-LLM reuse + deopt fallback (`tracing/specializer.py`) | Keyed HMAC verification binding, SQLite shared cross-model registry with dep-drift invalidation, KV-cache break + retrieval interference economics (**Theorems 4.1–4.2**) | **Engineering + Economic Extension** |
| **SIGIL** | Dantanarayana et al., arXiv:2607.27309 (`E-02`) | Typed AG-IR separating executable vs semantic AIS nodes + deterministic lowering to Jac | `CJIRProgram` explicitly marking `PURE`/`FS_READ`/`SANDBOX_EXEC` vs `MODEL_SEMANTIC` (`ir/nodes.py`) | Multi-layer V0–V4 Z3 + HMAC verification registry (`store.py`) and POSIX UID-isolated persistent worker IPC | **Adapted IR (not novel as IR alone)** |
| **LATM / ToolMaker** | Cai et al., arXiv:2305.17126 (`E-13`) | Strong LLM writes reusable Python tool once; weaker LLM reuses it | Compile-once, reuse-many decoupling (`L3 -> L1`) | Explicit OS `bwrap` isolation, capability allowlists, SHA-256 content addressing, and live dependency invalidation guards | **Productionized systems hardening** |
| **Voyager** | Wang et al., arXiv:2305.16291 (`E-22`) | Vector-indexed persistent executable JavaScript skill library with env feedback | Persistent executable skill library grounded in execution pass/fail | Typed DAG IR, security sandbox, invalidation on repo drift, plus **Theorem 4.2** formal library capacity ceiling proving unbounded growth harms net utility | **Architectural + Theorem 4.2 contrast** |
| **DreamCoder** | Ellis et al., PLDI 2021 (`E-21`) | Wake-sleep library compression & neural recognition model over lambda calculus abstractions | Parameterized abstraction mining across repeated execution traces | Zero weight training / neural wake-sleep loop; operates strictly at host agent-runtime layer over OS primitives & SQLite | **Different domain (runtime vs weights)** |
| **SWIFT** | Du et al., arXiv:2604.25012 (`E-04`) | Offline contrastive workflow heuristic distillation + 1-pass contract-guided composition | Output-contract-guided typed composition (`compile_composition`) | Runtime trace specialization + KV-aware/hazard-aware admission router without offline MCTS training trajectories | **Adapted composition prior** |
| **Agentic Compilation** | Chundru, arXiv:2604.09718 (`E-03`) | One-shot compile DOM workflow to JSON blueprint with HITL gate for $O(1)$ reruns | Compile-execute separation (`Active` hot path vs cold) | Repository & scientific domains, live dependency hashing (`file:`, `pkg:`, `git_head`), and deopt repair loop | **Domain/systems generalization** |
| **CodeAct / I-PTC** | Wang et al. ICML 2024 (`E-23`), Mao et al. (`E-12`) | Unified Python code actions / stateful programmatic tool calling | Stateful worker + batched/DAG execution collapsing tool chat turns | Declarative typed DAG prioritization before custom sandboxed code, single-turn `cjit exec` wrapper | **Engineering composition** |
| **LLMCompiler** | Kim et al., ICML 2024 (`E-24`) | Static parallel DAG planning across tool calls | Wave-parallel topological scheduler (`scheduler/engine.py`) | Content-addressed `deepcopy`-isolated node caching + live FS stat fingerprinting across sequential invocations | **Standard systems scheduling** |
| **FrugalGPT / RouteLLM** | Chen et al. (`E-14`), Ong et al. (`E-15`) | Cascaded LLM pricing thresholds / binary preference-trained LLM routing | Risk/cost-aware L0–L5 routing (`router/policy.py`) | Runtime deterministic-vs-LLM routing (0-LLM execution floor, exact binomial/Poisson lower bounds, correlated oversight) requiring **zero** dual-model weights | **Distinct level (runtime vs API model cascade)** |
| **Caveman / Context Mode / RTK / Superpowers** | Brussee (`E-28`), Koseoglu (`E-29`), RTK (`E-30`), Vincent (`E-39`) | Output terseness, FTS5 offload, CLI filtering, engineering checklists | Clean-room SQLite FTS5 store + signal-preserving filters + compact skill | Replaces brittle `PreToolUse` Bash hooks (falsified by JetBrains `E-31` +7.6% cost!) with verified executable DAGs & KV prefix stability (`E-35`–`E-38`) | **Negative-evidence-driven synthesis** |
| **CRC & Wald SPRT** | Angelopoulos ICLR 2024 (`E-16`), Wald 1945 (`E-19`) | Finite-sample conformal calibration & sequential likelihood stopping | Adaptive verification bounds (`verification/oversight.py`) | **Theorem 4.3** isolates exact $\rho \beta_V$ correlated blind-spot floor (invalidating i.i.d. $\beta_V^k$ claims) and proves hard-budget convexity of $D + k^* V$ | **Defensible applied math delta** |

---

## 2. Precise Statement of What Is NOT Novel

1. **The CJIR intermediate representation (`ir/`) and micro-harness compiler** are a clean engineering adaptation of **SIGIL (`E-02`)** and **SkillCache (`E-01`)**, not a novel compiler theory.
2. **E-graph optimization (`optimization/egraph_eval.py`)** directly tests **egg (`E-18`)** concepts and concludes pure-Python equality saturation is **19× slower** than linear DAG fusion on our workloads (negative result preserved).
3. **Submodular CELF context selection (`context/selection.py`)** applies **Khuller et al. / Leskovec et al. (`E-20`)** and **CAPC (`E-36`)** prefix stability cleanly; on small 6-chunk corpora it was outperformed by TF-IDF (`0.60` vs `0.80` recall).
4. **The `L0–L5` architecture itself** combines established ideas (**LATM**, **TraceMonkey**, **bwrap**, **SQLite FTS5**, **Caveman**); assembling them under one roof is **systems engineering**, not standalone scientific novelty.

---

## 3. Defensible Narrow Contributions Beyond Prior Art

After stripping terminology and pure systems engineering, **Caveman JIT** offers **three specific, sharply bounded contributions**:

1. **Exact Risk-Constrained, Failed-Synthesis & KV-Cache-Aware Compilation Economics with $O(1)$ Minimax Ambiguity Reduction (Theorem 4.1):** Unifies synthesis failure probability ($q_s < 1$, burn $K_{\text{fail}}$), prompt-cache prefix eviction ($B_{\text{cache}}$), dependency hazard $d$, hard error tolerance, and Clopper-Pearson/Garwood finite-sample bounds into a closed-form feasibility ceiling and a single worst-case-corner minimax solver over rectangular uncertainty sets — closing gaps present in **SkillCache (`E-01`)**, **SIGIL (`E-02`)**, and **TurnCost (`E-35`)**.
2. **Retrieval-Interference Capacity Ceiling & Stale-Harness Negative Transfer Analysis (Theorem 4.2 + Empirical M=10..500 & 6-Regime Learning Study):** Formalizes how unpruned capability libraries hit a sharp capacity threshold $M_{\max}^{\text{lin}}$ and broad-recall collapse as lexical distractors grow, paired with an executable demonstration showing how unguarded procedural memory fails silently under cross-repo shift and dependency drift (`M4` negative transfer) while dependency-guarded, HMAC-bound harnesses avoid stale acceptance (`M5`).
3. **Hard-Budget Correlated Oversight Allocation Under Shared-Shock Blind Spots (Theorem 4.3):** Proves via an exact equicorrelated failure construction ($\text{Corr} = \rho$) that homogeneous model-reviewer panels converge to a non-zero floor $\rho\beta_V$, proves discrete convexity of hybrid deterministic+semantic verification spend, and gives an exact budget-feasible optimum $k^*$ demonstrating why cheap orthogonal formal checks (`V0–V4` + Z3) strictly dominate replicating correlated LLM judges.

---

## 4. Honest Publication Readiness Assessment (§10)

- **Without Live Host Data (`codex` / `gemini` / `claude`):** **NOT READY for empirical systems paper publication.** No venue (NeurIPS/ICML/ICLR/ASE) will accept a live-agent efficiency paper without executed real-model sessions (`G4`, `G7`, `G8` executed on held-out coding/research tasks).
- **Theory / Workshop Readiness:** **Theorems 4.1–4.3**, the forensic verification/security threat analysis (evidence-laundering & replay-by-omission exploits fixed in Phase IV), and the full-lifecycle + negative-transfer empirical findings are suitable for a **formal-methods / systems-position or workshop submission** once paired with live-host experiments generated by `evaluation/live_host_kit/`.
