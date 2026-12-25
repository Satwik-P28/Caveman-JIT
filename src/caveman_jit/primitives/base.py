"""Primitive specification and trusted L0 registry."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping

from ..ir.types import CJIRType, validate_value
from ..sandbox.capabilities import PathSecurityError


@dataclass(frozen=True)
class PrimitiveSpec:
    """Metadata and callable for a trusted L0 deterministic primitive."""

    name: str
    domain: str  # "swe" | "scientific" | "research" | "infra"
    description: str
    input_types: Mapping[str, CJIRType]
    output_type: CJIRType
    effects: tuple[str, ...]
    capabilities: tuple[str, ...]
    fn: Callable[..., Any]
    cost_class: str = "micro"  # "micro" | "low" | "medium"
    tags: tuple[str, ...] = ()


class PrimitiveLibrary:
    """Registry of trusted L0 deterministic primitives."""

    def __init__(self) -> None:
        self._specs: dict[str, PrimitiveSpec] = {}

    def register(self, spec: PrimitiveSpec) -> None:
        self._specs[spec.name] = spec

    def get(self, name: str) -> PrimitiveSpec:
        if name not in self._specs:
            raise KeyError(f"Unknown primitive: {name!r}")
        return self._specs[name]

    def has(self, name: str) -> bool:
        return name in self._specs

    def all_specs(self) -> dict[str, PrimitiveSpec]:
        return dict(self._specs)

    def search(self, query: str) -> list[PrimitiveSpec]:
        q = query.lower().strip()
        if not q:
            return list(self._specs.values())
        tokens = [t for t in q.replace("-", " ").replace("_", " ").split() if t]
        scored: list[tuple[int, PrimitiveSpec]] = []
        for spec in self._specs.values():
            hay = " ".join(
                [spec.name, spec.domain, spec.description, " ".join(spec.tags)]
            ).lower()
            score = sum(2 if t in spec.name.lower() else (1 if t in hay else 0) for t in tokens)
            if score > 0:
                scored.append((score, spec))
        scored.sort(key=lambda item: (-item[0], item[1].name))
        return [s for _, s in scored]

    def execute(
        self,
        name: str,
        args: Mapping[str, Any],
        workspace_root: Path | None = None,
    ) -> Any:
        spec = self.get(name)
        kwargs = dict(args)
        ws_path = Path(workspace_root).resolve() if workspace_root is not None else None
        if ws_path is not None:
            if "workspace_root" in kwargs:
                caller_ws = Path(str(kwargs["workspace_root"])).resolve()
                if caller_ws != ws_path:
                    raise PathSecurityError(
                        f"Caller cannot override workspace_root ({caller_ws} != {ws_path})"
                    )
            if "FS_READ" in spec.effects or "workspace_root" in kwargs:
                kwargs["workspace_root"] = str(ws_path)
        for arg_name, val in kwargs.items():
            if arg_name in spec.input_types:
                ok, msg = validate_value(val, spec.input_types[arg_name], workspace_root=ws_path)
                if not ok:
                    raise ValueError(f"Invalid argument {arg_name!r} for {name}: {msg}")
        return spec.fn(**kwargs)
