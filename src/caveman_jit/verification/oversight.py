"""Hard-budget oversight: correlated-verifier bound, SPRT stopping, and Conformal Risk Control."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any


def correlated_joint_false_accept(eps1: float, eps2: float, rho: float) -> float:
    """Theorem 4A: joint false acceptance under correlation rho (never assume rho=0 blindly)."""
    if not (0.0 <= eps1 <= 1.0 and 0.0 <= eps2 <= 1.0):
        raise ValueError("eps1 and eps2 must lie in [0, 1]")
    sd = math.sqrt(eps1 * (1.0 - eps1) * eps2 * (1.0 - eps2))
    raw = eps1 * eps2 + rho * sd
    return max(0.0, min(min(eps1, eps2), raw))


@dataclass(frozen=True)
class SPRTDecision:
    decision: str  # "accept_h0" | "accept_h1" | "continue"
    llr: float
    lower_bound: float
    upper_bound: float
    samples: int


def sprt_binary_decision(
    failures: int,
    trials: int,
    *,
    p0: float = 0.01,
    p1: float = 0.10,
    alpha: float = 0.05,
    beta: float = 0.05,
) -> SPRTDecision:
    """Wald SPRT testing H0: failure_rate <= p0 vs H1: failure_rate >= p1 (valid under iid samples)."""
    if trials < 0 or failures < 0 or failures > trials:
        raise ValueError("Invalid trials/failures counts")
    successes = trials - failures
    llr = failures * math.log(p1 / p0) + successes * math.log((1.0 - p1) / (1.0 - p0))
    upper = math.log((1.0 - beta) / alpha)
    lower = math.log(beta / (1.0 - alpha))
    if llr >= upper:
        dec = "accept_h1"
    elif llr <= lower:
        dec = "accept_h0"
    else:
        dec = "continue"
    return SPRTDecision(dec, llr, lower, upper, trials)


def conformal_risk_control_threshold(
    calib_scores_loss: list[tuple[float, float]],
    *,
    alpha: float = 0.05,
    loss_bound_b: float = 1.0,
) -> dict[str, Any]:
    """Theorem 4B (Angelopoulos et al., ICLR 2024): finite-sample CRC threshold calibration.

    calib_scores_loss: list of (risk_score_i, loss_i_if_accepted) where accepting iff risk_score <= lam
    makes loss L_i(lam) monotone non-decreasing in lam (equivalently non-increasing in strictness -lam).
    We choose the largest acceptance threshold lam whose conservative empirical risk <= alpha.
    """
    n = len(calib_scores_loss)
    if n == 0:
        return {"calibrated": False, "threshold": None, "reason": "empty_calibration_set"}
    if loss_bound_b <= 0.0:
        raise ValueError("loss_bound_b must be > 0")
    for _, loss in calib_scores_loss:
        if loss < 0.0 or loss > loss_bound_b:
            raise ValueError(f"Calibration loss {loss} outside [0, {loss_bound_b}]")
    if loss_bound_b / (n + 1) > alpha:
        return {
            "calibrated": False,
            "threshold": float("-inf"),
            "reason": f"insufficient_samples_for_alpha:B/(n+1)={loss_bound_b/(n+1):.4f}>{alpha}",
        }
    candidates = sorted({s for s, _ in calib_scores_loss})
    best_lam = float("-inf")
    best_bound = loss_bound_b / (n + 1)
    for lam in candidates:
        emp_loss = sum(loss for score, loss in calib_scores_loss if score <= lam) / n
        bound = (n / (n + 1)) * emp_loss + (loss_bound_b / (n + 1))
        if bound <= alpha:
            best_lam = lam
            best_bound = bound
    return {
        "calibrated": best_lam != float("-inf"),
        "threshold": best_lam if best_lam != float("-inf") else None,
        "risk_upper_bound": best_bound,
        "alpha": alpha,
        "n_calib": n,
    }


def allocate_verification(
    *,
    consequence: str,  # "low" | "medium" | "high" | "security_critical"
    verifier_available_smt: bool = False,
    expected_failure_cost: float = 100.0,
    verification_cost: float = 10.0,
) -> dict[str, Any]:
    """Mandatory verification for high-consequence/security ops; VOI-gated otherwise."""
    if consequence in {"high", "security_critical"}:
        layers = ["V0_syntactic", "V1_typed", "V2_contract", "V3_pbt"]
        if verifier_available_smt:
            layers.append("V4_smt")
        layers.append("V5_host_review")
        return {
            "mandatory": True,
            "layers": layers,
            "reason": f"mandatory_for_{consequence}",
        }
    if expected_failure_cost > verification_cost:
        layers = ["V0_syntactic", "V1_typed", "V2_contract", "V3_pbt"]
        if verifier_available_smt:
            layers.append("V4_smt")
        return {
            "mandatory": False,
            "layers": layers,
            "reason": "positive_value_of_information",
        }
    return {
        "mandatory": False,
        "layers": ["V0_syntactic", "V1_typed", "V2_contract"],
        "reason": "minimal_fast_check_low_consequence",
    }
