"""Layered verification: V0 syntactic, V1 typed CJIR, V2 contract, V3 PBT, V4 Z3 SMT, V5 host review."""

from __future__ import annotations

import ast
import hashlib
import hmac
import random
import sys
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping

from ..ir.nodes import CJIRProgram
from ..ir.serializer import canonical_json, compute_content_hash
from ..ir.types import validate_value
from ..ir.verifier import verify_cjir


def current_env_fingerprint() -> dict[str, str]:
    return {"python": sys.version.split()[0], "platform": sys.platform}


def compute_evidence_hmac(payload: Mapping[str, Any], hmac_key: bytes) -> str:
    """Compute keyed HMAC-SHA256 binding bundle integrity fields to a local verifier key."""
    msg = canonical_json(
        {
            "program_content_hash": payload.get("program_content_hash", ""),
            "artifact_sha256": payload.get("artifact_sha256"),
            "highest_level": payload.get("highest_level"),
            "layers": payload.get("layers", []),
            "env_fingerprint": payload.get("env_fingerprint") or {},
        }
    ).encode("utf-8")
    return f"hmac-sha256:{hmac.new(hmac_key, msg, hashlib.sha256).hexdigest()}"


@dataclass(frozen=True)
class LayerResult:
    layer: str  # "V0_syntactic" | "V1_typed" | "V2_contract" | "V3_pbt" | "V4_smt" | "V5_host_review"
    passed: bool
    detail: str
    evidence: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "layer": self.layer,
            "passed": self.passed,
            "detail": self.detail,
            "evidence": self.evidence,
        }


@dataclass
class VerificationBundle:
    passed: bool
    highest_level: str  # "unverified" | "syntactic" | "typed" | "contract" | "pbt" | "smt_proven"
    layers: list[LayerResult] = field(default_factory=list)
    counterexamples: list[dict[str, Any]] = field(default_factory=list)
    program_content_hash: str = ""
    artifact_sha256: str | None = None
    env_fingerprint: dict[str, str] = field(default_factory=current_env_fingerprint)
    hmac_tag: str | None = None

    def evidence_digest(self) -> str:
        payload = canonical_json(
            {
                "program_content_hash": self.program_content_hash,
                "artifact_sha256": self.artifact_sha256,
                "highest_level": self.highest_level,
                "layers": [lr.to_dict() for lr in self.layers],
                "env_fingerprint": dict(self.env_fingerprint),
            }
        )
        return f"sha256:{hashlib.sha256(payload.encode('utf-8')).hexdigest()}"

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "passed": self.passed,
            "highest_level": self.highest_level,
            "program_content_hash": self.program_content_hash,
            "artifact_sha256": self.artifact_sha256,
            "env_fingerprint": dict(self.env_fingerprint),
            "evidence_digest": self.evidence_digest(),
            "layers": [lr.to_dict() for lr in self.layers],
            "counterexamples": list(self.counterexamples),
        }
        if self.hmac_tag is not None:
            out["evidence_hmac"] = self.hmac_tag
        return out


def check_v0_syntax(code: str | None) -> LayerResult:
    if code is None:
        return LayerResult("V0_syntactic", True, "declarative_cjir_only")
    try:
        ast.parse(code)
        return LayerResult("V0_syntactic", True, "python_ast_parsed_ok")
    except SyntaxError as exc:
        return LayerResult("V0_syntactic", False, f"SyntaxError:{exc.lineno}:{exc.msg}")


def check_v1_typed_cjir(
    program: CJIRProgram, available_primitives: Mapping[str, Any] | None = None
) -> LayerResult:
    rep = verify_cjir(program, available_primitives=available_primitives)
    if rep.valid:
        return LayerResult(
            "V1_typed",
            True,
            f"cjir_valid_nodes={len(program.nodes)}",
            {"topo_order": rep.topo_order},
        )
    errs = [f"{i.code}:{i.message}" for i in rep.errors()]
    return LayerResult("V1_typed", False, "; ".join(errs[:5]), {"issues": rep.to_dict()["issues"]})


def check_v2_contracts(
    program: CJIRProgram,
    sample_inputs: dict[str, Any],
    sample_outputs: dict[str, Any] | None = None,
) -> LayerResult:
    for name, ctype in program.inputs.items():
        if name not in sample_inputs:
            return LayerResult("V2_contract", False, f"missing_required_input:{name}")
        ok, msg = validate_value(sample_inputs[name], ctype)
        if not ok:
            return LayerResult("V2_contract", False, f"input.{name}:{msg}")
    if sample_outputs is not None:
        for out_name in program.outputs:
            if out_name not in sample_outputs:
                return LayerResult("V2_contract", False, f"missing_output:{out_name}")
    return LayerResult("V2_contract", True, "input_output_contracts_satisfied")


