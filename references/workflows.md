# Advanced Workflows: Compose, Compile, Trace JIT, CEGAR & Cross-Model Reuse

Load only when executing L2 composition, L3 synthesis, trace specialization, or cross-model harness sharing.

## 1. Typed L2 Composition (`exec` or `compose` + `compile`)
Run and optionally persist an L2 primitive DAG in one call:
```bash
cjit exec '{"name":"audit_dag","steps":[{"id":"n0","kind":"PRIMITIVE","op_ref":"swe.repo_inventory"},{"id":"n1","kind":"PRIMITIVE","op_ref":"swe.import_dep_graph","depends_on":["n0"]}],"outputs":{"inv":"n0","deps":"n1"},"register":true,"activate":true}'
```
Or separately: `cjit compose @spec.json --out prog.json` -> `cjit compile @prog.json --activate`.

## 2. Sandboxed L3 Synthesis & Verification
- Check isolation first: `cjit doctor --format compact` must report `bwrap_available=true`.
- Any harness containing `SANDBOX_EXEC` requires `sample_inputs` contract verification before activation (`--scope shared` additionally rejects hardcoded home/user paths and secret patterns).
- Bounded CEGAR (`max_repairs = 2`) may fix implementation or tighten guards only against an **immutable** oracle; unresolved failures escalate to host model.

## 3. Trace JIT (`cjit trace`) & Dependency Invalidation
- Record repeated cold ops: `cjit exec swe.repo_inventory --record-trace --trace-id tr1` (or `cjit trace record ...`).
- Mine & replay-qualify: `cjit trace specialize --min-occurrences 2`. Guard degree > 4 falls back (`megamorphic_fallback`).
- Live guarded dependency keys (`repo`, `workspace`, `python`, `bwrap`) are checked at execution time; manual dependency bumps run `cjit invalidate --dep-key <k> --new-fingerprint <fp> --scope <project_private|shared>`.

## 4. Cross-Model Sharing (Claude Code <-> Codex)
- Default writes go to `<workspace>/.cjit/registry.sqlite` (`project_private`).
- Parameterize paths and pass explicit `--scope shared` to publish verified harnesses into `~/.cjit/shared_registry.sqlite`. Imported bundles always land in `Quarantined` until re-verified locally.
