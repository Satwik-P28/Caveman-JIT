# Phase II Adversarial Mathematical Audit (`ec25882` -> Phase II Remediations)

> **Human Sign-Off Status:** `PENDING_HUMAN_AND_EXTERNAL_REVIEW`
> External independent AI subagent hit third-party 5-hour quota during red-team escalation; this audit was reconstructed and adversarially tested deterministically against [`src/caveman_jit/router/policy.py`](../src/caveman_jit/router/policy.py), [`src/caveman_jit/verification/oversight.py`](../src/caveman_jit/verification/oversight.py), [`benchmarks/verify_math.py`](../benchmarks/verify_math.py), and [`research/FORMAL_MODEL.md`](FORMAL_MODEL.md).

## 1. Executive Summary of Audit Findings & Fixes

Phase II inspected every mathematical theorem, quantile approximation, Z3 check, and routing heuristic in commit `ec25882` to check **exact assumptions, quantifier scope, boundary behavior, and code-to-math parity**.

| ID | Component | Phase II Finding in `ec25882` | Severity | Remediation Applied |
|---|---|---|---|---|
| **M2-01** | [`router/policy.py`](../src/caveman_jit/router/policy.py) | `use_robust_lcb=True` silently injected **`prior_obs = 20.0`** synthetic pseudo-successes when `observed_pg` / `observed_pv` / `observed_uses_count` were omitted, making "robust" lower bounds approve completely untested zero-trial compilation. | **HIGH** | Defaulted to `prior_obs = 0.0`; zero-trial `Beta(1, 1)` gives Clopper–Pearson `beta_lcb_exact == 0.0` and refuses ungrounded compilation (`theorem1_negative_delta`), tested in [`verify_math.py`](../benchmarks/verify_math.py#L187-L193) and [`test_phase2_security_and_runtime.py`](../tests/test_phase2_security_and_runtime.py). |
| **M2-02** | [`router/policy.py`](../src/caveman_jit/router/policy.py) | Poisson reuse lower confidence bound used a heuristic normal approximation rather than exact Garwood inversion, risking miscalibration at small observed reuse counts $k \in \{0, 1, 2, \dots\}$. | **MEDIUM** | Implemented exact **Garwood (1936)** Poisson lower bound `poisson_lcb_exact(k, tail)` inverting $\Pr(\text{Pois}(\lambda) \ge k) = \text{tail}$ ($0$ at $k=0$; exact $-\ln(1-\text{tail})$ verified at $k=1$ in [`verify_math.py`](../benchmarks/verify_math.py#L179-L185)). |
| **M2-03** | [`router/policy.py`](../src/caveman_jit/router/policy.py) | No explicit `BYPASS` gate for trivial edits whose expected cost falls below skill/CLI activation overhead, plus omission of verification cost (`compile_verify_tokens_est`) and `uncertain_applicability` escalation to `L4`. | **MEDIUM** | Added `BYPASS` level when task overhead exceeds benefit, conservative `compile_verify_tokens_est` accounting inside setup cost, and `uncertain_applicability` gate routing to `L4`. Evaluated across 140 held-out routing scenarios (`conservative_v2`). |
| **M2-04** | [`verification/oversight.py`](../src/caveman_jit/verification/oversight.py) | CRC threshold selector assumed exchangeable calibration data silently, despite adaptive reuse routing and feedback creating non-exchangeable selection bias, and could return ambiguous fallback when no $\lambda$ met risk bound. | **MEDIUM** | Added explicit `reject_all_required` flag when $\alpha$ is unsatisfiable across all candidate thresholds and surfaced non-exchangeability warning under adaptive routing. |
| **M2-05** | [`benchmarks/verify_math.py`](../benchmarks/verify_math.py) | Quantifier scope between universal Z3 checks and bounded numerical/empirical checks needed explicit separation in documentation to avoid overclaiming Lean-style mechanization. | **LOW** | Clarified quantifier boundaries below and in [`FORMAL_MODEL.md`](FORMAL_MODEL.md). |

---

## 2. Theorem-by-Theorem Reconstruction & Scope Matrix

| Claim | Mathematical Statement | Z3 / SymPy Verification Scope | Limitations & Non-Claims |
|---|---|---|---|
| **Theorem 1** | $\Delta(h) = p_g(m_0 - m_h - v_h - (1-p_v)r_{\text{rec}}) - g_h - \mu_h$; positive iff $N > K_{\text{setup}}/\Delta(h)$ when $\Delta(h) > 0$. | **Universal** SymPy algebraic equivalence + **Universal** Z3 `unsat` over continuous real domain ($m_0, m_h, v_h, r_{\text{rec}}, g_h, \mu \ge 0$, $p_g, p_v \in [0,1]$, $K > 0$, $N \ge 1$). | Stationary i.i.d. single-epoch approximation; ignores dependency shift unless combined with Theorem 2. |
| **Theorem 2** | $\mathbb{E}[\text{Net}(N,\delta)] = (1 - (1-\delta)^N)(\Delta(h)/\delta - \kappa_{\text{inv}}) - K_{\text{setup}}$; negative for all $N$ if $\Delta(h) \le \delta(K_{\text{setup}} + \kappa_{\text{inv}})$. | **Universal** Z3 hazard ceiling over $q = 1 - (1-\delta)^N \in [0,1)$ + SymPy closed-form zero at $N^*$ + SymPy $\lim_{\delta\to 0^+} N^* = K/\Delta(h)$ + exact $\delta=1$ boundary. | Geometric constant hazard $\delta$ approximates bursty schema churn; requires runtime dependency hashing and consecutive-failure breakers (`Counterexample 2`). |
| **Theorem 3** | Online ski-rental $k^\star = \lfloor K_{\text{setup}} / (m_0 - \bar{m}) \rfloor$ achieves competitive ratio $\le 2 - \bar{m}/m_0$ (tight $2.0$ at $\bar{m} = 0$). | **Universal** Z3 proof over integer $k, N \ge 1$ and continuous reals ($m_0 > \bar{m} > 0$, plus boundary $\bar{m}=0$ + explicit witness `400/200 = 2.0`). | Assumes known deterministic threshold parameters ($m_0, \bar{m}, K_{\text{setup}}$). With uncertainty, exact Clopper–Pearson & Garwood LCBs (`eta/3` Bonferroni union) hold only under exchangeable trials. |
| **Theorem 4A** | Joint verifier error $\epsilon_{12}(\rho) = \epsilon_1 \epsilon_2 + \rho \sqrt{\epsilon_1(1-\epsilon_1)\epsilon_2(1-\epsilon_2)}$ within Fréchet–Hoeffding bounds; $\epsilon_{12}(1) = \epsilon$ (not $\epsilon^2$). | **Universal** Z3 proof for equal marginals $\epsilon \in (0,1), \rho \in [0,1]$ and universal Fréchet–Hoeffding inequalities. | Marginal error rates $\epsilon_i$ and correlation $\rho$ must be estimated conservatively; correlated LLM instances cannot be treated as independent. |
| **Theorem 4B** | Finite-sample Conformal Risk Control threshold $\hat{\lambda} = \inf\{\lambda : \frac{n}{n+1}\hat{R}_n(\lambda) + \frac{B}{n+1} \le \alpha\}$. | **Universal** Z3 algebraic equivalence of stopping inequality + unit checks in `oversight.py` (including `reject_all_required`). | **Exchangeability caveat:** Adaptive routing and capability reuse violate exchangeability between calibration and live runs; non-exchangeable shift invalidates finite-sample $\alpha$ guarantee without weighted/anytime-valid extensions. |
| **Prop. 5** | Facility-location surrogate $F(S \mid q) = \sum_u \mu(u, q) \max_{s \in S} \text{sim}(u, s)$ is normalized, monotone, submodular. | **Universal** Z3 proof over per-unit gain $w \cdot (\max(a, s_x) - a) \ge w \cdot (\max(b, s_x) - b) \ge 0$ for $0 \le a \le b \le 1$. | Surrogate measures lexical/term similarity, **not** true Shannon mutual information; defeated by `tfidf_semantic` on a small 6-chunk test. |

---

## 3. Empirical Comparison of Five Routing Policies (`benchmarks/phase2_baselines.py`)

Evaluated across `n = 140` synthetic workloads spanning 7 regimes (`recurring_stable`, `high_churn_shift`, `one_off_novel`, `trivial_edit`, `high_verify_cost`, `uncertain_applicability`, `security_ambiguous`, seed `20261223`, measured skill overhead `482` proxy tokens):

| Policy | Total Tokens Proxy | Delta vs `never_compile` | Safety Compliance | Key Behavior |
|---|---:|---:|---:|---|
| **`conservative_v2`** | **890,177** | **-33.67%** | **100.0%** | Bypasses `trivial_edit` (`5,373` vs `15,013`), avoids compile on `high_verify_cost` (`134,560` vs `188,385`), preserves `L5` on `security_ambiguous`. |
| `baseline_adaptive_v1` | 951,440 | -29.11% | 100.0% | Pays skill tax on trivial edits & omits verification cost check. |
| `always_compile` | 1,063,142 | -20.79% | **85.7%** | Violates `L5` security compliance; +38.5% worse on `high_churn_shift` (`364,233` vs `263,096`). |
| `fixed_threshold_n3` | 1,100,896 | -17.97% | 100.0% | Over-compiles under high dependency churn (`364,233`) & high verify cost (`188,385`). |
| `never_compile` | 1,342,097 | baseline | 100.0% | Zero synthesis savings on `recurring_stable` (`565,480` vs `65,360`). |
