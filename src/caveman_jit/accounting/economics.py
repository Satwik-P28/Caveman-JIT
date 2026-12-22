"""Separate multi-resource ledger (never collapses tokens, CPU, memory, latency, USD blindly)."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class ResourceLedger:
    """Tracks separate resource channels explicitly."""

    tokens_in_proxy: float = 0.0
    tokens_out_proxy: float = 0.0
    tokens_cached_observed: float = 0.0
    model_calls: int = 0
    cpu_ms: float = 0.0
    wall_ms: float = 0.0
    peak_mem_mb: float = 0.0
    usd_spend: float = 0.0
    compile_tokens_proxy: float = 0.0
    verify_tokens_proxy: float = 0.0
    recovery_tokens_proxy: float = 0.0
    executions_ok: int = 0
    executions_failed: int = 0
    guard_failures: int = 0

    @property
    def total_tokens_proxy(self) -> float:
        return self.tokens_in_proxy + self.tokens_out_proxy

    def add(self, other: "ResourceLedger") -> None:
        self.tokens_in_proxy += other.tokens_in_proxy
        self.tokens_out_proxy += other.tokens_out_proxy
        self.tokens_cached_observed += other.tokens_cached_observed
        self.model_calls += other.model_calls
        self.cpu_ms += other.cpu_ms
        self.wall_ms += other.wall_ms
        self.peak_mem_mb = max(self.peak_mem_mb, other.peak_mem_mb)
        self.usd_spend += other.usd_spend
        self.compile_tokens_proxy += other.compile_tokens_proxy
        self.verify_tokens_proxy += other.verify_tokens_proxy
        self.recovery_tokens_proxy += other.recovery_tokens_proxy
        self.executions_ok += other.executions_ok
        self.executions_failed += other.executions_failed
        self.guard_failures += other.guard_failures

    def to_dict(self) -> dict[str, Any]:
        return {
            "tokens_in_proxy": round(self.tokens_in_proxy, 2),
            "tokens_out_proxy": round(self.tokens_out_proxy, 2),
            "total_tokens_proxy": round(self.total_tokens_proxy, 2),
            "tokens_cached_observed": round(self.tokens_cached_observed, 2),
            "model_calls": self.model_calls,
            "cpu_ms": round(self.cpu_ms, 3),
            "wall_ms": round(self.wall_ms, 3),
            "peak_mem_mb": round(self.peak_mem_mb, 2),
            "usd_spend": round(self.usd_spend, 6),
            "compile_tokens_proxy": round(self.compile_tokens_proxy, 2),
            "verify_tokens_proxy": round(self.verify_tokens_proxy, 2),
            "recovery_tokens_proxy": round(self.recovery_tokens_proxy, 2),
            "executions_ok": self.executions_ok,
            "executions_failed": self.executions_failed,
            "guard_failures": self.guard_failures,
            "accounting_note": "token counts are calibrated text-length proxies unless host provides billed usage",
        }


def append_ledger_event(workspace_root: Path | str, event: dict[str, Any]) -> None:
    log_path = Path(workspace_root).resolve() / ".cjit" / "accounting.jsonl"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    rec = {"ts": time.time(), **event}
    with log_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, sort_keys=True) + "\n")


def load_ledger_summary(workspace_root: Path | str) -> ResourceLedger:
    log_path = Path(workspace_root).resolve() / ".cjit" / "accounting.jsonl"
    total = ResourceLedger()
    if not log_path.exists():
        return total
    for line in log_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        rec = json.loads(line)
        total.tokens_in_proxy += float(rec.get("tokens_in_proxy", 0.0))
        total.tokens_out_proxy += float(rec.get("tokens_out_proxy", 0.0))
        total.model_calls += int(rec.get("model_calls", 0))
        total.cpu_ms += float(rec.get("cpu_ms", 0.0))
        total.wall_ms += float(rec.get("wall_ms", 0.0))
        total.peak_mem_mb = max(total.peak_mem_mb, float(rec.get("peak_mem_mb", 0.0)))
        total.executions_ok += 1 if rec.get("ok") else 0
        total.executions_failed += 0 if rec.get("ok", True) else 1
        total.guard_failures += 1 if rec.get("guard_failed") else 0
    return total
