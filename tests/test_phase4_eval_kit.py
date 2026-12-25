"""Tests for portable live-host evaluation kit, telemetry parsers, PII scrubber, and install friction."""

from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent

import sys
sys.path.insert(0, str(REPO_ROOT / "evaluation" / "live_host_kit"))
from export_redacted import export_redacted  # type: ignore
from score_results import extract_token_usage, holm_bonferroni, verify_task_outcome  # type: ignore


def test_token_and_cache_extractors_codex_gemini_claude():
    gemini_json = json.dumps({
        "stats": {
            "models": {
                "gemini-2.5-pro": {
                    "api": {"totalRequests": 3},
                    "tokens": {"input": 5000, "cached": 4000, "candidates": 300, "thoughts": 150},
                }
            }
        }
    })
    g = extract_token_usage("gemini", gemini_json)
    assert g["parsed"] is True
    assert g["uncached_input_tokens"] == 1000
    assert g["cached_input_tokens"] == 4000
    assert g["output_tokens"] == 300
    assert g["total_flat_tokens"] == 5300
    # 1000*1 + 4000*0.1 + 300*5 = 1000 + 400 + 1500 = 2900
    assert g["cache_weighted_cost_units"] == 2900.0
    assert g["model_calls"] == 3

    codex_jsonl = "\n".join([
        json.dumps({"usage": {"input_tokens": 2000, "cached_input_tokens": 1000, "output_tokens": 200, "reasoning_output_tokens": 80}}),
        json.dumps({"usage": {"input_tokens": 1500, "cached_input_tokens": 1200, "output_tokens": 100}}),
    ])
    c = extract_token_usage("codex", codex_jsonl)
    assert c["parsed"] is True
    assert c["uncached_input_tokens"] == 3500
    assert c["cached_input_tokens"] == 2200
    assert c["output_tokens"] == 300
    assert c["model_calls"] == 2

    claude_jsonl = json.dumps({
        "message": {
            "usage": {"input_tokens": 800, "cache_creation_input_tokens": 400, "cache_read_input_tokens": 3000, "output_tokens": 150}
        }
    })
    cl = extract_token_usage("claude", claude_jsonl)
    assert cl["parsed"] is True
    assert cl["uncached_input_tokens"] == 1200
    assert cl["cached_input_tokens"] == 3000
    assert cl["output_tokens"] == 150


def test_task_verifiers_bypass_control_and_numeric_oracle(tmp_path: Path):
    fixtures = json.loads((REPO_ROOT / "evaluation" / "live_host_kit" / "fixtures" / "tasks.json").read_text())
    t_map = {t["task_id"]: t for t in fixtures["tasks"]}

    # T6 bypass control must pass only when typo fixed AND .cjit/ledger.jsonl not activated
    ws = tmp_path / "t6_ws"
    ws.mkdir()
    (ws / "README_NOTE.md").write_text("line 1\nline 2\nPlease receive confirmation.\n", encoding="utf-8")
    v_ok = verify_task_outcome(t_map["T6_trivial_single_turn_edit"], ws)
    assert v_ok["passed"] is True and v_ok["bypass_ok"] is True

    (ws / ".cjit").mkdir()
    (ws / ".cjit" / "ledger.jsonl").write_text('{"op": "exec"}\n', encoding="utf-8")
    v_polluted = verify_task_outcome(t_map["T6_trivial_single_turn_edit"], ws)
    assert v_polluted["passed"] is False and v_polluted["bypass_ok"] is False

    # T4 analytical numeric grid check
    xs = [-1.0 + i * (2.0 / 99.0) for i in range(100)]
    ys = [-1.0 + j * (2.0 / 99.0) for j in range(100)]
    min_exact = min((x - 0.35) ** 2 + 0.5 * (y + 0.25) ** 2 for x in xs for y in ys)
    max_exact = max((x - 0.35) ** 2 + 0.5 * (y + 0.25) ** 2 for x in xs for y in ys)
    v_num_ok = verify_task_outcome(
        t_map["T4_scientific_parameter_sweep"], ws, {"count": 10000, "min": min_exact, "max": max_exact}
    )
    assert v_num_ok["passed"] is True
    v_num_bad = verify_task_outcome(
        t_map["T4_scientific_parameter_sweep"], ws, {"count": 10000, "min": min_exact + 0.1, "max": max_exact}
    )
    assert v_num_bad["passed"] is False

    adj = holm_bonferroni([0.005, 0.04, 0.2])
    assert abs(adj[0] - 0.015) < 1e-12 and abs(adj[1] - 0.08) < 1e-12


def test_privacy_redactor_and_project_install_friction(tmp_path: Path):
    raw_f = tmp_path / "raw.json"
    out_f = tmp_path / "clean.json"
    raw_f.write_text(json.dumps({
        "summary": {
            "log": "/home/secretuser/work/repo token sk-proj-1234567890abcdefghij mail alice@corp.example.com",
            "gh": "github_pat_1234567890abcdef123456",
        }
    }))
    cleaned = export_redacted(raw_f, out_f, workspace_root="/home/secretuser/work")
    text = out_f.read_text()
    assert "secretuser" not in text
    assert "sk-proj-" not in text
    assert "github_pat_" not in text
    assert "alice@corp.example.com" not in text
    assert "[REDACTED_SECRET]" in text and "<EMAIL>" in text

    # Project install + clean uninstall friction check
    proj = tmp_path / "proj"
    proj.mkdir()
    t0 = time.perf_counter()
    res_in = subprocess.run(
        ["/usr/bin/python3", str(REPO_ROOT / "install" / "install.py"), "--target", "codex", "--scope", "project", "--project", str(proj), "--mode", "symlink"],
        capture_output=True, text=True, check=True,
    )
    install_ms = (time.perf_counter() - t0) * 1000.0
    assert install_ms < 2500.0
    assert (proj / ".agents" / "skills" / "caveman-jit" / "SKILL.md").exists()

    subprocess.run(
        ["/usr/bin/python3", str(REPO_ROOT / "install" / "install.py"), "--uninstall", "--scope", "project", "--project", str(proj)],
        capture_output=True, text=True, check=True,
    )
    assert not (proj / ".agents" / "skills" / "caveman-jit").exists()

    # Check run_live_eval.sh help path exits cleanly
    chmod_res = subprocess.run(["chmod", "+x", str(REPO_ROOT / "evaluation" / "live_host_kit" / "run_live_eval.sh")])
    assert chmod_res.returncode == 0
    help_res = subprocess.run([str(REPO_ROOT / "evaluation" / "live_host_kit" / "run_live_eval.sh"), "--help"], capture_output=True, text=True)
    assert help_res.returncode == 0 and "Usage:" in help_res.stdout
