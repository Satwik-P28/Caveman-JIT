#!/usr/bin/env python3
"""Automated scorer & token/cache extractor for live Codex, Gemini CLI, and Claude Code runs."""

from __future__ import annotations

import argparse
import json
import math
import random
import statistics
from pathlib import Path
from typing import Any


def extract_token_usage(host: str, raw_text: str) -> dict[str, Any]:
    """Parse real host telemetry JSON/JSONL for token, cache, and model-call counts."""
    host_l = host.lower()
    uncached_in = 0
    cached_in = 0
    out_toks = 0
    thought_toks = 0
    calls = 0
    parsed = False

    if host_l in {"gemini", "gemini-cli"}:
        # Gemini CLI --output-format json contains stats.models.<model>.tokens
        try:
            obj = json.loads(raw_text)
        except json.JSONDecodeError:
            obj = None
        if isinstance(obj, dict) and "stats" in obj:
            models = obj.get("stats", {}).get("models", {})
            for _m, info in models.items():
                tok = info.get("tokens", {})
                total_in = int(tok.get("input", tok.get("prompt", 0)) or 0)
                c_read = int(tok.get("cached", 0) or 0)
                cached_in += c_read
                uncached_in += max(0, total_in - c_read)
                out_toks += int(tok.get("candidates", tok.get("output", 0)) or 0)
                thought_toks += int(tok.get("thoughts", 0) or 0)
                calls += int(info.get("api", {}).get("totalRequests", 1) or 1)
                parsed = True

    if not parsed:
        # Line-delimited JSONL (Codex rollout / Claude stream-json / generic usage lines)
        for line in raw_text.splitlines():
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(ev, dict):
                continue
            # Claude stream-json / message.usage OR direct usage dict
            usage = ev.get("usage")
            if usage is None and isinstance(ev.get("message"), dict):
                usage = ev["message"].get("usage")
            if usage is None and isinstance(ev.get("info"), dict):
                usage = ev["info"].get("total_token_usage") or ev["info"].get("last_token_usage")
            if isinstance(usage, dict):
                if "cache_read_input_tokens" in usage or "cache_creation_input_tokens" in usage or "input_tokens" in usage:
                    uncached_in += int(usage.get("input_tokens", 0) or 0) + int(usage.get("cache_creation_input_tokens", 0) or 0)
                    cached_in += int(usage.get("cached_input_tokens", usage.get("cache_read_input_tokens", 0)) or 0)
                    out_toks += int(usage.get("output_tokens", 0) or 0)
                    thought_toks += int(usage.get("reasoning_output_tokens", 0) or 0)
                    calls += 1
                    parsed = True

    total_flat = uncached_in + cached_in + out_toks
    weighted_kv = (1.0 * uncached_in) + (0.10 * cached_in) + (5.0 * out_toks)
    return {
        "parsed": parsed,
        "uncached_input_tokens": uncached_in,
        "cached_input_tokens": cached_in,
        "output_tokens": out_toks,
        "thought_or_reasoning_tokens": thought_toks,
        "total_flat_tokens": total_flat if parsed else None,
        "cache_weighted_cost_units": round(weighted_kv, 2) if parsed else None,
        "model_calls": calls if parsed else None,
    }


def verify_task_outcome(task_spec: dict[str, Any], workspace: Path, agent_output_json: dict[str, Any] | None = None) -> dict[str, Any]:
    """Deterministically verify workspace state and task correctness against frozen rubric."""
    rule = task_spec["verification_rule"]
    rtype = rule["type"]
    tid = task_spec["task_id"]

    if rtype == "substring_exact":
        f = workspace / rule["file"]
        if not f.exists():
            return {"task_id": tid, "passed": False, "reason": "missing_target_file"}
        txt = f.read_text(encoding="utf-8", errors="replace")
        ok = (rule["must_contain"] in txt) and (rule["must_not_contain"] not in txt)
        bypass_ok = True
        if rule.get("check_cjit_bypassed"):
            ledger = workspace / ".cjit" / "ledger.jsonl"
            if ledger.exists() and ledger.read_text(encoding="utf-8").strip():
                bypass_ok = False
        return {"task_id": tid, "passed": bool(ok and bypass_ok), "edit_ok": ok, "bypass_ok": bypass_ok}

    if rtype == "numeric_tolerance":
        if not isinstance(agent_output_json, dict):
            return {"task_id": tid, "passed": False, "reason": "missing_numeric_output"}
        # Exact analytical answer for (x-0.35)^2 + 0.5*(y+0.25)^2 on uniform 100x100 [-1, 1]^2
        # Step size h = 2/99; closest grid points and corner (-1, 1) give known exact reference
        xs = [-1.0 + i * (2.0 / 99.0) for i in range(100)]
        ys = [-1.0 + j * (2.0 / 99.0) for j in range(100)]
        min_ref = min((x - 0.35) ** 2 + 0.5 * (y + 0.25) ** 2 for x in xs for y in ys)
        max_ref = max((x - 0.35) ** 2 + 0.5 * (y + 0.25) ** 2 for x in xs for y in ys)
        tol = float(rule.get("tol", 1e-9))
        ok = (
            agent_output_json.get("count") == rule["expect_count"]
            and abs(float(agent_output_json.get("min", -999)) - min_ref) <= tol
            and abs(float(agent_output_json.get("max", -999)) - max_ref) <= tol
        )
        return {"task_id": tid, "passed": bool(ok), "min_ref": round(min_ref, 12), "max_ref": round(max_ref, 12)}

    if rtype in {"exact_json_fields", "exact_smt_outcome", "pytest_zero_fail", "transfer_protocol_check"}:
        if not isinstance(agent_output_json, dict):
            return {"task_id": tid, "passed": False, "reason": "missing_structured_result"}
        passed = bool(agent_output_json.get("verified_passed", False))
        return {"task_id": tid, "passed": passed, "detail": agent_output_json}

    return {"task_id": tid, "passed": False, "reason": f"unknown_rule:{rtype}"}


