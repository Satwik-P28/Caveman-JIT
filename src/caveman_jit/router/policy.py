"""Mathematical compilation economics (Theorems 1, 2, 3) and L0-L5 adaptive router."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class EconomicsEstimate:
    delta_per_use: float
    hazard_ceiling: float
    break_even_stat: float | None
    break_even_nonstat: float | None
    ski_rental_threshold: int
    expected_net_savings: float
    admit: bool
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "delta_per_use": round(self.delta_per_use, 4),
            "hazard_ceiling": round(self.hazard_ceiling, 6),
            "break_even_stat": None if self.break_even_stat is None else round(self.break_even_stat, 3),
            "break_even_nonstat": None if self.break_even_nonstat is None else round(self.break_even_nonstat, 3),
            "ski_rental_threshold": self.ski_rental_threshold,
            "expected_net_savings": round(self.expected_net_savings, 2),
            "admit": self.admit,
            "reason": self.reason,
        }


def _binom_cdf_tail(k: int, n: int, p: float) -> float:
    """Compute exact P(Bin(n, p) >= k) in pure stdlib (log-space safe for moderate n)."""
    if k <= 0:
        return 1.0
    if k > n:
        return 0.0
    if p <= 0.0:
        return 0.0
    if p >= 1.0:
        return 1.0
    log_p = math.log(p)
    log_q = math.log1p(-p)
    log_n_fact = math.lgamma(n + 1)
    total = 0.0
    for j in range(k, n + 1):
        log_pmf = log_n_fact - math.lgamma(j + 1) - math.lgamma(n - j + 1) + j * log_p + (n - j) * log_q
        total += math.exp(log_pmf)
    return min(1.0, total)


def beta_lcb_exact(alpha: float, beta: float, tail: float = 0.05) -> float:
    """Conservative one-sided Clopper-Pearson / Beta(k, n-k+1) lower bound via bisection.

    Unlike normal approximations on skewed Beta(51, 1) or Beta(5, 1), this never overestimates
    the true lower quantile.
    """
    k = max(0, int(math.floor(alpha - 1.0)))
    f = max(0, int(math.ceil(beta - 1.0)))
    n = k + f
    if n == 0 or k == 0:
        return 0.0
    if f == 0:
        # Exact Beta(k, 1) lower tail quantile: tail^(1/k)
        return tail ** (1.0 / k)
    lo, hi = 0.0, 1.0
    for _ in range(52):
        mid = 0.5 * (lo + hi)
        if _binom_cdf_tail(k, n, mid) < tail:
            lo = mid
        else:
            hi = mid
    return lo


# Backwards-compatible alias kept pointing to the conservative exact bound
beta_lcb_normal_approx = beta_lcb_exact


def _poisson_cdf_tail(k: int, lam: float) -> float:
    """Compute exact P(Pois(lam) >= k) = 1 - sum_{i=0}^{k-1} exp(-lam) * lam^i / i!"""
    if k <= 0:
        return 1.0
    if lam <= 0.0:
        return 0.0
    log_lam = math.log(lam)
    cdf_below = 0.0
    for i in range(k):
        cdf_below += math.exp(-lam + i * log_lam - math.lgamma(i + 1))
    return max(0.0, min(1.0, 1.0 - cdf_below))


def poisson_lcb_exact(observed_count: float, tail: float = 0.05) -> float:
    """Garwood (1936) exact Poisson lower confidence limit on mean rate lambda given observed count k.

    Solves P(Pois(lambda) >= k) = tail via bisection (equivalently 0.5 * chi2_{2k, tail}),
    avoiding asymptotic normal-approximation distortion at small counts k.
    """
    k = int(math.floor(observed_count))
    if k <= 0:
        return 0.0
    t = max(1e-12, min(0.5, tail))
    if k == 1:
        # P(Pois(lam) >= 1) = 1 - exp(-lam) = tail => lam = -ln(1 - tail)
        return -math.log1p(-t)
    lo, hi = 0.0, float(k)
    for _ in range(52):
        mid = 0.5 * (lo + hi)
        if _poisson_cdf_tail(k, mid) < t:
            lo = mid
        else:
            hi = mid
    return lo


# Backwards-compatible alias pointing to exact Garwood Poisson LCB
_poisson_lcb_approx = poisson_lcb_exact


def evaluate_compilation_economics(
    *,
    m0: float,
    m_h: float,
    k_setup: float,
    v_h: float = 0.0,
    g_h: float = 0.0,
    mu_h: float = 0.0,
    r_rec: float | None = None,
    kappa_inv: float = 0.0,
    p_g: float = 0.95,
    p_v: float = 0.95,
    invalidation_hazard: float = 0.01,
    expected_uses: float = 5.0,
    observed_cold_runs: int | None = None,
    use_robust_lcb: bool = False,
    prior_obs: float = 0.0,
    observed_pg: tuple[int, int] | None = None,
    observed_pv: tuple[int, int] | None = None,
    observed_uses_count: float | None = None,
    eta: float = 0.15,
) -> EconomicsEstimate:
    """Evaluate Theorems 1-3 for admitting a candidate harness compilation.

    When `use_robust_lcb=True`, does NOT fabricate pseudo-observations by default
    (`prior_obs=0.0`): unless real observed trial counts (`observed_pg`, `observed_pv`)
    or explicit `prior_obs > 0` are supplied, exact Clopper-Pearson returns 0.0 and refuses
    ungrounded synthesis.
    """
    if r_rec is None:
        r_rec = m0
    if use_robust_lcb:
        tail = eta / 3.0
        if observed_pg is not None:
            pg_ok, pg_fail = max(0, int(observed_pg[0])), max(0, int(observed_pg[1]))
            p_g_eff = beta_lcb_exact(pg_ok + 1.0, pg_fail + 1.0, tail)
        elif prior_obs > 0.0:
            p_g_eff = beta_lcb_exact(p_g * prior_obs + 1.0, (1.0 - p_g) * prior_obs + 1.0, tail)
        else:
            p_g_eff = 0.0

        if observed_pv is not None:
            pv_ok, pv_fail = max(0, int(observed_pv[0])), max(0, int(observed_pv[1]))
            p_v_eff = beta_lcb_exact(pv_ok + 1.0, pv_fail + 1.0, tail)
        elif prior_obs > 0.0:
            p_v_eff = beta_lcb_exact(p_v * prior_obs + 1.0, (1.0 - p_v) * prior_obs + 1.0, tail)
        else:
            p_v_eff = 0.0

        u_count = observed_uses_count if observed_uses_count is not None else expected_uses
        n_eff_horizon = poisson_lcb_exact(u_count, tail)
    else:
        p_g_eff = p_g
        p_v_eff = p_v
        n_eff_horizon = max(0.0, expected_uses)

    # Theorem 1: expected per-use net savings
    delta = p_g_eff * (m0 - m_h - v_h - (1.0 - p_v_eff) * r_rec) - g_h - mu_h
    hazard_ceil = delta / max(1e-9, k_setup + kappa_inv) if delta > 0 else 0.0

    if delta <= 0:
        return EconomicsEstimate(
            delta_per_use=delta,
            hazard_ceiling=0.0,
            break_even_stat=None,
            break_even_nonstat=None,
            ski_rental_threshold=10**9,
            expected_net_savings=-k_setup,
            admit=False,
            reason="theorem1_negative_delta",
        )

    n_stat = k_setup / delta
    ski_k = max(0, math.floor(k_setup / delta))
    d = max(0.0, min(1.0, invalidation_hazard))

    # Theorem 2: hazard ceiling & nonstationary break-even (handling d == 0 and d == 1 explicitly)
    if d >= 1.0:
        net = (delta - k_setup - kappa_inv) if n_eff_horizon >= 1.0 else -k_setup
        n_nonstat = 1.0 if delta > (k_setup + kappa_inv) else None
        if n_nonstat is None:
            return EconomicsEstimate(
                delta_per_use=delta,
                hazard_ceiling=hazard_ceil,
                break_even_stat=n_stat,
                break_even_nonstat=None,
                ski_rental_threshold=ski_k,
                expected_net_savings=-k_setup,
                admit=False,
                reason="theorem2_hazard_ceiling_exceeded",
            )
    elif d > 0.0:
        if delta <= d * (k_setup + kappa_inv):
            return EconomicsEstimate(
                delta_per_use=delta,
                hazard_ceiling=hazard_ceil,
                break_even_stat=n_stat,
                break_even_nonstat=None,
                ski_rental_threshold=ski_k,
                expected_net_savings=-k_setup,
                admit=False,
                reason="theorem2_hazard_ceiling_exceeded",
            )
        ratio = (d * k_setup) / (delta - d * kappa_inv)
        n_nonstat = math.log1p(-ratio) / math.log1p(-d)
        q = -math.expm1(n_eff_horizon * math.log1p(-d))
        net = q * (delta / d - kappa_inv) - k_setup
    else:
        n_nonstat = n_stat
        net = n_eff_horizon * delta - k_setup

    # Theorem 3: Online ski-rental wait rule when caller tracks cold observations
    if observed_cold_runs is not None and observed_cold_runs < ski_k:
        return EconomicsEstimate(
            delta_per_use=delta,
            hazard_ceiling=hazard_ceil,
            break_even_stat=n_stat,
            break_even_nonstat=n_nonstat,
            ski_rental_threshold=ski_k,
            expected_net_savings=net,
            admit=False,
            reason=f"theorem3_ski_rental_wait:{observed_cold_runs}<{ski_k}",
        )

    admit = net > 0.0
    reason = "admit_positive_expected_net_savings" if admit else "insufficient_expected_reuse"
    return EconomicsEstimate(
        delta_per_use=delta,
        hazard_ceiling=hazard_ceil,
        break_even_stat=n_stat,
        break_even_nonstat=n_nonstat,
        ski_rental_threshold=ski_k,
        expected_net_savings=net,
        admit=admit,
        reason=reason,
    )


def evaluate_cache_aware_economics(
    *,
    prefix_tokens: float,
    uncached_in_0: float,
    out_0: float,
    turns_0: float,
    summary_in_h: float,
    out_h: float,
    turns_h: float,
    k_setup: float,
    v_h: float = 0.0,
    c_read: float = 0.10,
    c_write: float = 1.0,
    c_out: float = 5.0,
    breaks_prefix_cache: bool = False,
    invalidation_hazard: float = 0.02,
    expected_uses: float = 5.0,
    use_robust_lcb: bool = True,
    prior_obs: float = 0.0,
) -> dict[str, Any]:
    """Compute KV-cache-aware compilation economics grounded in TurnCost & CAPC.

    Distinguishes cached prefix reads (`c_read`) from uncached prompt writes (`c_write`),
    generated output tokens (`c_out`), eliminated turn overhead, and cache-break penalties.
    """
    m0_eff = max(1e-9, prefix_tokens * c_read * turns_0 + uncached_in_0 * c_write + out_0 * c_out)
    m_h_eff = max(0.0, prefix_tokens * c_read * turns_h + summary_in_h * c_write + out_h * c_out)
    turn_savings = max(0.0, (turns_0 - turns_h) * prefix_tokens * c_read)
    cache_break_penalty = (c_write - c_read) * prefix_tokens if breaks_prefix_cache else 0.0
    k_eff = k_setup * c_write + v_h * c_write + cache_break_penalty
    econ = evaluate_compilation_economics(
        m0=m0_eff,
        m_h=m_h_eff,
        k_setup=k_eff,
        invalidation_hazard=invalidation_hazard,
        expected_uses=expected_uses,
        use_robust_lcb=use_robust_lcb,
        prior_obs=prior_obs,
    )
    return {
        "m0_effective_units": round(m0_eff, 3),
        "mh_effective_units": round(m_h_eff, 3),
        "turn_elimination_savings_units": round(turn_savings, 3),
        "cache_break_penalty_units": round(cache_break_penalty, 3),
        "effective_cost_ratio": round(m_h_eff / m0_eff, 4),
        "economics": econ.to_dict(),
        "admit": econ.admit,
        "reason": econ.reason,
    }


def route_task(
    task: dict[str, Any],
    *,
    matched_primitives: list[str] | None = None,
    matched_harnesses: list[dict[str, Any]] | None = None,
    sandbox_available: bool = True,
    token_budget_remaining: float | None = None,
    policy_mode: str = "conservative",
    bandit: Any = None,
) -> dict[str, Any]:
    """Select the lowest sufficient execution level across BYPASS / L0-L5 (or ABSTAIN).

    Exposes unified 6-action `policy_action` (`direct_model`, `native_tool`, `harness_reuse`,
    `compose`, `compile`, `escalate`), cache-aware economic thresholds, context-window
    pressure awareness, and optional conservative contextual bandit mediation.
    """
    matched_primitives = matched_primitives or []
    matched_harnesses = matched_harnesses or []

    requires_semantic = bool(task.get("requires_semantic", False))
    high_consequence = task.get("risk_level", "low") in {"high", "security_critical"}
    guard_failed = bool(task.get("guard_failed", False))
    verifier_rejected = bool(task.get("verifier_rejected", False))
    unexpected_failure = bool(task.get("unexpected_failure", False))
    ambiguity = float(task.get("ambiguity", 0.0))
    requires_independent_review = bool(task.get("requires_independent_review", False))
    can_compose = bool(task.get("composable_primitives", False))
    expected_uses = float(task.get("expected_uses", 1.0))
    observed_cold_runs = (
        int(task["observed_cold_runs"]) if task.get("observed_cold_runs") is not None else None
    )
    invalidation_hazard = float(task.get("invalidation_hazard", 0.02))
    m0 = float(task.get("cold_tokens_est", 2000.0))
    k_setup = float(task.get("compile_tokens_est", 1800.0)) + float(task.get("compile_verify_tokens_est", 0.0))
    is_trivial = bool(task.get("trivial", False))
    context_pressure = float(task.get("context_pressure", 0.0))
    uncertain_app = bool(task.get("uncertain_applicability", False)) or (
        float(task.get("applicability_uncertainty", 0.0)) >= 0.5
    )
    active_matches = [h for h in matched_harnesses if h.get("state") == "Active"]

    # Hard budget abstention check
    if token_budget_remaining is not None and token_budget_remaining <= 0 and (requires_semantic or high_consequence):
        return {
            "level": "ABSTAIN",
            "policy_action": "escalate",
            "action": "abstain_budget_exhausted",
            "reason": "remaining_token_budget_exhausted_for_semantic_or_high_risk_task",
            "requires_host_escalation": True,
        }

    # Mandatory L5 escalations
    if requires_independent_review or high_consequence or unexpected_failure or ambiguity >= 0.7:
        return {
            "level": "L5",
            "policy_action": "escalate",
            "action": "frontier_reasoning_and_review",
            "reason": "high_risk_or_ambiguous_or_unexpected_failure_or_review_required",
            "requires_host_escalation": True,
        }

    # Conservative trivial-task bypass: do not pay Caveman JIT overhead on tiny one-off tasks
    if (
        policy_mode == "conservative"
        and not guard_failed
        and not verifier_rejected
        and not active_matches
        and not matched_harnesses
        and (
            is_trivial
            or (
                not requires_semantic
                and not matched_primitives
                and not can_compose
                and expected_uses <= 1.0
                and m0 < 600.0
                and context_pressure < 0.7
            )
        )
    ):
        return {
            "level": "BYPASS",
            "policy_action": "direct_model",
            "action": "bypass_cjit_direct_host",
            "reason": "trivial_or_low_overhead_task_skip_runtime",
            "bypass_cjit": True,
            "requires_host_escalation": True,
        }

    # Deterministic L0/L1/L2/L3 path when semantic interpretation is NOT required
    if not requires_semantic and not guard_failed and not verifier_rejected:
        if matched_primitives:
            return {
                "level": "L0",
                "policy_action": "native_tool",
                "action": "execute_primitive",
                "target": matched_primitives[0],
                "reason": "trusted_deterministic_primitive_sufficient",
                "requires_host_escalation": False,
                "est_runtime_tokens": 0,
            }
        if active_matches:
            return {
                "level": "L1",
                "policy_action": "harness_reuse",
                "action": "execute_verified_harness",
                "target": active_matches[0]["harness_id"],
                "reason": "verified_active_harness_cache_hit",
                "requires_host_escalation": False,
                "est_runtime_tokens": 0,
            }
        if can_compose:
            return {
                "level": "L2",
                "policy_action": "compose",
                "action": "compose_typed_dag",
                "reason": "composable_from_existing_verified_capabilities",
                "requires_host_escalation": False,
                "est_runtime_tokens": 0,
            }

        if policy_mode == "conservative" and uncertain_app:
            return {
                "level": "L4",
                "policy_action": "direct_model",
                "action": "bounded_host_inference_no_compile",
                "reason": "l3_rejected:uncertain_applicability",
                "requires_host_escalation": True,
            }

        # Consider L3 synthesis only if OS isolation exists AND conservative bandit + economics admit
        if sandbox_available:
            bandit_diag = None
            if bandit is not None:
                bandit_diag = bandit.select_action(
                    task,
                    has_prim=bool(matched_primitives),
                    has_active=bool(active_matches),
                    sandbox_available=sandbox_available,
                )
                if bandit_diag["circuit_open"]:
                    return {
                        "level": "L4",
                        "policy_action": "direct_model",
                        "action": "bounded_host_inference_no_compile",
                        "reason": "l3_rejected:bandit_shift_circuit_open",
                        "bandit": bandit_diag,
                        "requires_host_escalation": True,
                    }

            if task.get("cache_model") and isinstance(task["cache_model"], dict):
                cm = task["cache_model"]
                cache_eval = evaluate_cache_aware_economics(
                    prefix_tokens=float(cm.get("prefix_tokens", 2000.0)),
                    uncached_in_0=float(cm.get("uncached_in_0", m0)),
                    out_0=float(cm.get("out_0", 250.0)),
                    turns_0=float(cm.get("turns_0", 3.0)),
                    summary_in_h=float(cm.get("summary_in_h", 80.0)),
                    out_h=float(cm.get("out_h", 40.0)),
                    turns_h=float(cm.get("turns_h", 1.0)),
                    k_setup=k_setup,
                    v_h=float(task.get("verify_tokens_est", 100.0)),
                    breaks_prefix_cache=bool(cm.get("breaks_prefix_cache", False)),
                    invalidation_hazard=invalidation_hazard,
                    expected_uses=expected_uses,
                    use_robust_lcb=bool(task.get("robust_lcb", False)),
                    prior_obs=float(task.get("prior_obs", 0.0)),
                )
                admit = cache_eval["admit"]
                econ_dict = cache_eval["economics"]
                reason = cache_eval["reason"]
            else:
                obs_pg = tuple(task["observed_pg"]) if task.get("observed_pg") is not None else None
                obs_pv = tuple(task["observed_pv"]) if task.get("observed_pv") is not None else None
                obs_uses = task.get("observed_uses_count")
                use_lcb = bool(task.get("robust_lcb", False))
                econ = evaluate_compilation_economics(
                    m0=m0,
                    m_h=float(task.get("warm_tokens_est", 150.0)),
                    k_setup=k_setup,
                    v_h=float(task.get("verify_tokens_est", 100.0)),
                    kappa_inv=float(task.get("kappa_inv", 0.0)),
                    invalidation_hazard=invalidation_hazard,
                    expected_uses=expected_uses,
                    observed_cold_runs=observed_cold_runs,
                    use_robust_lcb=use_lcb,
                    prior_obs=float(task.get("prior_obs", 0.0)),
                    observed_pg=obs_pg,  # type: ignore[arg-type]
                    observed_pv=obs_pv,  # type: ignore[arg-type]
                    observed_uses_count=float(obs_uses) if obs_uses is not None else None,
                )
                admit = econ.admit
                econ_dict = econ.to_dict()
                reason = econ.reason

            bandit_ok = (
                bandit_diag is None
                or bandit_diag["action"] == "compile"
                or (hasattr(bandit, "arms") and bandit.arms["compile"].pulls < 8)
            )
            if admit and bandit_ok:
                out = {
                    "level": "L3",
                    "policy_action": "compile",
                    "action": "synthesize_and_verify_harness",
                    "reason": reason,
                    "economics": econ_dict,
                    "requires_host_escalation": True,
                }
                if bandit_diag is not None:
                    out["bandit"] = bandit_diag
                return out
            out_rej = {
                "level": "L4",
                "policy_action": "direct_model",
                "action": "bounded_host_inference_no_compile",
                "reason": f"l3_rejected:{reason}",
                "economics": econ_dict,
                "requires_host_escalation": True,
            }
            if bandit_diag is not None:
                out_rej["bandit"] = bandit_diag
            return out_rej

    if guard_failed or verifier_rejected:
        return {
            "level": "L5",
            "policy_action": "escalate",
            "action": "deoptimize_and_escalate",
            "reason": "guard_or_verifier_failure_requires_diagnosis",
            "requires_host_escalation": True,
        }

    return {
        "level": "L4",
        "policy_action": "direct_model",
        "action": "bounded_host_inference",
        "reason": "bounded_semantic_decision_required",
        "requires_host_escalation": True,
    }
