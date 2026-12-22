"""Tests for CJIR verifier including Hypothesis property-based fuzzing of DAGs."""

from __future__ import annotations

import pytest
from hypothesis import given, settings, strategies as st

from caveman_jit.ir import (
    CJIRNode,
    CJIRProgram,
    CJIRType,
    ResourceBudget,
    compute_content_hash,
    deserialize_program,
    serialize_program,
    validate_value,
    verify_cjir,
)
from caveman_jit.primitives import build_default_primitives


def _simple_valid_program() -> CJIRProgram:
    return CJIRProgram(
        program_id="p_valid",
        name="valid_stats",
        version="1.0.0",
        inputs={"vals": CJIRType("list", non_empty=True)},
        outputs={"stats": "n0"},
        nodes=(
            CJIRNode(
                id="n0",
                kind="PRIMITIVE",
                op_ref="sci.exact_stats",
                args={"values": "$input:vals"},
                out_type=CJIRType("dict"),
                effects=("PURE",),
                capabilities_required=("PURE",),
            ),
        ),
        allowed_effects=("PURE",),
        allowed_capabilities=("PURE",),
    )


def test_valid_program_and_roundtrip_hash():
    prims = build_default_primitives()
    p = _simple_valid_program()
    rep = verify_cjir(p, available_primitives=prims.all_specs())
    assert rep.valid, rep.issues
    assert rep.topo_order == ["n0"]
    rt = deserialize_program(serialize_program(p))
    assert compute_content_hash(p) == compute_content_hash(rt)


def test_rejects_cycle_and_ssa_duplicate_and_unauthorized_effect():
    cyc = CJIRProgram(
        program_id="p_cyc",
        name="cyc",
        version="1.0.0",
        inputs={},
        outputs={"o": "a"},
        nodes=(
            CJIRNode(id="a", kind="CONST", op_ref="c", depends_on=("b",)),
            CJIRNode(id="b", kind="CONST", op_ref="c", depends_on=("a",)),
        ),
    )
    assert any(i.code == "CYCLE_DETECTED" for i in verify_cjir(cyc).errors())

    dup = CJIRProgram(
        program_id="p_dup",
        name="dup",
        version="1.0.0",
        inputs={},
        outputs={"o": "a"},
        nodes=(
            CJIRNode(id="a", kind="CONST", op_ref="c"),
            CJIRNode(id="a", kind="CONST", op_ref="c"),
        ),
    )
    assert any(i.code == "SSA_DUPLICATE" for i in verify_cjir(dup).errors())

    unauth = CJIRProgram(
        program_id="p_eff",
        name="eff",
        version="1.0.0",
        inputs={},
        outputs={"o": "a"},
        nodes=(
            CJIRNode(
                id="a",
                kind="PRIMITIVE",
                op_ref="swe.repo_inventory",
                effects=("FS_READ",),
                capabilities_required=("FS_READ_WORKSPACE",),
            ),
        ),
        allowed_effects=("PURE",),
        allowed_capabilities=("PURE",),
    )
    codes = {i.code for i in verify_cjir(unauth).errors()}
    assert "UNAUTHORIZED_EFFECT" in codes
    assert "UNAUTHORIZED_CAPABILITY" in codes


def test_rejects_model_semantic_without_explicit_effect_and_unbounded_budget():
    m = CJIRProgram(
        program_id="p_mod",
        name="mod",
        version="1.0.0",
        inputs={},
        outputs={"o": "m0"},
        nodes=(
            CJIRNode(
                id="m0",
                kind="MODEL_SEMANTIC",
                op_ref="classify",
                effects=("PURE",),
                capabilities_required=("PURE",),
                escalation_level=2,
            ),
        ),
    )
    codes = {i.code for i in verify_cjir(m).errors()}
    assert "MISSING_MODEL_EFFECT" in codes
    assert "BAD_ESCALATION_LEVEL" in codes
    assert "MISSING_MODEL_BUDGET" in codes

    big = CJIRProgram(
        program_id="p_big",
        name="big",
        version="1.0.0",
        inputs={},
        outputs={"o": "a"},
        nodes=(CJIRNode(id="a", kind="CONST", op_ref="c"),),
        total_budget=ResourceBudget(cpu_s=9999.0),
    )
    assert any(i.code == "BUDGET_EXCEEDS_CEILING" for i in verify_cjir(big).errors())


def test_rejects_static_type_mismatch():
    prims = build_default_primitives()
    bad = CJIRProgram(
        program_id="p_type",
        name="bad_type",
        version="1.0.0",
        inputs={"x": CJIRType("str")},
        outputs={"o": "n0"},
        nodes=(
            CJIRNode(
                id="n0",
                kind="PRIMITIVE",
                op_ref="sci.exact_stats",
                args={"values": "$input:x"},
                out_type=CJIRType("dict"),
            ),
        ),
    )
    assert any(i.code == "TYPE_MISMATCH" for i in verify_cjir(bad, available_primitives=prims.all_specs()).errors())


def test_refinement_validation():
    t = CJIRType("int", min_val=1, max_val=10)
    assert validate_value(5, t)[0]
    assert not validate_value(0, t)[0]
    assert not validate_value(True, t)[0]


@settings(max_examples=40, deadline=None)
@given(n=st.integers(min_value=1, max_value=8), edges=st.data())
def test_hypothesis_random_dag_verifier_soundness(n: int, edges: st.DataObject):
    """Any strictly forward-indexed DAG (i < j) must pass acyclicity and preserve topo order."""
    nodes = []
    for i in range(n):
        deps = tuple(
            f"n{j}" for j in range(i) if edges.draw(st.booleans())
        )
        nodes.append(CJIRNode(id=f"n{i}", kind="CONST", op_ref="c", args={"value": i}, depends_on=deps))
    prog = CJIRProgram(
        program_id=f"fuzz_{n}",
        name="fuzz",
        version="1.0.0",
        inputs={},
        outputs={"out": f"n{n - 1}"},
        nodes=tuple(nodes),
        total_budget=ResourceBudget(cpu_s=5.0 * n, output_bytes=262144 * n),
    )
    rep = verify_cjir(prog)
    assert rep.valid, rep.issues
    pos = {nid: idx for idx, nid in enumerate(rep.topo_order)}
    for node in nodes:
        for d in node.depends_on:
            assert pos[d] < pos[node.id]
