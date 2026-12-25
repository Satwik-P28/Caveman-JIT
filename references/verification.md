# Layered Verification (V0–V5)

| Layer | Check | Label Earned |
|---|---|---|
| **V0** | AST syntax & JSON structure | `syntactic` |
| **V1** | Static CJIR verifier (SSA, Kahn DAG acyclicity, types, effects, capabilities, budgets) | `typed` |
| **V2** | Concrete input/output contract & refinement predicates | `contract` |
| **V3** | Unit corpus, cumulative regression counterexamples, property-based tests (Hypothesis / PRNG) | `pbt` |
| **V4** | Z3 SMT proof (`unsat` on `Pre ∧ ¬Post`) for decidable linear arithmetic contracts | `smt_proven` |
| **V5** | Structured host-model / human semantic review envelope | `host_reviewed` |

**Honesty Rule:** Never label a tested artifact as formally verified. `smt_proven` requires Z3 returning `unsat`. High-consequence and security-critical operations mandate V0–V5 regardless of cost estimates.
