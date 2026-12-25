# CAVEMAN JIT PHASE IV: MATHEMATICAL AUDIT & COMPILATION / OVERSIGHT THEORY

**Verification Script:** [`benchmarks/verify_phase4_math.py`](../benchmarks/verify_phase4_math.py) (`ALL_PHASE4_THEOREMS_VERIFIED: OK` via SymPy + Z3)  
**Baseline Math Script:** [`benchmarks/verify_math.py`](../benchmarks/verify_math.py) (`ALL_THEOREMS_AND_Z3_PROOFS_VERIFIED: OK`)  
**Policy Rule:** Every claim distinguishes `[M]` machine-checked symbolic/SMT proofs from explicit simplifying assumptions, bounded verification domains, and failure counterexamples. Bounded SMT checks are never framed as unrestricted universal theorems when nonlinear exponentials or statistical exchangeability hypotheses are involved.

---

## Part I. Independent Audit of Existing Phase II–III Results (Theorems 1–4, Proposition 5)

| Existing Claim | Verification Method in Code | Strict Scope & Hidden Assumptions Exposed | Status After Audit |
| :--- | :--- | :--- | :--- |
| **Theorem 1** (Stationary break-even $\Delta > 0,\ N > K/\Delta$) | SymPy identity + Z3 universal real arithmetic (`Reals`) | Valid **iff** per-use costs $(m_0, m_h, v_h, g_h, \mu, r_{\text{rec}})$ and probabilities $(p_g, p_v)$ remain stationary and $q_s=1$ (synthesis always succeeds in 1 attempt, zero KV cache break). Breaks under failed-synthesis waste or prompt cache eviction (**Theorem 4.1**). | **Verified under stated stationary hypotheses** |
| **Theorem 2** (Dependency hazard ceiling $d < \Delta/(K+\kappa)$) | SymPy symbolic limit ($d \to 0^+$) + Z3 over $q = 1-(1-d)^N \in [0,1)$ | Z3 abstracts exponential survival via $q \in [0,1)$ rather than reasoning directly over real exponent $N \in \mathbb{R}_{>0}$; ignores linear growth of retrieval cost $g(M) = g_0 + \alpha M$ as the library scales (**Theorem 4.2**). | **Verified; extended in Theorem 4.2** |
| **Theorem 3** (Ski-rental ratio $\le 2 - \bar{m}/m_0$) | Z3 integer $(k, N)$ exhaustive split ($N \le k$ and $N \ge k+1$) + tightness witness at $\bar{m}=0$ | Strictly assumes $d=0$ (zero invalidation) and stationary savings $m_0 - \bar{m} > 0$. If adversary invalidates right after threshold $k+1$ ($d>0$), competitive ratio blows up; mitigated empirically by adaptive LCB shift detectors, not classical ski-rental. | **Verified only for $d=0$; breaks under $d>0$** |
| **Theorem 4** (Correlated verifiers + CRC scalar bound) | SymPy shared correlation $e_{12} = e^2 + \rho e(1-e)$ + Z3 Fréchet-Hoeffding / scalar CRC equivalence | Theorem 4A assumes equal validator marginals $e_1 = e_2 = e$ and $\rho \in [0, 1]$. Theorem 4B checks only final algebra $\frac{n}{n+1}\hat{R}_n + \frac{B}{n+1} \le \alpha$ — it does **not** prove conformal exchangeability, which adaptive harness promotion/filtering actually violates! | **Algebra exact; statistical CRC caveat explicit** |
| **Proposition 5** (Submodular facility-location selection) | Z3 pairwise diminishing-returns universal proof | Exact for cardinality budget $|S| \le B$; heuristic cost-benefit greedy approximations lose $(1 - 1/e)$ worst-case guarantee if token weights vary wildly unless dual greedy + singleton safeguard is enforced. | **Verified under unit-cost cardinality budget** |
| **Clopper-Pearson / Garwood LCB** (`router/policy.py`) | Exact bisection against binomial / Poisson tails (`verify_math.py`) | Eliminates Beta normal-approximation failure at $k=n=20$ and pseudo-observation leakage; finite $O(52 \cdot n)$ runtime assuming Bernoulli i.i.d. trials between shift resets. | **Exact finite-sample binomial/Poisson tails** |

---

## Part II. Phase IV Mathematical Contributions

### Theorem 4.1 — Risk-Constrained, Failed-Synthesis & KV-Cache-Aware Compilation Admission + Minimax Ambiguity Reduction