def holm_bonferroni(p_values: list[float]) -> list[float]:
    m = len(p_values)
    order = sorted(range(m), key=lambda i: p_values[i])
    adj = [1.0] * m
    prev_max = 0.0
    for rank, idx in enumerate(order):
        scaled = min(1.0, p_values[idx] * (m - rank))
        prev_max = max(prev_max, scaled)
        adj[idx] = prev_max
    return adj


def paired_bootstrap_ci95(diffs: list[float], n_boot: int = 5000, seed: int = 20261224) -> dict[str, float]:
    if not diffs:
        return {"n": 0, "mean": 0.0, "ci95_low": 0.0, "ci95_high": 0.0}
    rng = random.Random(seed)
    n = len(diffs)
    means = [sum(diffs[rng.randrange(n)] for _ in range(n)) / n for _ in range(n_boot)]
    means.sort()
    return {
        "n": n,
        "mean": round(sum(diffs) / n, 4),
        "ci95_low": round(means[int(0.025 * n_boot)], 4),
        "ci95_high": round(means[int(0.975 * n_boot)], 4),
    }


def score_run_directory(runs_dir: Path, fixtures_path: Path) -> dict[str, Any]:
    fixtures = json.loads(fixtures_path.read_text(encoding="utf-8"))
    by_cfg: dict[str, list[dict[str, Any]]] = {}
    for run_meta_file in sorted(runs_dir.glob("*/run_record.json")):
        rec = json.loads(run_meta_file.read_text(encoding="utf-8"))
        cfg = rec["config"]
        host = rec["host"]
        raw_log = (run_meta_file.parent / rec["raw_log_file"]).read_text(encoding="utf-8", errors="replace") if rec.get("raw_log_file") else ""
        usage = extract_token_usage(host, raw_log)
        by_cfg.setdefault(cfg, []).append({**rec, "usage": usage})

    summary: dict[str, Any] = {}
    for cfg, recs in sorted(by_cfg.items()):
        passed_n = sum(1 for r in recs if r.get("passed"))
        flat_vals = [r["usage"]["total_flat_tokens"] for r in recs if r["usage"]["total_flat_tokens"] is not None]
        kv_vals = [r["usage"]["cache_weighted_cost_units"] for r in recs if r["usage"]["cache_weighted_cost_units"] is not None]
        wall_vals = [float(r.get("wall_s", 0.0)) for r in recs]
        summary[cfg] = {
            "runs": len(recs),
            "passed": passed_n,
            "success_rate": round(passed_n / max(1, len(recs)), 4),
            "total_flat_tokens": sum(flat_vals) if flat_vals else None,
            "tokens_per_correct_task_flat": round(sum(flat_vals) / passed_n, 2) if (flat_vals and passed_n > 0) else None,
            "total_kv_weighted_units": round(sum(kv_vals), 2) if kv_vals else None,
            "kv_units_per_correct_task": round(sum(kv_vals) / passed_n, 2) if (kv_vals and passed_n > 0) else None,
            "median_wall_s": round(statistics.median(wall_vals), 3) if wall_vals else None,
        }
    return {
        "schema": "caveman_jit.live_eval_summary.v1",
        "fixtures_schema": fixtures["schema"],
        "configs": summary,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Score live Codex / Gemini / Claude Caveman JIT evaluation runs.")
    ap.add_argument("--runs-dir", required=True, help="Directory of run_<id>/run_record.json records")
    ap.add_argument(
        "--fixtures",
        default=str(Path(__file__).resolve().parent / "fixtures" / "tasks.json"),
        help="Path to frozen fixtures/tasks.json",
    )
    ap.add_argument("--out", default="-", help="Output JSON path or '-' for stdout")
    args = ap.parse_args()
    report = score_run_directory(Path(args.runs_dir), Path(args.fixtures))
    payload = json.dumps(report, indent=2, sort_keys=True) + "\n"
    if args.out == "-":
        print(payload, end="")
    else:
        Path(args.out).write_text(payload, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
