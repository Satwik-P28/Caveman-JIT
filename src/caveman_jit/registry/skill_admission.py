"""Skill distillation and paired marginal-benefit admission policy (grounded in SWE-Skills-Bench)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..sandbox.prompt_guard import quarantine_external_text


@dataclass(frozen=True)
class SkillCandidate:
    name: str
    purpose: str
    triggers: tuple[str, ...]
    inputs: tuple[str, ...]
    outputs: tuple[str, ...]
    environments: tuple[str, ...] = ("claude-code", "codex")
    dependencies: tuple[str, ...] = ()
    token_overhead_est: int = 0
    verification_requirements: tuple[str, ...] = ()
    failure_modes: tuple[str, ...] = ()
    compatibility_constraints: tuple[str, ...] = ()
    raw_instructions: str = ""
    provenance: str = "external"


@dataclass(frozen=True)
class SkillAdmissionDecision:
    skill_name: str
    decision: str  # "admit" | "quarantine" | "evict"
    reason: str
    delta_correctness: float
    delta_tokens: float
    delta_latency_ms: float
    security_flagged: bool
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "skill_name": self.skill_name,
            "decision": self.decision,
            "reason": self.reason,
            "delta_correctness": self.delta_correctness,
            "delta_tokens": self.delta_tokens,
            "delta_latency_ms": self.delta_latency_ms,
            "security_flagged": self.security_flagged,
            "warnings": list(self.warnings),
        }


def evaluate_skill_admission(
    candidate: SkillCandidate,
    no_skill_results: list[dict[str, Any]],
    with_skill_results: list[dict[str, Any]],
    *,
    min_token_savings_for_neutral: float = 0.05,
    max_token_overhead_neutral: float = 0.15,
) -> SkillAdmissionDecision:
    """Admit only if paired comparison beats no-skill baseline without security risk.

    Grounded in SkillsBench (2602.12670) & SWE-Skills-Bench (2603.15401):
    unverified self-generated prose skills yield ~0 or negative lift, so default is quarantine.
    """
    q = quarantine_external_text(candidate.raw_instructions, source=candidate.provenance)
    warnings = list(q["warnings"])
    if q["injection_flagged"]:
        return SkillAdmissionDecision(
            skill_name=candidate.name,
            decision="quarantine",
            reason="prompt_injection_pattern_detected",
            delta_correctness=0.0,
            delta_tokens=0.0,
            delta_latency_ms=0.0,
            security_flagged=True,
            warnings=warnings,
        )

    if not no_skill_results or len(no_skill_results) != len(with_skill_results):
        return SkillAdmissionDecision(
            skill_name=candidate.name,
            decision="quarantine",
            reason="missing_or_unpaired_validation_evidence",
            delta_correctness=0.0,
            delta_tokens=0.0,
            delta_latency_ms=0.0,
            security_flagged=False,
            warnings=warnings,
        )

    n = len(no_skill_results)
    base_acc = sum(1.0 if r.get("passed") else 0.0 for r in no_skill_results) / n
    skill_acc = sum(1.0 if r.get("passed") else 0.0 for r in with_skill_results) / n
    base_tok = sum(float(r.get("tokens", 0.0)) for r in no_skill_results) / n
    skill_tok = sum(float(r.get("tokens", 0.0)) + candidate.token_overhead_est for r in with_skill_results) / n
    base_lat = sum(float(r.get("latency_ms", 0.0)) for r in no_skill_results) / n
    skill_lat = sum(float(r.get("latency_ms", 0.0)) for r in with_skill_results) / n

    d_acc = skill_acc - base_acc
    d_tok = skill_tok - base_tok
    d_lat = skill_lat - base_lat
    rel_tok = d_tok / max(1.0, base_tok)

    if any(r.get("security_violation") for r in with_skill_results):
        return SkillAdmissionDecision(
            skill_name=candidate.name,
            decision="evict",
            reason="security_violation_observed",
            delta_correctness=d_acc,
            delta_tokens=d_tok,
            delta_latency_ms=d_lat,
            security_flagged=True,
            warnings=warnings,
        )
    if d_acc < -1e-9:
        return SkillAdmissionDecision(
            skill_name=candidate.name,
            decision="evict",
            reason=f"harmful_correctness_regression:{d_acc:.3f}",
            delta_correctness=d_acc,
            delta_tokens=d_tok,
            delta_latency_ms=d_lat,
            security_flagged=False,
            warnings=warnings,
        )
    if d_acc > 1e-9:
        return SkillAdmissionDecision(
            skill_name=candidate.name,
            decision="admit",
            reason=f"positive_correctness_lift:{d_acc:+.3f}",
            delta_correctness=d_acc,
            delta_tokens=d_tok,
            delta_latency_ms=d_lat,
            security_flagged=False,
            warnings=warnings,
        )
    if rel_tok <= -min_token_savings_for_neutral:
        return SkillAdmissionDecision(
            skill_name=candidate.name,
            decision="admit",
            reason=f"neutral_accuracy_token_reduction:{rel_tok:+.1%}",
            delta_correctness=d_acc,
            delta_tokens=d_tok,
            delta_latency_ms=d_lat,
            security_flagged=False,
            warnings=warnings,
        )
    if rel_tok > max_token_overhead_neutral:
        return SkillAdmissionDecision(
            skill_name=candidate.name,
            decision="evict",
            reason=f"zero_gain_excessive_token_overhead:{rel_tok:+.1%}",
            delta_correctness=d_acc,
            delta_tokens=d_tok,
            delta_latency_ms=d_lat,
            security_flagged=False,
            warnings=warnings,
        )
    return SkillAdmissionDecision(
        skill_name=candidate.name,
        decision="quarantine",
        reason=f"inconclusive_marginal_utility:d_acc={d_acc:.3f},rel_tok={rel_tok:+.1%}",
        delta_correctness=d_acc,
        delta_tokens=d_tok,
        delta_latency_ms=d_lat,
        security_flagged=False,
        warnings=warnings,
    )