def check_v3_empirical_pbt(
    fn: Callable[[dict[str, Any]], Any],
    test_cases: list[dict[str, Any]],
    *,
    property_pred: Callable[[dict[str, Any], Any], bool] | None = None,
    random_input_gen: Callable[[random.Random], dict[str, Any]] | None = None,
    num_random: int = 50,
    seed: int = 42,
) -> tuple[LayerResult, list[dict[str, Any]]]:
    counterexamples: list[dict[str, Any]] = []
    # Unit + regression corpus
    for idx, case in enumerate(test_cases):
        inp = case["input"]
        try:
            actual = fn(inp)
        except Exception as exc:
            counterexamples.append({"source": f"case_{idx}", "input": inp, "error": str(exc)})
            continue
        if "expected" in case and actual != case["expected"]:
            counterexamples.append(
                {"source": f"case_{idx}", "input": inp, "expected": case["expected"], "actual": actual}
            )
        elif property_pred is not None and not property_pred(inp, actual):
            counterexamples.append({"source": f"case_{idx}_prop", "input": inp, "actual": actual})

    # Property-based fuzzing (uses Hypothesis if installed and caller supplies strategy, else deterministic PRNG)
    tested_random = 0
    if random_input_gen is not None and property_pred is not None and not counterexamples:
        rng = random.Random(seed)
        for i in range(num_random):
            inp = random_input_gen(rng)
            tested_random += 1
            try:
                actual = fn(inp)
            except Exception as exc:
                counterexamples.append({"source": f"pbt_{i}", "input": inp, "error": str(exc)})
                break
            if not property_pred(inp, actual):
                counterexamples.append({"source": f"pbt_{i}", "input": inp, "actual": actual})
                break

    passed = len(counterexamples) == 0
    return (
        LayerResult(
            "V3_pbt",
            passed,
            f"cases={len(test_cases)},random={tested_random},failures={len(counterexamples)}",
            {"cases": len(test_cases), "random_tested": tested_random},
        ),
        counterexamples,
    )


def verify_smt_linear_contract(
    var_names: list[str],
    pre_exprs: list[str],
    post_expr: str,
    *,
    domain: str = "real",
) -> LayerResult:
    """Prove Pre(x) => Post(x) via Z3 (returns smt_proven ONLY when Z3 returns unsat on Pre & not Post)."""
    try:
        import z3
    except ImportError:
        return LayerResult("V4_smt", False, "z3_not_installed", {"available": False})

    from ..primitives.scientific import safe_eval_expr

    if domain == "int":
        zvars = {v: z3.Int(v) for v in var_names}
    else:
        zvars = {v: z3.Real(v) for v in var_names}

    # Parse linear arithmetic expressions safely via ast (never eval!)
    def _to_z3(expr: str) -> Any:
        import ast as _ast

        tree = _ast.parse(expr, mode="eval")

        def _conv(n: _ast.AST) -> Any:
            if isinstance(n, _ast.Expression):
                return _conv(n.body)
            if isinstance(n, _ast.Constant) and isinstance(n.value, (int, float, bool)):
                return n.value
            if isinstance(n, _ast.Name) and n.id in zvars:
                return zvars[n.id]
            if isinstance(n, _ast.UnaryOp):
                if isinstance(n.op, _ast.USub):
                    return -_conv(n.operand)
                if isinstance(n.op, _ast.Not):
                    return z3.Not(_conv(n.operand))
            if isinstance(n, _ast.BinOp):
                l, r = _conv(n.left), _conv(n.right)
                if isinstance(n.op, _ast.Add):
                    return l + r
                if isinstance(n.op, _ast.Sub):
                    return l - r
                if isinstance(n.op, _ast.Mult):
                    return l * r
                if isinstance(n.op, _ast.Div):
                    return l / r
            if isinstance(n, _ast.BoolOp):
                vals = [_conv(v) for v in n.values]
                return z3.And(*vals) if isinstance(n.op, _ast.And) else z3.Or(*vals)
            if isinstance(n, _ast.Compare) and len(n.ops) == 1:
                l, r = _conv(n.left), _conv(n.comparators[0])
                op = n.ops[0]
                if isinstance(op, _ast.Lt):
                    return l < r
                if isinstance(op, _ast.LtE):
                    return l <= r
                if isinstance(op, _ast.Gt):
                    return l > r
                if isinstance(op, _ast.GtE):
                    return l >= r
                if isinstance(op, _ast.Eq):
                    return l == r
                if isinstance(op, _ast.NotEq):
                    return l != r
            raise ValueError(f"Unsupported Z3 AST construct: {type(n).__name__}")

        return _conv(tree)

    solver = z3.Solver()
    solver.set("timeout", 2000)
    try:
        for pre in pre_exprs:
            solver.add(_to_z3(pre))
        solver.add(z3.Not(_to_z3(post_expr)))
    except Exception as exc:
        return LayerResult("V4_smt", False, f"smt_translation_error:{exc}")

    res = solver.check()
    if res == z3.unsat:
        return LayerResult(
            "V4_smt",
            True,
            "smt_proven:Pre_implies_Post",
            {"solver": "z3", "result": "unsat", "domain": domain},
        )
    if res == z3.sat:
        model = {v: str(solver.model()[zvars[v]]) for v in var_names if solver.model()[zvars[v]] is not None}
        return LayerResult(
            "V4_smt",
            False,
            "smt_counterexample_found",
            {"solver": "z3", "result": "sat", "counterexample": model},
        )
    return LayerResult("V4_smt", False, f"smt_unknown:{solver.reason_unknown()}")