#### 1. Explicit Assumptions
- **A1 (Cost & Failure Decomposition):** Direct task execution incurs expected cost $c_0 \ge 0$. Compilation attempts succeed with per-trial probability $q_s \in (0, 1]$, spending $K_{\text{ok}} > 0$ on a successful synthesis+verification run, $K_{\text{fail}} \ge 0$ per failed synthesis attempt (expected waste $\frac{1-q_s}{q_s}K_{\text{fail}}$ under independent bounded/amortized attempts), plus KV prompt cache eviction surcharge $B_{\text{cache}} \ge 0$ caused by compiling/loading harness context (`K_eff := K_ok + ((1-q_s)/q_s)*K_fail + B_cache`).
- **A2 (Operational Per-Use Dynamics):** Warm execution incurs guard+retrieval cost $g(M) + \mu$, execution+verify+repair cost $c_h = m_h + v_h + (1-p_v) r_{\text{rec}}$ with guard-pass probability $p_g \in [0, 1]$ and verification-pass probability $p_v \in [0, 1]$, yielding stationary per-use operational gain $\Delta(M) = p_g(c_0 - c_h) - g(M) - \mu$.
- **A3 (Hazard & Hard Risk Tolerance):** Each invocation faces constant independent dependency hazard $d \in (0, 1)$ triggering re-verification/repair penalty $\kappa \ge 0$ (`S_N(d) = \sum_{t=0}^{N-1}(1-d)^t = \frac{1-(1-d)^N}{d}`, cumulative invalidation $Q_N(d) = d\,S_N(d) = 1 - (1-d)^N$). Hard safety tolerance forbids admitting any harness whose estimated unverified error risk $(1 - p_{\text{verify}}) L_{\text{err}} > \varepsilon_{\text{risk}}$.

#### 2. Statement & Proof
1. **Expected Net Savings & Feasibility Ceiling:** Under **A1–A3**, expected net savings over $N \in \mathbb{N}_+$ invocations before terminal failure/horizon equals:
   $$\mathbb{E}[\text{Net}(N)] = S_N(d)\,\Delta(M) - Q_N(d)\,\kappa - K_{\text{eff}} = Q_N(d)\!\left(\frac{\Delta(M)}{d} - \kappa\right) - K_{\text{eff}}.$$
   Whenever $\Delta(M) \le d\,(K_{\text{eff}} + \kappa)$, since $Q_N(d) < 1$ for every finite $N \ge 1$ and $d \in (0,1)$, $\mathbb{E}[\text{Net}(N)] < (K_{\text{eff}}) - K_{\text{eff}} = 0$: compilation is **strictly unprofitable for every finite reuse horizon $N$**. Conversely, whenever $(1 - p_{\text{verify}}) L_{\text{err}} \le \varepsilon_{\text{risk}}$ and $\Delta(M) > d\,(K_{\text{eff}} + \kappa)$, positive net return holds **iff**:
   $$N > N^* := \frac{\ln\!\left(1 - \frac{d\,K_{\text{eff}}}{\Delta(M) - d\,\kappa}\right)}{\ln(1 - d)}.$$
   *Proof:* Direct factorization using $Q_N(d) = d\,S_N(d)$ and monotonic negativity of $\ln(1-d) < 0$ solves $(1-d)^N < 1 - \frac{d K_{\text{eff}}}{\Delta(M) - d\kappa}$; verified symbolically via SymPy and over Z3 (`zs.check() == unsat`).

2. **O(1) Rectangular Minimax Corner Theorem:** For any uncertainty box $\mathcal{U} = [\underline{p}_g, \overline{p}_g] \times [\underline{p}_v, \overline{p}_v] \times [\underline{q}_s, \overline{q}_s] \times [\underline{d}, \overline{d}] \times [\underline{N}, \overline{N}] \subset [0,1]^3 \times (0,1) \times \mathbb{N}_+$ with $c_0 \ge c_h$ and $\Delta(\cdot) \ge 0,\ \kappa \ge 0$:
   - Every term $(1-d)^t$ is strictly decreasing in $d \in (0,1)$, so $S_N(d) = \sum_{t=0}^{N-1}(1-d)^t$ decreases monotonically in $d$; simultaneously $-Q_N(d)\kappa = -\kappa(1 - (1-d)^N)$ strictly decreases in $d$.
   - $\Delta(M)$ increases in $p_g, p_v$, while $-K_{\text{eff}}$ increases in $q_s$.
   Therefore the adversarial minimax objective
   $$\min_{(p_g, p_v, q_s, d, N) \in \mathcal{U}} \mathbb{E}[\text{Net}(N)]$$
   attains its exact global minimum at the single deterministic corner $(\underline{p}_g, \underline{p}_v, \underline{q}_s, \overline{d}, \underline{N})$, reducible in $O(1)$ arithmetic with no inner optimization loop (Z3 verified for $N \in \{1, 2, 3, 5, 10\}$; monotonicity of finite geometric sums holds identically for all $N \ge 1$).

