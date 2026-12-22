"""Bounded counterexample-guided repair (CEGAR) loop that never weakens acceptance tests."""

from __future__ import annotations

import copy
import re
from dataclasses import dataclass, field
from typing import Any, Callable


@dataclass(frozen=True)
class CEGARResult:
    repaired: bool
    attempts: int
    final_candidate: Any
    failure_class: str
    counterexamples: list[dict[str, Any]] = field(default_factory=list)
    escalate_to_host: bool = False
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "repaired": self.repaired,
            "attempts": self.attempts,
            "failure_class": self.failure_class,
            "counterexample_count": len(self.counterexamples),
            "escalate_to_host": self.escalate_to_host,
            "reason": self.reason,
        }


def classify_failure(error: str, counterexample: dict[str, Any]) -> str:
    low = error.lower()
    if "guard" in low or "type" in low or "schema" in low or "missing_required" in low:
        return "GUARD_TOO_WIDE"
    if "timeout" in low or "memory" in low or "rlimit" in low or "output_bytes" in low:
        return "RESOURCE_EXHAUSTED"
    if re.search(r"\bspec(?:ification)?(?:_error|\s+error)\b|\bambiguous\b", low):
        return "SPEC_ERROR"
    if "expected" in counterexample or "exception" in low or "error" in low:
        return "IMPL_BUG"
    return "VERIFIER_ERROR"


def bounded_cegar_repair(
    initial_candidate: Any,
    immutable_verifier: Callable[[Any, list[dict[str, Any]]], tuple[bool, list[dict[str, Any]], str]],
    repair_fn: Callable[[Any, list[dict[str, Any]], str], Any],
    *,
    regression_corpus: list[dict[str, Any]] | None = None,
    max_repairs: int = 2,
) -> CEGARResult:
    """Run bounded CEGAR repair while keeping the acceptance verifier & corpus strictly immutable.

    Uses deepcopy isolation so neither `repair_fn` nor `immutable_verifier` can alias/mutate
    the caller's regression corpus or expected outputs.
    """
    corpus = copy.deepcopy(list(regression_corpus or []))
    candidate = initial_candidate
    seen_cx: list[dict[str, Any]] = []

    ok, cx, err = immutable_verifier(candidate, copy.deepcopy(corpus))
    if ok:
        return CEGARResult(True, 0, candidate, "none", seen_cx, False, "passed_initial_verification")

    cx_copy = copy.deepcopy(cx)
    fclass = classify_failure(err, cx_copy[0] if cx_copy else {})
    seen_cx.extend(cx_copy)

    if fclass == "SPEC_ERROR":
        return CEGARResult(False, 0, candidate, fclass, seen_cx, True, "spec_error_requires_host_clarification")

    for attempt in range(1, max_repairs + 1):
        for item in cx_copy:
            if item not in corpus and "input" in item:
                corpus.append(copy.deepcopy(item))
        new_cand = repair_fn(copy.deepcopy(candidate), copy.deepcopy(seen_cx), fclass)
        if new_cand is None or new_cand == candidate:
            return CEGARResult(False, attempt, candidate, fclass, seen_cx, True, "repair_stalled_no_progress")
        candidate = new_cand
        ok, cx, err = immutable_verifier(candidate, copy.deepcopy(corpus))
        if ok:
            return CEGARResult(True, attempt, candidate, fclass, seen_cx, False, f"repaired_on_attempt_{attempt}")
        cx_copy = copy.deepcopy(cx)
        fclass = classify_failure(err, cx_copy[0] if cx_copy else {})
        seen_cx.extend(cx_copy)

    return CEGARResult(
        repaired=False,
        attempts=max_repairs,
        final_candidate=candidate,
        failure_class=fclass,
        counterexamples=seen_cx,
        escalate_to_host=True,
        reason=f"max_repairs_exhausted:{max_repairs}",
    )