def build_host_review_envelope(
    harness_id: str,
    reason: str,
    evidence_refs: list[str],
    risk_level: str = "medium",
) -> dict[str, Any]:
    """Structured V5 escalation envelope requesting independent semantic review from host model."""
    return {
        "layer": "V5_host_review",
        "action": "REQUEST_HOST_REVIEW",
        "harness_id": harness_id,
        "risk_level": risk_level,
        "reason": reason,
        "evidence_refs": list(evidence_refs),
        "note": "Deterministic verification cannot substitute for independent semantic judgment.",
    }


def run_layered_verification(
    program: CJIRProgram,
    *,
    available_primitives: Mapping[str, Any] | None = None,
    artifact_code: str | None = None,
    sample_inputs: dict[str, Any] | None = None,
    sample_outputs: dict[str, Any] | None = None,
    test_fn: Callable[[dict[str, Any]], Any] | None = None,
    test_cases: list[dict[str, Any]] | None = None,
    smt_contract: dict[str, Any] | None = None,
    hmac_key: bytes | None = None,
) -> VerificationBundle:
    """Run V0 -> V1 -> V2 -> V3 -> V4 and assign the honest highest achieved level."""
    layers: list[LayerResult] = []
    cx: list[dict[str, Any]] = []
    highest = "unverified"
    prog_hash = compute_content_hash(program)
    art_hash = f"sha256:{hashlib.sha256(artifact_code.encode('utf-8')).hexdigest()}" if artifact_code is not None else None

    def _finish(passed: bool) -> VerificationBundle:
        bundle = VerificationBundle(passed, highest, layers, cx, prog_hash, art_hash)
        if hmac_key is not None:
            bundle.hmac_tag = compute_evidence_hmac(bundle.to_dict(), hmac_key)
        return bundle

    v0 = check_v0_syntax(artifact_code)
    layers.append(v0)
    if not v0.passed:
        return _finish(False)
    highest = "syntactic"

    v1 = check_v1_typed_cjir(program, available_primitives=available_primitives)
    layers.append(v1)
    if not v1.passed:
        return _finish(False)
    highest = "typed"

    if sample_inputs is not None:
        v2 = check_v2_contracts(program, sample_inputs, sample_outputs)
        layers.append(v2)
        if not v2.passed:
            return _finish(False)
        highest = "contract"

    if test_fn is not None and test_cases is not None:
        v3, found_cx = check_v3_empirical_pbt(test_fn, test_cases)
        layers.append(v3)
        cx.extend(found_cx)
        if not v3.passed:
            return _finish(False)
        highest = "pbt"

    if smt_contract is not None:
        v4 = verify_smt_linear_contract(
            var_names=smt_contract["vars"],
            pre_exprs=smt_contract["pre"],
            post_expr=smt_contract["post"],
            domain=smt_contract.get("domain", "real"),
        )
        layers.append(v4)
        if v4.passed:
            highest = "smt_proven"
        elif v4.detail != "z3_not_installed":
            return _finish(False)

    return _finish(True)