#### 3. Counterexample 4.1 (KV Eviction & Retry Waste)
Let $c_0 = 800,\ c_h = 200,\ p_g = 0.9 \implies \Delta = 540$, with $d = 0.1,\ K_{\text{ok}} = 1200,\ \kappa = 300$. A naive policy ignoring synthesis failure ($q_s = 0.5, K_{\text{fail}} = 1200$) and KV prefix break ($B_{\text{cache}} = 900$) forecasts $\text{Net}_{\text{naive}}(5) = +888.5 > 0$ at $N=5$ reuse calls. Accounting for true $K_{\text{eff}} = 1200 + \frac{0.5}{0.5}(1200) + 900 = 3300$, exact net utility is **$-1211.5 < 0$**, with actual break-even shifted to **$N^* \approx 9.88$**.

#### 4. Limitations & Closest Prior Art
- **Limitations:** Geometric hazard assumes independent per-step invalidation rate $d$ between shocks; bursty coordinated schema refactors violate constant-$d$ memorylessness (necessitating live `dep_fingerprint` invalidation + minimax interval $\overline{d}$). Assumes rectangular parameter uncertainty $\mathcal{U}$ rather than coupled ellipsoid ambiguity sets.
- **Comparison with Prior Art:** Extends **SkillCache** (2026) and **SIGIL** (2026) compilation thresholds beyond zero-failure deterministic replay and explicitly incorporates prompt-caching prefix penalties omitted in **FrugalGPT** (Chen et al., 2023) and **RouteLLM** (Ong et al., 2024).

---

### Theorem 4.2 — Registry Retrieval-Interference Capacity Ceiling

#### 1. Explicit Assumptions
- **A4 (Unbounded Metadata Scan Cost):** Inspired directly by inspection of `CapabilityRegistry.search()` (`store.py`, which loads and scans active entries sorted by `updated_at DESC`), suppose $M \ge 1$ active harnesses induce deterministic lookup/deserialization + guard-screening overhead $g(M) = g_0 + \alpha M$ ($\alpha > 0$, measured empirically across $M \in \{10, 50, 200, 500\}$ in Phase IV). Let baseline operational gain excluding retrieval be $\Delta_0 = p_g(c_0 - c_h) - \mu > 0$.

#### 2. Statement & Proof
Whenever retrieval latency/cost grows linearly as $g(M) = g_0 + \alpha M$ ($\alpha > 0$), net positive compilation utility ($\Delta_0 - g(M) > d(K_{\text{eff}} + \kappa)$) exists **if and only if** active library cardinality respects the finite ceiling:
$$M < M_{\max}^{\text{lin}} := \frac{\Delta_0 - d\,(K_{\text{eff}} + \kappa) - g_0}{\alpha}.$$
For any $M \ge M_{\max}^{\text{lin}}$, $\mathbb{E}[\text{Net}(N)] < 0$ uniformly across **all** horizons $N \ge 1$ (`Z3 check == unsat`). Moreover, when broad lexical queries truncate to the top-$K$ most recent entries amid $M-1$ irrelevant active harnesses (`updated_at DESC`), recall drops to $\le K/M \to 0$ unless queries include exact structural filters or retrieval enforces relevance ranking + periodic pruning of redundant/unused harnesses.

#### 3. Counterexample & Empirical Validation
With $\Delta_0 = 400,\ d = 0.05,\ K_{\text{eff}} + \kappa = 2000 \implies \text{drift budget} = 300$: if unpruned bloat drives serialization+screening overhead $\alpha M \ge 300$, lifelong registry growth guarantees strictly negative marginal return even as $N \to \infty$. In our live SQLite benchmark (`benchmarks/phase4_lifecycle_and_learning.py`), expanding $M$ from $10 \to 500$ raised `search()` broad scan $p_{50}$ by $\sim 50\times$ linearly and dropped broad top-5 recency recall from $1.00 \to 0.00$ once $>5$ newer distractors shared a lexical stem.

#### 4. Limitations & Closest Prior Art
- **Limitations:** Indexed/FTS5 SQL queries (`LIMIT K`) replace $\alpha M$ with sublinear lookup cost (leaving relevance interference and context-budget limits as the tighter bottleneck).
- **Comparison with Prior Art:** Provides a formal economic explanation for negative skill-scaling findings reported in **SkillsBench** / **Voyager** / **Agent Workflow Memory** ablations, where accumulating unpruned libraries degrades net utility despite zero execution bugs.

---

### Theorem 4.3 — Hard-Budget Minimax Oversight Under Correlated Shared-Shock Verifiers

