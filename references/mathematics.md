# Mathematical Economics & Oversight Reference

See [`research/FORMAL_MODEL.md`](../research/FORMAL_MODEL.md) and [`benchmarks/verify_math.py`](../benchmarks/verify_math.py) for complete SymPy/Z3-verified proofs.

- **Theorem 1 (Stationary Break-Even):** `delta = p_g * (m_0 - m_h - v_h - (1 - p_v) * r_rec) - g_h - mu_h`. Compile only if `delta > 0` and expected reuse `N > K_setup / delta`.
- **Theorem 2 (Nonstationary Hazard Ceiling):** Under per-use dependency invalidation probability `d`, if `delta <= d * (K_setup + kappa_inv)`, expected net savings is strictly negative for **all** `N`.
- **Theorem 3 (Online Ski-Rental Bound):** Waiting `k = floor(K_setup / delta)` cold executions before compiling guarantees competitive ratio `<= 2 - m_bar / m_0 < 2` against an offline oracle (when `delta_haz = 0` and `Delta > 0`). Pair exact Clopper-Pearson (`beta_lcb_exact`) + Garwood Poisson LCB (`poisson_lcb_exact`) using real empirical trial counts (zero fake `prior_obs`) and a consecutive-failure circuit breaker (`max_consecutive_failures = 2`).
- **Theorem 4 (Correlated Verifiers & CRC):** Joint false acceptance `e12 = e1*e2 + rho*sqrt(e1(1-e1)e2(1-e2))` collapses to `eps` as `rho -> 1`. Use heterogeneous layers (deterministic/SMT + PBT + independent semantic review). Finite-sample Conformal Risk Control (CRC) assumes exchangeability; adaptive routing & invalidation break exchangeability and require recalibration or `reject_all_required` fallback.
- **Proposition 5 (Context Submodularity):** Facility-location coverage proxy is monotone submodular, optimized greedily via CELF under hard token budget.
