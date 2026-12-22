# CJIR Compilation, Tracing JIT & CEGAR Repair

- **CJIR Program:** Typed SSA DAG with explicit `inputs`, `outputs`, `applicability_guards`, `effects`, `capabilities_required`, `total_budget`, and `provenance`. Model calls are explicit `MODEL_SEMANTIC` nodes declaring `MODEL_INFERENCE` effect and `escalation_level` in `{4, 5}`.
- **Priority Cascade:** L0 primitive -> L1 `Active` harness -> L2 typed composition (`cjit compose`) -> partial evaluation -> L3 bounded synthesis.
- **Tracing JIT (`cjit trace`):** Records observable tool calls only (no hidden CoT). Groups recurring successful sequences, lifts varying args to typed parameters, specializes constants, synthesizes monomorphic/polymorphic guards (fallback at degree > 4), and **replays** before qualification.
- **Deoptimization:** On guard miss or dependency fingerprint mismatch, aborts fast path, preserves evidence, records failure counter, and trips circuit breaker after 2 consecutive failures.
- **Bounded CEGAR (`max_repairs = 2`):** Captures failing input into cumulative regression corpus; **never** modifies or weakens acceptance tests. Unresolved failures escalate to host model.
