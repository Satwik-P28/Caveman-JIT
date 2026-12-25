# Caveman JIT: Formal Mathematical Model & Verified Results

All theorems, closed-form thresholds, limits, and counterexamples below are **machine-checked** by [`benchmarks/verify_math.py`](../benchmarks/verify_math.py) using **SymPy** (exact symbolic algebra) and **Z3** (SMT verification).

---

## 1. Formulation 1: Vector-Budget Safety-Constrained CMDP

Model an agentic session over task horizon $t = 0, \dots, T-1$ as a Constrained Markov Decision Process (CMDP; Altman 1999) with state:
$$s_t = (\tau_t, \mathcal{E}_t, \mathcal{R}_t, c_t, \mathbf{B}_t, \mathcal{D}_t, \nu_t, u_t, \mathcal{H}_t)$$
comprising task specification $\tau_t$, collected evidence $\mathcal{E}_t$, capability registry $\mathcal{R}_t$, active context $c_t$, **vector of remaining resource budgets**:
$$\mathbf{B}_t = \big(B_t^{\text{tok\_in}},\, B_t^{\text{tok\_out}},\, B_t^{\text{cpu}},\, B_t^{\text{mem}},\, B_t^{\text{lat}},\, B_t^{\text{usd}}\big) \in \mathbb{R}_{\ge 0}^6,$$
dependency fingerprints $\mathcal{D}_t$, verification status $\nu_t$, uncertainty estimate $u_t$, and execution history $\mathcal{H}_t$.

The action space is:
$$\mathcal{A} = \{\text{L0\_PRIM}, \text{L1\_HARNESS}, \text{L2\_COMPOSE}, \text{L3\_SYNTH}, \text{VERIFY}, \text{RETRIEVE}, \text{L4\_MODEL}, \text{L5\_FRONTIER}, \text{RETRY}, \text{ABSTAIN}\}.$$

**Optimization Problem (No Unjustified Scalarization):**
$$\max_{\pi} \; \mathbb{E}_\pi\!\left[\sum_{t=0}^{T-1} U(s_t, a_t)\right]$$
subject to:
1. **Per-resource hard budgets:** $\mathbb{E}_\pi\!\left[\sum_t c_t^{(r)}(s_t, a_t)\right] \le B_0^{(r)}$ for each $r \in \{\text{tok\_in}, \text{tok\_out}, \text{cpu}, \text{mem}, \text{lat}, \text{usd}\}$.
2. **Hard capability security constraint (pathwise):** $\Pr_\pi(\text{SecViol}) = 0$ (never traded off against efficiency).
3. **Risk-bounded false acceptance:** $\mathbb{E}_\pi[\text{FalseAccept}] \le \alpha_{\text{risk}}$.

**Pareto Dominance:** Policy $\pi_1 \succ_P \pi_2$ iff $\pi_1$ is no worse on every metric $(U, -C^{\text{tok\_in}}, -C^{\text{tok\_out}}, -C^{\text{cpu}}, -C^{\text{lat}})$ and strictly better on at least one. Caveman JIT reports separate resource ledgers and Pareto frontiers rather than forcing arbitrary exchange rates.

**Lowest-Sufficient-Level Routing:** Select the minimum level $\ell \in \{0, 1, 2, 3, 4, 5\}$ satisfying task requirements, guard validity, security policy, and risk threshold $\alpha_{\text{risk}}$ — **never** merely the cheapest level.

---

## 2. Theorem 1: Stationary Break-Even with Guard & Recovery Overhead

For a candidate harness $h$ replacing cold execution cost $m_0$ (in a single chosen resource channel, typically total inference tokens):
- Setup cost: $K_{\text{setup}}(h) = k_{\text{comp}}(h) + k_{\text{ver}}(h) + k_{\text{reg}}(h) > 0$.
- Guard pass probability: $p_g \in [0, 1]$; guard evaluation cost: $g_h \ge 0$; amortized maintenance: $\mu_h \ge 0$.
- Conditional on guard pass: warm execution cost $m_h \ge 0$, verification cost $v_h \ge 0$, execution success probability $p_v \in [0, 1]$, recovery cost on failure $r_{\text{rec}} \ge 0$.
- On guard miss (prob $1 - p_g$), fall back to cold execution $m_0$.