#### 1. Explicit Assumptions
- **A5 (Equicorrelated Shared-Shock Model):** Consider a harness with unknown defect probability $\pi \in (0, 1]$ and defect escape loss $L_{\text{esc}} > 0$. An optional deterministic/SMT check $D$ costs $c_D > 0$ and misses a real defect independently with rate $\beta_D \in (0, 1]$ ($\beta_D = 1$ if omitted; $\beta_D \ll 1$ when formal contracts apply). We may invoke $k \in \{0, 1, \dots\}$ homogeneous semantic/LLM validators $V_1, \dots, V_k$ each costing $c_V > 0$ with marginal defect-miss probability $\beta_V \in (0, 1)$. Under an exchangeable shared blind-spot shock with weight $\rho \in [0, 1)$, with probability $\rho$ all $k$ validators suffer the identical failure indicator $X_{\text{common}} \sim \text{Bernoulli}(\beta_V)$, and with probability $1 - \rho$ they fail conditionally independently at rate $\beta_V$. Total verification spend must satisfy a hard budget $c_D \mathbf{1}_D + k c_V \le B$.

#### 2. Statement & Proof
1. **Exact Pairwise Correlation = $\rho$:** SymPy algebra confirms $\mathbb{P}(Y_i = 1) = \rho\beta_V + (1-\rho)\beta_V = \beta_V$ identically for every validator $i$, and $\text{Corr}(Y_i, Y_j) = \frac{\rho\beta_V + (1-\rho)\beta_V^2 - \beta_V^2}{\beta_V(1-\beta_V)} = \rho$ cleanly for all $i \ne j$.
2. **Irreducible Homogeneous Blind-Spot Floor:** Under unanimous/AND-gate failure ($D$ misses AND all $k$ validators miss), the joint escape probability is
   $$P_{\text{miss}}(k) = \beta_D^{\mathbf{1}_D}\Bigl(\rho\beta_V + (1-\rho)\beta_V^k\Bigr) \xrightarrow{k \to \infty} \beta_D^{\mathbf{1}_D}\rho\beta_V > 0 \quad (\text{whenever } \rho > 0).$$
   Multiplying homogeneous LLM reviewers cannot drive escape risk below $\rho\beta_V$, explicitly invalidating naive $\beta_V^k$ product claims!
3. **Discrete Convexity & Exact Hard-Budget Optimum $k^*$:** Total expected oversight cost $J(k) = c_D \mathbf{1}_D + k c_V + \pi L_{\text{esc}} \beta_D^{\mathbf{1}_D} (\rho\beta_V + (1-\rho)\beta_V^k)$ has discrete forward difference
   $$J(k+1) - J(k) = c_V - \pi L_{\text{esc}} \beta_D^{\mathbf{1}_D} (1-\rho)(1-\beta_V)\beta_V^k,$$
   which increases strictly monotonically in $k$ (`Z3 check == unsat` for any inversion). Therefore $J(k)$ is strictly discrete-convex, and the exact budget-feasible global optimum is closed-form:
   $$k^* = \min\!\left(\left\lfloor \frac{B - c_D \mathbf{1}_D}{c_V} \right\rfloor,\ \max\!\left(0,\ \left\lceil \frac{\ln\!\left(\frac{c_V}{\pi L_{\text{esc}} \beta_D^{\mathbf{1}_D}(1-\rho)(1-\beta_V)}\right)}{\ln \beta_V} \right\rceil\right)\right),$$
   strictly dominating redundant model panels whenever an orthogonal deterministic check reduces $\beta_D \ll 1$ at cost $c_D \lesssim c_V$.

#### 3. Quantitative Witness / Counterexample
Take $\pi = 0.1,\ L_{\text{esc}} = 1000,\ \beta_V = 0.2,\ \rho = 0.4,\ c_V = 12,\ c_D = 10,\ \beta_D = 0.05$:
- A panel of $k = 10$ homogeneous model reviewers costs $120$ units and still suffers $P_{\text{miss}} = 0.4(0.2) + 0.6(0.2^{10}) > 0.0800$.
- Pairing deterministic verification ($D$) with just $k=1$ semantic reviewer costs $22$ units ($>5\times$ cheaper) and cuts escape risk to $0.05 \times 0.2 = 0.0100$ ($>8\times$ safer).

#### 4. Limitations & Closest Prior Art
- **Limitations:** Assumes conditional independence between deterministic mechanism $D$ and semantic reviewer $V$ (valid when $D$ checks syntax/types/SMT contracts and $V$ checks natural-language intent alignment, breaks if $D$'s assertions were written with the exact same oversight blind spot as $V$!).
- **Comparison with Prior Art:** Connects classical **Kish (1965)** design-effect variance inflation under intra-cluster correlation and **Wald (1945)** truncated sequential oversight (`SPRT`) directly to hard-budget deterministic-vs-LLM verification allocation, avoiding the exchangeable calibration assumption required by **Conformal Risk Control** (Angelopoulos et al., 2024).
