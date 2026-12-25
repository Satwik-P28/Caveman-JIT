#!/usr/bin/env python3
"""Zero-cost session transcript & `.cjit/accounting.jsonl` scorer for real Claude Code / Codex sessions."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC = REPO_ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from caveman_jit.accounting import load_ledger_summary  # noqa: E402


def parse_host_transcript(path: Path) -> dict[str, Any]:
    """Parse Claude Code or Codex JSONL transcript extracting real usage & tool turns when present."""
    turns = 0
    tool_calls = 0
    cjit_calls = 0
    input_tok = 0
    output_tok = 0
    cache_read_tok = 0
    cache_create_tok = 0
    telemetry_found = False

    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.strip():
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        role = rec.get("role") or rec.get("type")
        if role in {"assistant", "message"}:
            turns += 1
        msg = rec.get("message") if isinstance(rec.get("message"), dict) else rec
        usage = msg.get("usage") or rec.get("usage")
        if isinstance(usage, dict):
            telemetry_found = True
            input_tok += int(usage.get("input_tokens", 0) or 0)
            output_tok += int(usage.get("output_tokens", 0) or 0)
            cache_read_tok += int(usage.get("cache_read_input_tokens", usage.get("cached_tokens", 0)) or 0)
            cache_create_tok += int(usage.get("cache_creation_input_tokens", 0) or 0)
        raw_str = json.dumps(rec)
        if '"tool_use"' in raw_str or '"function_call"' in raw_str or '"command"' in raw_str:
            tool_calls += 1
            if "cjit" in raw_str:
                cjit_calls += 1

    return {
        "transcript_path": str(path),
        "telemetry_available": telemetry_found,
        "assistant_turns": turns,
        "tool_calls": tool_calls,
        "cjit_calls": cjit_calls,
        "input_tokens": input_tok,
        "output_tokens": output_tok,
        "cache_read_tokens": cache_read_tok,
        "cache_create_tokens": cache_create_tok,
        "total_tokens_observed": input_tok + output_tok,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Score real Claude Code / Codex transcripts + .cjit resource ledger")
    ap.add_argument("--workspace", required=True, help="Workspace path containing .cjit/")
    ap.add_argument("--transcript", default=None, help="Optional JSONL transcript path exported by Claude/Codex")
    ap.add_argument("--out", default=None, help="Optional JSON output path")
    args = ap.parse_args(argv)

    ledger = load_ledger_summary(Path(args.workspace)).to_dict()
    report: dict[str, Any] = {
        "schema": "cjit.live_score.v1",
        "workspace": str(Path(args.workspace).resolve()),
        "cjit_ledger": ledger,
        "host_transcript": parse_host_transcript(Path(args.transcript)) if args.transcript else None,
    }
    rendered = json.dumps(report, indent=2, sort_keys=True)
    if args.out:
        Path(args.out).write_text(rendered, encoding="utf-8")
    print(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
