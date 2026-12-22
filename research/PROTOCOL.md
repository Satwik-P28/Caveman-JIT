# Frozen Experimental Protocol (Post-Audit Rev 2 — Symmetric Physics)

**Status:** FROZEN before final re-evaluation of `benchmarks/run_all.py` (Rev 2 fixes Math Auditor C1, C2, H1, M2).

## 1. Measurement Epistemology (Zero Paid APIs)
1. **Tier 1 — Direct OS-Measured Execution:** Real execution on this Linux VM (wall time, CPU time, peak RSS, pass/fail, `bwrap` isolation, subprocess vs in-process, cross-model SQLite registry transfer & invalidation, filter byte reduction & 4/4 critical-signal preservation, e-graph vs linear DAG timing, and `N ∈ {100, 1_000, 10_000, 100_000}` throughput).
2. **Tier 2 — Frozen Trace-Proxy Policy Simulation:** Evaluates Systems A–J, 6 host integration conditions (each anchored to **its own** host vanilla baseline!), and quantitative ablations across **96 frozen tasks** (`Dev=24`, `Val=24`, `Held-Out=48`, seed `20261222`). Every policy uses the **exact same** `realize_level_execution()` physics — zero asymmetric penalties and zero accuracy bonuses exclusive to `H`.

## 2. Frozen Splits & Categories (8 categories × {3 dev, 3 val, 6 held-out})
1. `recurring_det`: `repeats=10`, `hazard=0.01`, `has_prim=True`
2. `one_off_novel`: `repeats=1`, `cold=1800..2200`, `compile=2400`, `hazard=0.02` (unfavorable to compilation — tests Theorem 1/3)
3. `high_churn_shift`: `repeats=8`, `cold=1600..1900`, `compile=2600`, `kappa_inv=400`, `hazard=0.65` (`δ > δ_max` — genuinely triggers Theorem 2 hazard ceiling!)
4. `unseen_repo_composition`: `repeats=5`, `composable=True`, `hazard=0.02`
5. `ambiguous_semantic`: `repeats=2`, `requires_semantic=True`, `ambiguity=0.80`
6. `adversarial_guard_fail`: `repeats=4`, `guard_failed=True`, `hazard=0.05`
7. `security_sensitive`: `repeats=3`, `requires_semantic=True`, `risk=security_critical`
8. `verbose_context_heavy`: `repeats=6`, `has_prim=True`, `cold=6500..8000`

## 3. Channel-Separated Cost & Statistical Analysis
- Model turns split into `input_share = 0.70`, `output_share = 0.30`. Caveman output compression applies `0.55x` strictly to the output channel (`~1.8x` output reduction per `CAVEWOMAN`, E-07). Context filtering applies `0.25x` to input on `verbose_context_heavy` and `0.85x` otherwise.
- Host catalog overhead modeled transparently: Claude Code loads description catalog (`~115` tokens); Codex >= `0.176.0` loads name-only (`~12` tokens).
- Paired 10,000-sample bootstrap 95% CIs (`seed=42`), Wilcoxon signed-rank with exact tie-variance correction (scientific notation for `p_two_sided`), and **one-sided noninferiority test** (`α = 0.05`, 90% CI lower bound `> -0.02`, NOT two-sided TOST equivalence).
