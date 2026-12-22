"""Tests for FTS5 evidence store, deterministic filters, CELF selection, and Caveman protocol."""

from __future__ import annotations

from pathlib import Path

from caveman_jit.context import (
    EvidenceStore,
    filter_tool_output,
    format_record,
    mask_stale_observations,
    select_context_baseline,
)


def test_evidence_store_put_search_slice(tmp_path: Path):
    store = EvidenceStore(tmp_path / "ev.sqlite")
    lines = [f"line {i}: routine log output" for i in range(1, 121)]
    lines[65] = "line 66: AssertionError: expected delta=-70.0 got 0"
    ref = store.put("\n".join(lines), source="pytest")
    assert ref["ev_id"].startswith("ev:")
    hits = store.search("AssertionError")
    assert hits and hits[0]["ev_id"] == ref["ev_id"]
    sliced = store.get(ref["ev_id"], line_start=65, line_end=67)
    assert sliced is not None and "AssertionError" in sliced["content"]


def test_deterministic_filter_preserves_critical_signals():
    lines = [f"ok verbose build noise {i}" for i in range(200)]
    lines[40] = "ERROR: ZeroDivisionError in module math_core line 12"
    lines[80] = "Equation: $N^* = K / \\Delta$"
    lines[120] = "Citation: arXiv:2611.10022"
    lines[160] = "SECURITY WARNING: token exposure blocked"
    filt = filter_tool_output("\n".join(lines), kind="test_log", max_lines=40)
    assert filt["filtered"] is True
    assert filt["filtered_bytes"] < filt["original_bytes"] * 0.4
    for must_keep in ("ZeroDivisionError", "$N^*", "arXiv:2611.10022", "SECURITY WARNING"):
        assert must_keep in filt["text"]


def test_observation_masking_and_celf_selection():
    traj = [
        {"role": "tool", "content": "huge output " * 50, "ev_id": "ev:abc123456789"},
        {"role": "assistant", "content": "analyzed step 1"},
        {"role": "tool", "content": "recent output"},
    ]
    masked = mask_stale_observations(traj, keep_recent=2)
    assert masked[0].get("masked") is True and "ev:abc123456789" in masked[0]["content"]
    assert not masked[2].get("masked")

    items = [
        {"id": "a", "text": "kernel sandbox bubblewrap network isolation security"},
        {"id": "b", "text": "kernel sandbox bubblewrap network isolation security duplicate"},
        {"id": "c", "text": "sqlite fts5 evidence store context offloading"},
        {"id": "d", "text": "unrelated cooking recipe pasta tomato basil"},
    ]
    for method in ("full", "fixed_truncation", "bm25_keyword", "tfidf_semantic", "deterministic_structured", "celf_submodular", "simulated_summary"):
        out = select_context_baseline(method, "sandbox isolation sqlite evidence", items, token_budget=25)
        assert isinstance(out, list)


def test_protocol_never_abbreviates_security_or_proofs():
    sec = format_record({"op": "run", "status": "blocked", "security_warning": True, "error": "Sandbox unavailable"}, policy="compact")
    assert sec.startswith("[SECURITY_CRITICAL]")
    proof = format_record({"op": "verify", "status": "ok", "formal_proof": True, "detail": "unsat"}, policy="compact")
    assert proof.startswith("[MATHEMATICAL]")
    comp = format_record({"op": "inspect", "status": "ok", "ev_id": "ev:123", "summary": {"files": 10}}, policy="compact")
    assert comp == "ok inspect | ref=ev:123 | files=10"