**Expected per-invocation net savings:**
$$\Delta(h) = m_0 - \big[g_h + \mu_h + p_g\big(m_h + v_h + (1 - p_v)r_{\text{rec}}\big) + (1 - p_g)m_0\big] = p_g\big(m_0 - m_h - v_h - (1 - p_v)r_{\text{rec}}\big) - g_h - \mu_h.$$

**Statement:** Under stationary i.i.d. invocations over horizon $N \in \mathbb{N}$:
- If $\Delta(h) > 0$, compiling achieves strictly positive total expected savings iff $N > N^\star_{\text{stat}}(h) := \frac{K_{\text{setup}}(h)}{\Delta(h)}$.
- If $\Delta(h) \le 0$, compiling yields non-positive expected savings for **all** $N \in \mathbb{N}$ (never amortizes).

### Counterexample 1 (Ungrounded Zero-Shot Synthesis Failure)
Motivated qualitatively by SkillCache (`arXiv:2611.10022`, which reports `1.34x` direct tokens including compile on failed zero-shot programs), take illustrative parameters $m_0 = 1000$, $p_g = 1.0$, $m_h = 200$, $v_h = 50$, $p_v = 0.40$ (60% brittle runtime assumptions), total recovery cost $r_{\text{rec}} = 1350$, $g_h = 10$, $\mu_h = 0$:
$$\Delta(h) = 1.0 \cdot (1000 - 200 - 50 - 0.60 \cdot 1350) - 10 = -70 < 0.$$
Therefore compiling loses tokens on every single reuse regardless of $N$.

---

## 3. Theorem 2: Nonstationary Dependency Invalidation & Impossibility Ceiling

Suppose at the end of each invocation, a dependency/schema shift invalidates $h$ independently with hazard probability $\delta \in (0, 1)$, incurring invalidation/cleanup cost $\kappa_{\text{inv}} \ge 0$ when invalidated.

For $N$ total invocations within one compilation epoch (truncated by invalidation at geometric time $\tau \sim \text{Geom}(\delta)$), the expected number of valid uses before invalidation or horizon end is:
$$N_{\text{eff}}(N, \delta) = \sum_{t=0}^{N-1} (1 - \delta)^t = \frac{1 - (1 - \delta)^N}{\delta} < \frac{1}{\delta}.$$

Accounting for setup cost $K_{\text{setup}}$ and expected invalidation cost $\Pr(\tau \le N)\,\kappa_{\text{inv}} = \big(1 - (1-\delta)^N\big)\kappa_{\text{inv}}$:
$$\mathbb{E}[\text{Net}(N, \delta)] = \frac{1 - (1 - \delta)^N}{\delta}\,\Delta(h) - K_{\text{setup}} - \big(1 - (1 - \delta)^N\big)\kappa_{\text{inv}} = \big(1 - (1 - \delta)^N\big)\!\left(\frac{\Delta(h)}{\delta} - \kappa_{\text{inv}}\right) - K_{\text{setup}}.$$

**Part A (Hazard Ceiling Impossibility):**
Since $0 \le 1 - (1-\delta)^N < 1$ for all $N \in \mathbb{N}$:
$$\Delta(h) \le \delta(K_{\text{setup}} + \kappa_{\text{inv}}) \implies \mathbb{E}[\text{Net}(N, \delta)] < 0 \quad \forall N \in \mathbb{N}.$$
No horizon $N$ can amortize compilation when dependency churn exceeds $\delta_{\max} = \frac{\Delta(h)}{K_{\text{setup}} + \kappa_{\text{inv}}}$.

**Part B (Closed-Form Break-Even & Stationary Limit):**
When $\Delta(h) > \delta(K_{\text{setup}} + \kappa_{\text{inv}})$, $\mathbb{E}[\text{Net}(N, \delta)] > 0$ iff:
$$N > N^\star_{\text{nonstat}}(h) = \frac{\ln\!\left(1 - \frac{\delta K_{\text{setup}}}{\Delta(h) - \delta \kappa_{\text{inv}}}\right)}{\ln(1 - \delta)},$$
and as $\delta \to 0^+$:
$$\lim_{\delta \to 0^+} N^\star_{\text{nonstat}}(h) = \frac{K_{\text{setup}}}{\Delta(h)} = N^\star_{\text{stat}}(h).$$

---

## 4. Theorem 3: Online JIT Ski-Rental Competitive Bound & Bayesian LCB Admission

