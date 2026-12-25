# Routing Policy & L0–L5 Execution Hierarchy

Select the **lowest sufficient level**, never merely the cheapest.

| Level | Mechanism | Runtime Inference | When to Select |
|---|---|---:|---|
| **BYPASS** | Direct host execution (skip `cjit`) | Host turn | Trivial one-line edits, prose writing, or 1-off low-cost tasks (`< 600` est. tokens). |
| **L0** | Trusted deterministic primitive (`swe.*`, `sci.*`, `res.*`, `infra.*`) | 0 | Exact capability exists and task requires no semantic interpretation. |
| **L1** | Verified `Active` cached CJIR harness | 0 | Matching harness passes applicability guards and live dependency fingerprints. |
| **L2** | Typed DAG composition (`cjit compose` / `cjit exec`) | 0 | Task decomposes cleanly over existing L0/L1 nodes with valid types & effects. |
| **L3** | New micro-harness synthesis (sandboxed) | 1 compile pass | Empirical reuse economics clear break-even under hazard ceiling & ski-rental gate, applicability is certain, and `bwrap` isolation is available. |
| **L4** | Bounded host-model inference | Host turn | Narrow semantic decision, or L3 rejected by economics / high churn / uncertain applicability. |
| **L5** | Frontier reasoning & independent review | Host / reviewer | Ambiguity >= 0.7, guard/verifier failure, unexpected error, security-critical or high-consequence change. |
| **ABSTAIN** | Refuse execution | 0 | Token budget exhausted on semantic or high-risk task. |

## Mandatory Escalation Triggers
Escalate immediately to L4/L5 when: preconditions, guards, or live dependencies fail; applicability is uncertain; a verifier rejects output; semantic interpretation is needed; or an unexpected error occurs.
