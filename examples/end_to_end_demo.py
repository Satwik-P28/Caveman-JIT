#!/usr/bin/env python3
"""Runnable end-to-end vertical slice demo:
Claude Code compiles & verifies -> promotes to shared registry -> Codex reuses on unseen repo ->
dependency changes trigger automatic invalidation.
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from caveman_jit.compiler import compile_composition  # noqa: E402
from caveman_jit.ir import CJIRProgram  # noqa: E402
from caveman_jit.primitives import build_default_primitives  # noqa: E402
from caveman_jit.registry import CapabilityRegistry  # noqa: E402
from caveman_jit.scheduler import BoundedExecutionEngine  # noqa: E402
from caveman_jit.verification import run_layered_verification  # noqa: E402


def main() -> int:
    prims = build_default_primitives()
    with tempfile.TemporaryDirectory(prefix="cjit_demo_") as td:
        base = Path(td)
        repo_a = base / "repo_a"
        repo_b = base / "repo_b"
        repo_a.mkdir()
        repo_b.mkdir()
        (repo_a / "a.py").write_text("def greet(name): return f'hi {name}'\n", encoding="utf-8")
        (repo_b / "b.py").write_text("class Worker:\n    def run(self): return 42\n", encoding="utf-8")

        proj_reg = CapabilityRegistry(repo_a / ".cjit" / "registry.sqlite", scope="project_private")
        shared_reg = CapabilityRegistry(base / "shared_registry.sqlite", scope="shared")

        # 1. Claude Code builds, verifies, activates, and promotes harness
        prog = compile_composition(
            name="repo_health_audit",
            steps=[
                {"id": "inv", "kind": "PRIMITIVE", "op_ref": "swe.repo_inventory", "args": {"max_files": 50}},
                {"id": "syms", "kind": "PRIMITIVE", "op_ref": "swe.symbol_extract", "args": {}, "depends_on": ["inv"]},
            ],
            inputs={},
            outputs={"inventory": "inv", "symbols": "syms"},
            primitives=prims,
            origin_adapter="claude-code",
            origin_model="claude-host",
        )
        ver = run_layered_verification(
            prog,
            available_primitives=prims.all_specs(),
            sample_inputs={},
            hmac_key=proj_reg.verifier_hmac_key,
        )
        hid = proj_reg.register_harness(
            prog,
            dependencies={"python_ast_schema": "3.12"},
            origin_adapter="claude-code",
            origin_model="claude-host",
            initial_state="Generated",
        )
        proj_reg.transition(hid, "Tested", reason="demo_test")
        proj_reg.transition(hid, "Verified", verification_level=ver.highest_level, verification_evidence=ver.to_dict())
        proj_reg.transition(hid, "Active")
        proj_reg.promote_to_shared(hid, shared_reg)

        # 2. Codex retrieves & executes on repo_b with ZERO model inference calls
        item = shared_reg.get(hid)
        assert item is not None
        with BoundedExecutionEngine(prims, max_workers=2) as eng:
            res = eng.execute_cjir(CJIRProgram.from_dict(item["cjir"]), {}, workspace_root=repo_b)

        # 3. Upstream dependency change triggers invalidation
        invalidated = shared_reg.invalidate_by_dependency("python_ast_schema", "3.13")

        print(json.dumps({
            "harness_id": hid,
            "verification_level": ver.highest_level,
            "codex_reuse_status": res["status"],
            "repo_b_symbols": res["outputs"]["symbols"]["symbol_count"],
            "invalidated_on_upgrade": invalidated,
        }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
