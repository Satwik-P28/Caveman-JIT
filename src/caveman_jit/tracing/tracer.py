"""Observable cold-path execution trace recorder (no hidden model reasoning required)."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..ir.serializer import compute_value_hash


@dataclass(frozen=True)
class TraceEvent:
    trace_id: str
    step_index: int
    op: str
    args: dict[str, Any]
    output_hash: str
    elapsed_ms: float
    status: str = "ok"
    arg_shapes: dict[str, str] = field(default_factory=dict)
    timestamp: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return {
            "trace_id": self.trace_id,
            "step_index": self.step_index,
            "op": self.op,
            "args": self.args,
            "output_hash": self.output_hash,
            "elapsed_ms": self.elapsed_ms,
            "status": self.status,
            "arg_shapes": self.arg_shapes,
            "timestamp": self.timestamp,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TraceEvent":
        return cls(
            trace_id=data["trace_id"],
            step_index=int(data["step_index"]),
            op=data["op"],
            args=dict(data.get("args", {})),
            output_hash=data["output_hash"],
            elapsed_ms=float(data.get("elapsed_ms", 0.0)),
            status=data.get("status", "ok"),
            arg_shapes=dict(data.get("arg_shapes", {})),
            timestamp=float(data.get("timestamp", time.time())),
        )


def infer_arg_shapes(args: dict[str, Any]) -> dict[str, str]:
    shapes: dict[str, str] = {}
    for k, v in sorted(args.items()):
        if isinstance(v, bool):
            shapes[k] = "bool"
        elif isinstance(v, int):
            shapes[k] = "int"
        elif isinstance(v, float):
            shapes[k] = "float"
        elif isinstance(v, str):
            shapes[k] = "str"
        elif isinstance(v, list):
            shapes[k] = "list"
        elif isinstance(v, dict):
            shapes[k] = f"dict({','.join(sorted(v.keys()))[:40]})"
        else:
            shapes[k] = type(v).__name__
    return shapes


def default_trace_path(workspace_root: Path | str) -> Path:
    return Path(workspace_root).resolve() / ".cjit" / "traces.jsonl"


class TraceRecorder:
    """Append-only observable execution trace log."""

    def __init__(self, trace_path: Path | str) -> None:
        self.trace_path = Path(trace_path)
        self.trace_path.parent.mkdir(parents=True, exist_ok=True)

    def record(
        self,
        trace_id: str,
        step_index: int,
        op: str,
        args: dict[str, Any],
        output: Any,
        elapsed_ms: float,
        status: str = "ok",
    ) -> TraceEvent:
        ev = TraceEvent(
            trace_id=trace_id,
            step_index=step_index,
            op=op,
            args=dict(args),
            output_hash=compute_value_hash(output),
            elapsed_ms=elapsed_ms,
            status=status,
            arg_shapes=infer_arg_shapes(args),
        )
        with self.trace_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(ev.to_dict(), sort_keys=True) + "\n")
        return ev

    def load_all(self) -> list[TraceEvent]:
        if not self.trace_path.exists():
            return []
        events: list[TraceEvent] = []
        for line in self.trace_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                events.append(TraceEvent.from_dict(json.loads(line)))
        return events

    def group_by_trace(self) -> dict[str, list[TraceEvent]]:
        grouped: dict[str, list[TraceEvent]] = {}
        for ev in self.load_all():
            grouped.setdefault(ev.trace_id, []).append(ev)
        for tid in grouped:
            grouped[tid].sort(key=lambda e: e.step_index)
        return grouped
