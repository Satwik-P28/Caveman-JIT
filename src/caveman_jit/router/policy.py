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


def _poisson_lcb_approx(expected_uses: float, tail: float) -> float:
    """Conservative lower confidence bound on future reuse count using Wilson-Hilferty / exact quantile."""
    if expected_uses <= 0.0:
        return 0.0
    # Standard normal z-quantile (no cap at 2.576: covers tails down to ~1e-6 via rational approx)
    t = max(1e-12, min(0.5, tail))
    x = math.sqrt(-2.0 * math.log(t))
    z = x - (2.515517 + 0.802853 * x + 0.010328 * x * x) / (
        1.0 + 1.432788 * x + 0.189269 * x * x + 0.001308 * x * x * x
    )
    return max(0.0, expected_uses - z * math.sqrt(expected_uses))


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
    prior_obs: float = 20.0,
    eta: float = 0.15,
) -> EconomicsEstimate:
    """Evaluate Theorems 1-3 for admitting a candidate harness compilation."""
    if r_rec is None:
        r_rec = m0
    if use_robust_lcb:
        tail = eta / 3.0
        p_g_eff = beta_lcb_exact(p_g * prior_obs + 1.0, (1.0 - p_g) * prior_obs + 1.0, tail)
        p_v_eff = beta_lcb_exact(p_v * prior_obs + 1.0, (1.0 - p_v) * prior_obs + 1.0, tail)
        n_eff_horizon = _poisson_lcb_approx(expected_uses, tail)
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
    # Exact ski-rental threshold k = floor(K_setup / delta) (may be 0 when K_setup < delta!)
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


def route_task(
    task: dict[str, Any],
    *,
    matched_primitives: list[str] | None = None,
    matched_harnesses: list[dict[str, Any]] | None = None,
    sandbox_available: bool = True,
    token_budget_remaining: float | None = None,
) -> dict[str, Any]:
    """Select the lowest sufficient execution level across L0-L5 (or ABSTAIN).

    Levels:
      L0: Existing trusted deterministic primitive.
      L1: Verified Active cached harness.
      L2: Typed composition of existing primitives/harnesses.
      L3: New specialized harness synthesis (only if sandbox + economics admit).
      L4: Bounded host-model inference for narrow semantic decision.
      L5: Frontier reasoning / independent expert review.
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
    k_setup = float(task.get("compile_tokens_est", 1800.0))

    # Hard budget abstention check
    if token_budget_remaining is not None and token_budget_remaining <= 0 and (requires_semantic or high_consequence):
        return {
            "level": "ABSTAIN",
            "action": "abstain_budget_exhausted",
            "reason": "remaining_token_budget_exhausted_for_semantic_or_high_risk_task",
            "requires_host_escalation": True,
        }

    # Mandatory L5 escalations
    if requires_independent_review or high_consequence or unexpected_failure or ambiguity >= 0.7:
        return {
            "level": "L5",
            "action": "frontier_reasoning_and_review",
            "reason": "high_risk_or_ambiguous_or_unexpected_failure_or_review_required",
            "requires_host_escalation": True,
        }

    # Deterministic L0 path when semantic interpretation is NOT required
    if not requires_semantic and not guard_failed and not verifier_rejected:
        if matched_primitives:
            return {
                "level": "L0",
                "action": "execute_primitive",
                "target": matched_primitives[0],
                "reason": "trusted_deterministic_primitive_sufficient",
                "requires_host_escalation": False,
                "est_runtime_tokens": 0,
            }
        active_matches = [h for h in matched_harnesses if h.get("state") == "Active"]
        if active_matches:
            return {
                "level": "L1",
                "action": "execute_verified_harness",
                "target": active_matches[0]["harness_id"],
                "reason": "verified_active_harness_cache_hit",
                "requires_host_escalation": False,
                "est_runtime_tokens": 0,
            }
        if can_compose:
            return {
                "level": "L2",
                "action": "compose_typed_dag",
                "reason": "composable_from_existing_verified_capabilities",
                "requires_host_escalation": False,
                "est_runtime_tokens": 0,
            }

        # Consider L3 synthesis only if OS isolation exists AND economics admit
        if sandbox_available:
            econ = evaluate_compilation_economics(
                m0=m0,
                m_h=float(task.get("warm_tokens_est", 150.0)),
                k_setup=k_setup,
                v_h=float(task.get("verify_tokens_est", 100.0)),
                kappa_inv=float(task.get("kappa_inv", 0.0)),
                invalidation_hazard=invalidation_hazard,
                expected_uses=expected_uses,
                observed_cold_runs=observed_cold_runs,
                use_robust_lcb=bool(task.get("robust_lcb", False)),
            )
            if econ.admit:
                return {
                    "level": "L3",
                    "action": "synthesize_and_verify_harness",
                    "reason": econ.reason,
                    "economics": econ.to_dict(),
                    "requires_host_escalation": True,
                }
            # Otherwise execute bounded host model step without compilation tax
            return {
                "level": "L4",
                "action": "bounded_host_inference_no_compile",
                "reason": f"l3_rejected:{econ.reason}",
                "economics": econ.to_dict(),
                "requires_host_escalation": True,
            }

    if guard_failed or verifier_rejected:
        return {
            "level": "L5",
            "action": "deoptimize_and_escalate",
            "reason": "guard_or_verifier_failure_requires_diagnosis",
            "requires_host_escalation": True,
        }

    return {
        "level": "L4",
        "action": "bounded_host_inference",
        "reason": "bounded_semantic_decision_required",
        "requires_host_escalation": True,
    }
