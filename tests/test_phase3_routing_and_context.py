"""Phase III tests for cache-aware economics, conservative contextual bandit, subword proxy, and KV-stable context."""

from __future__ import annotations

from caveman_jit.context import (
    approx_subword_tokens,
    approx_tokens,
    build_cache_stable_projection,
    compare_token_proxies,
    format_record,
    select_context_cache_aware,
)
from caveman_jit.router import (
    ConservativeContextualBandit,
    evaluate_cache_aware_economics,
    route_task,
)


def test_cache_aware_economics_cache_break_and_turn_savings():
    stable = evaluate_cache_aware_economics(
        prefix_tokens=4000.0,
        uncached_in_0=400.0,
        out_0=200.0,
        turns_0=4.0,
        summary_in_h=60.0,
        out_h=25.0,
        turns_h=1.0,
        k_setup=1200.0,
        breaks_prefix_cache=False,
        expected_uses=8.0,
        prior_obs=20.0,
    )
    broken = evaluate_cache_aware_economics(
        prefix_tokens=4000.0,
        uncached_in_0=400.0,
        out_0=200.0,
        turns_0=4.0,
        summary_in_h=60.0,
        out_h=25.0,
        turns_h=1.0,
        k_setup=1200.0,
        breaks_prefix_cache=True,
        expected_uses=8.0,
        prior_obs=20.0,
    )
    assert stable["admit"] is True
    assert broken["cache_break_penalty_units"] > stable["cache_break_penalty_units"]
    assert broken["admit"] is False or broken["economics"]["expected_net_savings"] < stable["economics"]["expected_net_savings"]


def test_conservative_bandit_gating_and_shift_circuit_breaker():
    bandit = ConservativeContextualBandit(alpha=0.8, lcb_margin=0.05, shift_window=6, failure_trip_threshold=3)
    task = {"expected_uses": 10, "cold_tokens_est": 2500.0, "compile_tokens_est": 1200.0}

    # Before positive observations of compile, LCB conservative gating picks safe baseline (direct_model)
    sel0 = bandit.select_action(task, has_prim=False, has_active=False, sandbox_available=True)
    assert sel0["action"] == "direct_model"

    # Train compile with strong repeated rewards -> LCB exceeds baseline -> compile admitted
    for _ in range(15):
        bandit.observe("compile", task, reward=0.9, failed=False)
        bandit.observe("direct_model", task, reward=0.1, failed=False)
    sel1 = bandit.select_action(task, has_prim=False, has_active=False, sandbox_available=True)
    assert sel1["action"] == "compile"

    # Hard mask: high-risk must always escalate
    high_risk = bandit.select_action({**task, "risk_level": "high"}, has_prim=True, has_active=True, sandbox_available=True)
    assert high_risk["action"] == "escalate"

    # Simulate distribution shift causing 3 consecutive failures -> circuit breaker opens and blocks compile
    for _ in range(3):
        bandit.observe("compile", task, reward=-1.0, failed=True)
    dec = route_task(task, sandbox_available=True, bandit=bandit)
    assert dec["level"] == "L4"
    assert dec["bandit"]["circuit_open"] is True
    assert dec["policy_action"] == "direct_model"


def test_subword_proxy_and_cache_stable_context_selection():
    dense_json = '{"a":1,"b":2,"status":"ok","err_code":503,"metrics":[1,2,3,4,5,6]}'
    cmp_d = compare_token_proxies(dense_json)
    assert cmp_d["subword_proxy"] >= cmp_d["len4_proxy"]
    assert approx_subword_tokens("") == 0 and approx_tokens("") == 0

    items = [
        {"id": "i0", "seq_id": 0, "file": "core/auth.py", "text": "def verify_token signature check returns bool error on expired"},
        {"id": "i1", "seq_id": 1, "file": "core/auth_copy.py", "text": "def verify_token signature check returns bool error on expired"},  # exact/near dup
        {"id": "i2", "seq_id": 2, "file": "docs/readme.md", "text": "General contributor formatting guide markdown"},
        {"id": "i3", "seq_id": 3, "file": "tests/test_auth.py", "text": "assert verify_token fails on tampered signature check"},
    ]
    sel = select_context_cache_aware(
        "verify token signature error",
        items,
        token_budget=80,
        active_deps={"core/auth.py", "tests/test_auth.py"},
    )
    ids = [it["id"] for it in sel]
    # Duplicate i1 dropped; dependency-boosted i0/i3 kept in ascending seq_id order!
    assert "i1" not in ids
    assert "i0" in ids and "i3" in ids
    assert ids.index("i0") < ids.index("i3")

    # Cache-stable format keeps prefix identical when volatile ev_id changes
    r1 = format_record({"op": "swe.search", "status": "ok", "ev_id": "ev:101", "summary": {"hits": 3}}, policy="compact", cache_stable=True)
    r2 = format_record({"op": "swe.search", "status": "ok", "ev_id": "ev:202", "summary": {"hits": 3}}, policy="compact", cache_stable=True)
    assert r1.split(" | ref=")[0] == r2.split(" | ref=")[0]

    proj = build_cache_stable_projection("STATIC_SYSTEM_HEADER", sel)
    assert proj.startswith("STATIC_SYSTEM_HEADER\n--- EVIDENCE TAIL (APPEND-ONLY) ---")
