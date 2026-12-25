# Research Manuscript Outline (Conditional on Live-Host Empirical Completion)

> **Publication Gate Notice (§7 / §10):** This outline is prepared solely as a structured roadmap contingent on completing live-host evaluation across Codex, Gemini CLI, and Claude Code using `evaluation/live_host_kit/`. Without live billed/CLI runs (`G4`/`G7`/`G8`), this work is **not submission-ready** as a full empirical systems paper; only the theoretical & security audit sections qualify independently for workshop scrutiny.

## Working Title
**Amortizing Agentic Computation Safely: Risk-Constrained Micro-Harness Compilation, Correlated Oversight, and Interference Bounds**

## Proposed Structure
1. **Introduction & Motivation**
   - Empirical failure modes of pure prose compression (`CAVEWOMAN`, JetBrains Caveman `8.5%`) and `PreToolUse` shell-rewriting hooks (`rtk +7.6%` billed cost via KV misses & extra turns; `TurnCost` turn-elimination finding).
   - Central thesis: convert recurring multi-step reasoning/tool loops into **dependency-guarded, typed, HMAC-verified micro-harnesses** only when conservative break-even, cache-break cost, and oversight constraints hold.
2. **Typed IR & Verification Architecture (`CJIR` + Security Boundaries)**
   - Separation of `PURE`/`FS_READ`/`SANDBOX_EXEC` vs `MODEL_SEMANTIC` operations; Linux `bwrap` + `PR_SET_DUMPABLE=0` + strict `O_NOFOLLOW` primitives.
   - Forensic Case Study (Phase IV Red-Team Fixes `R4-01`..`R4-08`): Why unkeyed SHA-256 verification digests allow replay-by-omission and `promote_to_shared` verification laundering unless bound by per-registry HMAC keys, environment fingerprints, and fail-closed cross-scope demotion.
3. **Formal Compilation Economics & Correlated Oversight Theory**
   - **Theorem 4.1:** Risk-constrained admission accounting for synthesis retries ($q_s < 1$), prompt-cache prefix eviction ($B_{\text{cache}}$), dependency hazard ($d$), and $O(1)$ rectangular minimax corner reduction.
   - **Theorem 4.2:** Registry retrieval-interference capacity ceiling $M_{\max}^{\text{lin}}$ explaining why unbounded procedural skill accumulation collapses net return unless indexed and pruned.
   - **Theorem 4.3:** Equicorrelated shared-shock validator bound proving the $\rho\beta_V$ homogeneous blind-spot floor and discrete-convex hard-budget optimal hybrid oversight ($D + k^* V$).
4. **Full-Lifecycle Microbenchmarks & Procedural Learning Dynamics**
   - Separated 10-stage measurement taxonomy (primitive ops/s vs existing harnesses/s vs new syntheses/min vs verified activations/min vs completed tasks/min) avoiding cherry-picked synthetic loops.
   - 80-task multi-repository learning study (`M0`–`M5`) separating memorization from parameterized transfer (`repo_alpha -> repo_beta`) and exposing unguarded negative transfer after dependency drift (`M4` vs `M5`).
5. **Required Pre-Submission Live-Host Evaluation (`A–E` Matrix, Pending)**
   - Paired real-agent comparison on `codex`, `gemini`, and `claude` using `evaluation/live_host_kit/fixtures/tasks.json` (`T1–T7`).
   - Primary endpoint: KV-cache-weighted cost per verified pass (`CI95` + Holm-adjusted paired tests + `-2.0%` non-inferiority margin).
   - Ablations isolating `BYPASS` gate on trivial edits (`T6`), `cjit exec` single-turn collapse, and cross-model transfer (`T7`).
6. **Negative Results, Limitations & Reproducibility**
   - Explicit accounting of Python `egraph` slowdowns (`19×`), small-$N$ wrapper overhead vs NumPy/Python loops, same-UID HMAC key trust boundary, and conditions where compilation harms efficiency.
