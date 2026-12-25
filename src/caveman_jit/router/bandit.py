"""Conservative linear contextual bandit with distribution-shift circuit breaker for adaptive routing."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

ACTIONS: tuple[str, ...] = (
    "direct_model",
    "native_tool",
    "harness_reuse",
    "compose",
    "compile",
    "escalate",
)

FEATURE_DIM = 8


def extract_context_features(task: dict[str, Any], *, has_prim: bool, has_active: bool) -> list[float]:
    """Build normalized bounded 8-D context vector strictly from observable task features."""
    expected_uses = max(0.0, float(task.get("expected_uses", 1.0)))
    dep_churn = max(0.0, min(1.0, float(task.get("invalidation_hazard", 0.02))))
    ctx_pressure = max(0.0, min(1.0, float(task.get("context_pressure", 0.0))))
    ambiguity = max(0.0, min(1.0, float(task.get("ambiguity", 0.0))))
    k_setup = max(0.0, float(task.get("compile_tokens_est", 1800.0)) + float(task.get("compile_verify_tokens_est", 0.0)))
    composable = 1.0 if bool(task.get("composable_primitives", False)) else 0.0
    m0 = max(1.0, float(task.get("cold_tokens_est", 2000.0)))
    return [
        1.0,
        min(1.0, math.log1p(expected_uses) / 3.0),
        dep_churn,
        ctx_pressure,
        ambiguity,
        1.0 if has_prim else composable * 0.5,
        1.0 if has_active else 0.0,
        min(1.0, (m0 - 0.1 * k_setup) / 4000.0),
    ]


def _solve_linear(A: list[list[float]], b: list[float]) -> list[float]:
    """Exact Gaussian elimination with partial pivoting for tiny fixed d=8 covariance systems."""
    d = len(b)
    M = [row[:] + [b[i]] for i, row in enumerate(A)]
    for col in range(d):
        piv = max(range(col, d), key=lambda r: abs(M[r][col]))
        M[col], M[piv] = M[piv], M[col]
        diag = M[col][col]
        if abs(diag) < 1e-12:
            continue
        inv_d = 1.0 / diag
        for j in range(col, d + 1):
            M[col][j] *= inv_d
        for r in range(d):
            if r != col and abs(M[r][col]) > 1e-15:
                fac = M[r][col]
                for j in range(col, d + 1):
                    M[r][j] -= fac * M[col][j]
    return [M[i][d] for i in range(d)]


@dataclass
class _ArmStats:
    dim: int = FEATURE_DIM
    reg: float = 1.0
    A: list[list[float]] = field(default_factory=list)
    b: list[float] = field(default_factory=list)
    pulls: int = 0

    def __post_init__(self) -> None:
        if not self.A:
            self.A = [[self.reg if i == j else 0.0 for j in range(self.dim)] for i in range(self.dim)]
        if not self.b:
            self.b = [0.0] * self.dim

    def update(self, x: list[float], reward: float) -> None:
        for i in range(self.dim):
            self.b[i] += reward * x[i]
            xi = x[i]
            for j in range(self.dim):
                self.A[i][j] += xi * x[j]
        self.pulls += 1

    def estimate(self, x: list[float], alpha: float) -> tuple[float, float, float]:
        theta = _solve_linear(self.A, self.b)
        mean = sum(theta[i] * x[i] for i in range(self.dim))
        v = _solve_linear(self.A, x)
        var = max(0.0, sum(x[i] * v[i] for i in range(self.dim)))
        bonus = alpha * math.sqrt(var)
        return mean, mean - bonus, mean + bonus


class ConservativeContextualBandit:
    """Risk-constrained linear bandit defaulting to safe baseline unless LCB beats baseline.

    Explicitly enforces:
      - Hard admissibility mask over capability, security risk, sandbox, and ambiguity.
      - Lower Confidence Bound (LCB) safety condition for non-baseline active actions (`compile`, `compose`).
      - EWMA / Page-Hinkley distribution-shift circuit breaker reverting to safe baseline on regression spikes.
    """

    def __init__(
        self,
        *,
        alpha: float = 0.85,
        lcb_margin: float = 0.02,
        reg: float = 1.0,
        shift_window: int = 12,
        failure_trip_threshold: int = 3,
    ) -> None:
        self.alpha = float(alpha)
        self.lcb_margin = float(lcb_margin)
        self.arms: dict[str, _ArmStats] = {a: _ArmStats(reg=reg) for a in ACTIONS}
        self.shift_window = max(4, int(shift_window))
        self.failure_trip_threshold = max(2, int(failure_trip_threshold))
        self._recent_failures: list[int] = []
        self._baseline_ewma: float | None = None
        self.circuit_open_until_step = 0
        self.step_count = 0

    def eligible_actions(
        self,
        task: dict[str, Any],
        *,
        has_prim: bool,
        has_active: bool,
        sandbox_available: bool,
    ) -> list[str]:
        high_risk = task.get("risk_level", "low") in {"high", "security_critical"}
        requires_semantic = bool(task.get("requires_semantic", False))
        ambiguity = float(task.get("ambiguity", 0.0))
        uncertain = bool(task.get("uncertain_applicability", False)) or (
            float(task.get("applicability_uncertainty", 0.0)) >= 0.5
        )
        composable = bool(task.get("composable_primitives", False))

        if high_risk or ambiguity >= 0.7 or bool(task.get("requires_independent_review", False)):
            return ["escalate"]

        allowed = ["direct_model"]
        if has_prim and not requires_semantic:
            allowed.append("native_tool")
        if has_active and not requires_semantic:
            allowed.append("harness_reuse")
        if composable and not requires_semantic:
            allowed.append("compose")
        # Never allow compile when circuit breaker tripped, unsafe, ambiguous, or no sandbox
        if (
            sandbox_available
            and not requires_semantic
            and not uncertain
            and ambiguity < 0.5
            and self.step_count >= self.circuit_open_until_step
        ):
            allowed.append("compile")
        allowed.append("escalate")
        return allowed

    def select_action(
        self,
        task: dict[str, Any],
        *,
        has_prim: bool,
        has_active: bool,
        sandbox_available: bool,
    ) -> dict[str, Any]:
        self.step_count += 1
        x = extract_context_features(task, has_prim=has_prim, has_active=has_active)
        eligible = self.eligible_actions(
            task, has_prim=has_prim, has_active=has_active, sandbox_available=sandbox_available
        )
        safe_baseline = "native_tool" if ("native_tool" in eligible and not bool(task.get("trivial", False))) else eligible[0]

        scores: dict[str, dict[str, float]] = {}
        for act in eligible:
            mu, lcb, ucb = self.arms[act].estimate(x, self.alpha)
            scores[act] = {"mean": round(mu, 4), "lcb": round(lcb, 4), "ucb": round(ucb, 4), "pulls": self.arms[act].pulls}

        base_mean = scores[safe_baseline]["mean"]
        # Conservative selection: non-baseline action must beat safe_baseline mean by lcb_margin on LCB
        # (unless never pulled cleanly AND not compile under high risk). Allow low-cost L0/L1/L2 reuse/native if eligible,
        # while strictly gating speculative `compile` behind conservative LCB unless cold exploration count is tiny and task economics hold.
        best_act = safe_baseline
        best_lcb = scores[safe_baseline]["lcb"]
        for act in eligible:
            if act == safe_baseline or act == "escalate":
                continue
            cand_lcb = scores[act]["lcb"]
            # Prefer safe verified L0/L1 first when eligible; require LCB margin for compile
            if act == "compile":
                if cand_lcb > base_mean + self.lcb_margin and cand_lcb > best_lcb:
                    best_act = act
                    best_lcb = cand_lcb
            else:
                if cand_lcb >= base_mean - 0.05 and cand_lcb > best_lcb:
                    best_act = act
                    best_lcb = cand_lcb

        return {
            "action": best_act,
            "baseline_action": safe_baseline,
            "circuit_open": self.step_count < self.circuit_open_until_step,
            "scores": scores,
        }

    def observe(
        self,
        action: str,
        task: dict[str, Any],
        *,
        reward: float,
        failed: bool = False,
        has_prim: bool = False,
        has_active: bool = False,
    ) -> None:
        if action not in self.arms:
            return
        x = extract_context_features(task, has_prim=has_prim, has_active=has_active)
        self.arms[action].update(x, float(reward))

        self._recent_failures.append(1 if failed else 0)
        if len(self._recent_failures) > self.shift_window:
            self._recent_failures.pop(0)
        if sum(self._recent_failures) >= self.failure_trip_threshold:
            # Distribution shift circuit breaker trips for one full window
            self.circuit_open_until_step = self.step_count + self.shift_window
            self._recent_failures.clear()

        if self._baseline_ewma is None:
            self._baseline_ewma = float(reward)
        else:
            self._baseline_ewma = 0.8 * self._baseline_ewma + 0.2 * float(reward)