When the true future reuse count $N \in \mathbb{N}$ is unknown online:
Let $s = m_0 - \bar{m} > 0$ be per-invocation savings where $\bar{m} = m_0 - \Delta(h) \in [0, m_0)$, and let $k^\star = \lfloor K_{\text{setup}} / s \rfloor \ge 0$ be the deterministic ski-rental threshold (execute cold on runs $1, \dots, k^\star$, compile before run $k^\star + 1$ paying $K_{\text{setup}}$, then execute warm on runs $k^\star + 1, \dots, N$).

Compare $\text{Cost}_{\text{ALG}}(N)$ with the omniscient offline oracle $\text{OPT}(N) = \min\big(N m_0,\; K_{\text{setup}} + N \bar{m}\big)$:
- **Case 1 ($N \le k^\star$):** Since $N s \le k^\star s \le K_{\text{setup}}$, $\text{OPT}(N) = N m_0 = \text{Cost}_{\text{ALG}}(N)$ (ratio $= 1$).
- **Case 2 ($N \ge k^\star + 1$):** Since $(k^\star + 1)s > K_{\text{setup}}$, $\text{OPT}(N) = K_{\text{setup}} + N \bar{m}$, and:
  $$\frac{\text{Cost}_{\text{ALG}}(N)}{\text{OPT}(N)} = \frac{k^\star s + K_{\text{setup}} + N \bar{m}}{K_{\text{setup}} + N \bar{m}} \le 1 + \frac{K_{\text{setup}}}{K_{\text{setup}} + (K_{\text{setup}}/s)\bar{m}} = 2 - \frac{\bar{m}}{m_0}.$$
  This ratio is strictly $< 2$ whenever $\bar{m} > 0$, and tightly equals $2.0$ when $\bar{m} = 0$ (e.g., $m_0 = 100, \bar{m} = 0, K_{\text{setup}} = 200, k^\star = 2, N = 3 \implies \text{ALG} = 400, \text{OPT} = 200$).
  *(Verified with Z3 over integer $k, N$ and real $m_0, \bar{m}, K_{\text{setup}}$ in `benchmarks/verify_math.py`.)*

*(Note on `SkillCache` 1-trace regime: when $K_{\text{setup}} < s$, $k^\star = 0$ compiles immediately; when $K_{\text{setup}} \in [s, 2s)$, $k^\star = 1$ matches one-trace compilation directly.)*

**Bayesian & Exact Garwood Simultaneous $(1-\eta)$-LCB Robust Admission:**
Given uncertain guard pass rate $p_g \sim \text{Beta}(\alpha_g, \beta_g)$, execution success $p_v \sim \text{Beta}(\alpha_v, \beta_v)$, and future reuse count bounded from observed reuse count $k_{\text{use}}$ via exact **Garwood (1936)** Poisson lower confidence bound $\lambda^-$ (CDF bisection solving $\Pr(\text{Pois}(\lambda^-) \ge k_{\text{use}}) = \eta/3$, yielding $\lambda^- = 0$ at $k_{\text{use}} = 0$ and $\lambda^- = -\ln(1 - \eta/3)$ at $k_{\text{use}} = 1$):
- **Zero-Pseudo-Observation Rule (Phase II Remediation):** Under `use_robust_lcb=True`, uninformative defaults use `prior_obs = 0.0` (never hallucinating `prior_obs = 20.0` synthetic successes). Without empirical trial evidence (`Beta(1, 1)` $\implies p_v^- = 0$), robust admission refuses ungrounded compilation (`BYPASS` / `L4` / `L5`) cleanly, while still evaluating conservative estimates for explicit `verification` costs (`compile_verify_tokens_est`).
- Compute exact Clopper-Pearson lower confidence bounds $p_g^-, p_v^-$ (bisection on regularized incomplete beta / binomial CDF in `router/policy.py`, never overestimating skewed Beta quantiles) and Garwood $\lambda^-$ each at tail $\eta/3$ (Bonferroni union bound), admitting only when $\mathbb{E}[\text{Net}]^-(h) > 0$.

