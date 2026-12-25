"""Tests for mathematical economics, routing, SMT verification, oversight, and e-graph comparison."""

from __future__ import annotations

import pytest

from caveman_jit.optimization import benchmark_egraph_vs_linear
from caveman_jit.router import evaluate_compilation_economics, route_task
from caveman_jit.verification import (
    allocate_verification,
    conformal_risk_control_threshold,
    correlated_joint_false_accept,
    sprt_binary_decision,
    verify_smt_linear_contract,
)


def test_theorems_1_2_3_economics():
    # Counterexample 1: brittle zero-shot fails to amortize
    ce1 = evaluate_compilation_economics(
        m0=1000, m_h=200, k_setup=500, v_h=50, g_h=10, p_g=1.0, p_v=0.40, r_rec=1350, invalidation_hazard=0.0
    )
    assert ce1.delta_per_use == -70.0
    assert ce1.admit is False

    # Theorem 2: hazard ceiling exceeded rejects compilation even for large expected_uses
    ce_haz = evaluate_compilation_economics(
        m0=1000, m_h=200, k_setup=2000, p_g=1.0, p_v=1.0, invalidation_hazard=0.5, expected_uses=1000
    )
    assert ce_haz.admit is False
    assert ce_haz.reason == "theorem2_hazard_ceiling_exceeded"

    # Good recurring workload admits
    good = evaluate_compilation_economics(
        m0=2000, m_h=150, k_setup=1800, p_g=0.98, p_v=0.98, invalidation_hazard=0.02, expected_uses=10
    )
    assert good.admit is True
    assert good.expected_net_savings > 0

    # Ski-rental waits on first cold observation when reuse is low
    ski = evaluate_compilation_economics(
        m0=2000, m_h=200, k_setup=5000, p_g=1.0, p_v=1.0, invalidation_hazard=0.0, expected_uses=2, observed_cold_runs=1
    )
    assert ski.admit is False


def test_router_lowest_sufficient_level():
    assert route_task({"query": "repo inventory"}, matched_primitives=["swe.repo_inventory"])["level"] == "L0"
    assert route_task(
        {"query": "custom"},
        matched_harnesses=[{"harness_id": "h1", "state": "Active"}],
    )["level"] == "L1"
    assert route_task({"query": "auth change", "risk_level": "security_critical"})["level"] == "L5"
    assert route_task({"query": "semantic", "requires_semantic": True})["level"] == "L4"
    assert route_task({"query": "semantic", "requires_semantic": True}, token_budget_remaining=0)["level"] == "ABSTAIN"


def test_oversight_sprt_crc_correlation():
    # Correlated verifiers
    e_ind = correlated_joint_false_accept(0.1, 0.1, 0.0)
    e_corr = correlated_joint_false_accept(0.1, 0.1, 0.5)
    e_full = correlated_joint_false_accept(0.1, 0.1, 1.0)
    assert abs(e_ind - 0.01) < 1e-9
    assert abs(e_corr - 0.055) < 1e-9
    assert abs(e_full - 0.10) < 1e-9

    # SPRT
    assert sprt_binary_decision(0, 40, p0=0.01, p1=0.10).decision == "accept_h0"
    assert sprt_binary_decision(10, 20, p0=0.01, p1=0.10).decision == "accept_h1"

    # CRC
    calib = [(i / 100.0, 0.0 if i < 90 else 1.0) for i in range(100)]
    crc = conformal_risk_control_threshold(calib, alpha=0.05, loss_bound_b=1.0)
    assert crc["calibrated"] is True
    assert crc["risk_upper_bound"] <= 0.05

    # Mandatory verification for security_critical
    alloc = allocate_verification(consequence="security_critical", verifier_available_smt=True)
    assert alloc["mandatory"] is True
    assert "V5_host_review" in alloc["layers"]


def test_z3_smt_contract_verification():
    try:
        import z3  # noqa: F401
    except ImportError:
        pytest.skip("z3 not installed in this Python interpreter")
    ok_res = verify_smt_linear_contract(["x", "y"], ["x >= 0", "y >= 1"], "x + y >= 1", domain="int")
    assert ok_res.passed is True
    assert ok_res.detail == "smt_proven:Pre_implies_Post"
    bad_res = verify_smt_linear_contract(["x"], ["x >= 0"], "x >= 1", domain="int")
    assert bad_res.passed is False
    assert bad_res.evidence["result"] == "sat"


def test_egraph_vs_linear_benchmark():
    expr = ("map", "f", ("map", "g", ("filter", "p1", ("filter", "p2", "xs"))))
    res = benchmark_egraph_vs_linear(expr)
    assert "map_fused" in res["egraph_expr"]
    assert "filter_and" in res["linear_expr"]
