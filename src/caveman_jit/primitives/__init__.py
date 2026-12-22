"""Default trusted L0 primitive library builder."""

from __future__ import annotations

from .base import PrimitiveLibrary, PrimitiveSpec
from .infra_ops import register_infra_primitives
from .research_ops import register_research_primitives
from .scientific import register_scientific_primitives, safe_eval_expr
from .swe import register_swe_primitives


def build_default_primitives() -> PrimitiveLibrary:
    lib = PrimitiveLibrary()
    register_swe_primitives(lib)
    register_scientific_primitives(lib)
    register_research_primitives(lib)
    register_infra_primitives(lib)
    return lib


__all__ = ["PrimitiveLibrary", "PrimitiveSpec", "build_default_primitives", "safe_eval_expr"]