### Counterexample 2 (Non-Exchangeable Regime Shift)
After 50 consecutive successes ($\text{Beta}(51, 1)$ posterior mean $p_v = 0.981$), an upstream dependency breaks silently so true $p_v$ drops to $0.0$. A stationary Beta posterior still reports $p_v = 0.944$ after 2 consecutive failures — failing to deoptimize. **Design response:** Pair Bayesian admission with immediate **guard-miss / consecutive-failure circuit breaking** (`max_consecutive_failures = 2` -> `Quarantined` / `Invalidated` + live dependency fingerprint hash check).

*(Machine-Checking Quantifier Scope Note: Z3 checks in [`benchmarks/verify_math.py`](../benchmarks/verify_math.py) establish **universal** validity over real/integer domains for fixed closed-form inequalities of Theorems 1–4 and Proposition 5. Statistical LCB calibration, runtime routing decisions, and Garwood/Clopper–Pearson boundary cases are verified by exact numerical checks and unit tests rather than Lean 4 interactive theorem proving.)*

---

## 5. Theorem 4: Correlated-Verifier Bound & Conformal Risk Control

**Part A (Correlation Falsifies Naive Independence):**
Let $E_1, E_2 \in \{0, 1\}$ indicate false acceptance by two verifiers with marginal rates $\epsilon_1 = \Pr(E_1=1), \epsilon_2 = \Pr(E_2=1)$ and Pearson correlation $\rho = \text{Corr}(E_1, E_2)$ within the feasible Fréchet–Hoeffding range $\max(0, \epsilon_1 + \epsilon_2 - 1) \le \epsilon_{12} \le \min(\epsilon_1, \epsilon_2)$:
$$\epsilon_{12}(\rho) = \Pr(E_1 = 1 \land E_2 = 1) = \epsilon_1 \epsilon_2 + \rho\sqrt{\epsilon_1(1-\epsilon_1)\epsilon_2(1-\epsilon_2)}.$$
When $\epsilon_1 = \epsilon_2 = \epsilon$ and $\rho = 1$ (identical blind spots across two LLM instances), $\epsilon_{12}(1) = \epsilon$, NOT $\epsilon^2$! Even at $\rho = 0.5, \epsilon = 0.10$, $\epsilon_{12} = 0.055$ ($5.5\times$ worse than naive $0.01$). Caveman JIT therefore requires **heterogeneous verification layers** (deterministic/SMT + PBT + independent semantic review) and penalizes correlated reviewers explicitly.

**Part B (Finite-Sample Conformal Risk Control; Angelopoulos et al., ICLR 2024):**
For exchangeable calibration losses $L_i(\lambda) \in [0, B]$ non-increasing in strictness (with `oversight.py` enforcing $0 \le L_i \le B$), choosing:
$$\hat{\lambda} = \inf\left\{\lambda : \frac{n}{n+1}\hat{R}_n(\lambda) + \frac{B}{n+1} \le \alpha\right\}$$
guarantees $\mathbb{E}[L_{n+1}(\hat{\lambda})] \le \alpha$ **under exchangeability** — failing gracefully to `reject_all_required` (strict conservative abstention) when no finite $\lambda$ satisfies the bound. **Crucial Limitation:** Adaptive harness reuse and selective verification create feedback loops that **violate i.i.d./exchangeability** (`oversight.py` emits an explicit non-exchangeability warning); recalibration or anytime-valid e-value extensions remain required under shifting workloads.

---

## 6. Proposition 5: Monotone Submodularity of Facility-Location Context Selection

Given universe of query-relevant atomic units $\mathcal{U}$ with weights $\mu(u, q) \ge 0$, candidate context chunks $V$, and similarity $\text{sim}(u, s) \in [0, 1]$, define the context coverage proxy:
$$F(S \mid q) = \sum_{u \in \mathcal{U}} \mu(u, q) \max_{s \in S} \text{sim}(u, s), \qquad F(\emptyset \mid q) = 0.$$
Then $F$ is **normalized, monotone non-decreasing, and submodular**:
$$F(A \cup \{x\}) - F(A) \ge F(B \cup \{x\}) - F(B) \quad \forall A \subseteq B \subseteq V, \; x \notin B.$$
Hence budgeted greedy selection (CELF lazy evaluation; Khuller et al. 1999, Leskovec et al. 2007) provides a principled, zero-inference approximation to maximize coverage under a hard token budget $B_{\text{ctx}}$. *(Caveat: $F$ is an observable lexical/structural proxy for semantic information, NOT true Shannon mutual information; evaluated empirically against 5 baselines in `benchmarks/run_all.py`.)*
