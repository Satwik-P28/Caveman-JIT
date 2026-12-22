# Routing Policy & L0–L5 Execution Hierarchy

Select the **lowest sufficient level**, never merely the cheapest.

| Level | Mechanism | Runtime Inference | When to Select |
|---|---|---:|---|
| **L0** | Trusted deterministic primitive (`swe.*`, `sci.*`, `res.*`, `infra.*`) | 0 | Exact capability exists and task requires no semantic interpretation. |
| **L1** | Verified `Active` cached CJIR harness | 0 | Matching harness passes applicability guards and dependency fingerprints. |
| **L2** | Typed DAG composition (`cjit compose`) | 0 | Task decomposes cleanly over existing L0/L1 nodes with valid types & effects. |
| **L3** | New micro-harness synthesis (sandboxed) | 1 compile pass | Economics admit (positive net savings under hazard ceiling & ski-rental gate) and `bwrap` isolation is available. |
| **L4** | Bounded host-model inference | Host turn | Narrow semantic decision, or L3 rejected by break-even economics. |
| **L5** | Frontier reasoning & independent review | Host / reviewer | Ambiguity >= 0.7, guard/verifier failure, unexpected error, security-critical or high-consequence change. |
| **ABSTAIN** | Refuse execution | 0 | Token budget exhausted on semantic or high-risk task. |

## Mandatory Escalation Triggers
Escalate immediately to L4/L5 when: preconditions or guards fail, applicability is uncertain, a verifier rejects output, dependencies changed, semantic interpretation is needed, or an unexpected error occurs.
