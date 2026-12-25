# Pre-Registered Falsifiable Hypotheses

Registered prior to final frozen benchmark execution ([`PROTOCOL.md`](PROTOCOL.md)).

- **H1 (Recurring Compilation Savings):** On recurring deterministic workloads ($N \ge 5$), Caveman JIT reduces total inference-token proxy by $\ge 60\%$ relative to a vanilla frontier-model baseline while maintaining verified correctness noninferiority (TOST margin $\delta_{\text{NI}} = -0.02$).
- **H2 (One-Off Non-Regression via Ski-Rental):** On one-off or novel tasks ($N = 1$), ski-rental / Bayesian LCB admission prevents Caveman JIT from incurring $> 5\%$ net token overhead compared to always-compiling, which incurs substantial compilation tax.
- **H3 (Hazard-Ceiling Protection):** Under high dependency churn ($\delta > \delta_{\max}$), Theorem 2's invalidation-hazard gate rejects compilation and outperforms compile-always policies on net tokens.
- **H4 (Context Filtering & Preservation):** Clean-room deterministic output filters + FTS5 evidence offload reduce context bytes by $\ge 60\%$ on verbose tool outputs while preserving **100%** of exact errors, numerical values, mathematical expressions, citations, and security warnings.
- **H5 (Cross-Model Portability):** A CJIR harness compiled and verified under the `claude-code` adapter executes identically and passes all contract/guard checks under the `codex` adapter (and vice versa) with zero model calls on warm execution.
- **H6 (High-Throughput Bounded Execution):** Warm execution of verified L0/L1 harnesses in the persistent worker pool achieves $\ge 10{,}000$ verified operations/minute on lightweight tasks and scales cleanly across $N \in \{100, 1{,}000, 10{,}000, 100{,}000\}$ with low scheduling overhead compared to per-task subprocess spawning.
- **H7 (E-Graph Crossover Honesty):** Equality saturation matches or beats simple DAG CSE/fusion on rewrite-heavy algebraic/filter-map chains, **but** incurs higher optimization overhead on simple linear pipelines (if so, keep linear DAG passes as default and e-graph opt-in).
- **H8 (Skill Admission Protection):** Paired marginal-benefit admission (`skill_admission.py`) admits genuinely helpful skills while quarantining/evicting noisy or harmful template-anchoring skills (mirroring `SWE-Skills-Bench`).
