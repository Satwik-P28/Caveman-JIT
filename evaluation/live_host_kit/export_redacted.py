#!/usr/bin/env python3
"""Privacy-preserving exporter for live-host evaluation summaries (fails closed if PII/secrets remain)."""

from __future__ import annotations

import argparse
import json
import os
import re
from pathlib import Path
from typing import Any

_SECRET_RE = re.compile(
    r"(sk-[A-Za-z0-9_-]{16,}"
    r"|github_pat_[A-Za-z0-9_]{16,}"
    r"|gh[pousr]_[A-Za-z0-9]{20,}"
    r"|glpat-[A-Za-z0-9_-]{16,}"
    r"|hf_[A-Za-z0-9]{20,}"
    r"|(?:AKIA|ASIA)[0-9A-Z]{16}"
    r"|AIza[0-9A-Za-z_-]{30,}"
    r"|eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"
    r"|Bearer\s+[A-Za-z0-9._-]{16,}"
    r"|/opt/antigravity/tokens"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----)",
    re.I,
)
_USER_PATH_RE = re.compile(r"(/(?:home|Users)/[A-Za-z0-9_.-]+|[A-Za-z]:\\Users\\[A-Za-z0-9_.-]+)")
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def scrub_text(text: str, *, extra_prefixes: list[str] | None = None) -> str:
    out = _SECRET_RE.sub("[REDACTED_SECRET]", text)
    for pref in extra_prefixes or []:
        if pref and len(pref) > 3:
            out = out.replace(pref, "<WORKSPACE>")
    out = _USER_PATH_RE.sub("<USER_HOME>", out)
    out = _EMAIL_RE.sub("<EMAIL>", out)
    return out


def scrub_obj(obj: Any, *, extra_prefixes: list[str] | None = None) -> Any:
    if isinstance(obj, str):
        return scrub_text(obj, extra_prefixes=extra_prefixes)
    if isinstance(obj, list):
        return [scrub_obj(v, extra_prefixes=extra_prefixes) for v in obj]
    if isinstance(obj, dict):
        return {k: scrub_obj(v, extra_prefixes=extra_prefixes) for k, v in obj.items() if k not in {"raw_prompt", "env", "api_key"}}
    return obj


def export_redacted(input_json: Path, output_json: Path, *, workspace_root: str | None = None) -> dict[str, Any]:
    raw = json.loads(input_json.read_text(encoding="utf-8"))
    prefixes = [os.path.expanduser("~"), str(Path.home())]
    if workspace_root:
        prefixes.append(str(Path(workspace_root).resolve()))
    cleaned = scrub_obj(raw, extra_prefixes=prefixes)
    serialized = json.dumps(cleaned, indent=2, sort_keys=True) + "\n"
    # Fail closed if any unredacted secret/home pattern remains
    if _SECRET_RE.search(serialized) or _USER_PATH_RE.search(serialized) or _EMAIL_RE.search(serialized):
        raise ValueError("Redaction verification failed: sensitive token, email, or home path remains in export")
    output_json.parent.mkdir(parents=True, exist_ok=True)
    output_json.write_text(serialized, encoding="utf-8")
    return cleaned


def main() -> int:
    ap = argparse.ArgumentParser(description="Redact secrets, home paths, and emails from evaluation output.")
    ap.add_argument("--input", required=True)
    ap.add_argument("--output", required=True)
    ap.add_argument("--workspace-root", default=None)
    args = ap.parse_args()
    export_redacted(Path(args.input), Path(args.output), workspace_root=args.workspace_root)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
