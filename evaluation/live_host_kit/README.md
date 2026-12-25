# Caveman JIT — Portable Live-Host Evaluation Package (`Codex` / `Gemini` / `Claude`)

This self-contained kit lets a developer or researcher run **paired real-agent comparisons (`A–E`)** on any machine with pre-authenticated local `codex`, `gemini`, or `claude` subscriptions — without mocking model outputs or leaking private host secrets.

## 1. Prerequisites Check & Exact Install / Uninstall Commands

Verify packaged skill validity and environment dependencies cleanly (zero elevated privileges):
```bash
python3 install/install.py --validate-skill
```

Project-scoped isolation install (recommended for clean experiments):
```bash
python3 install/install.py --target codex   --scope project --project /path/to/repo --mode copy
python3 install/install.py --target gemini  --scope project --project /path/to/repo --mode copy
python3 install/install.py --target claude  --scope project --project /path/to/repo --mode copy
```

User-global install (all hosts at once):
```bash
python3 install/install.py --target all --scope user
```

Exact clean uninstallation (restores clean filesystem verified by SHA manifest):
```bash
python3 install/install.py --uninstall --scope project --project /path/to/repo
# or user scope:
python3 install/install.py --uninstall --scope user
```

## 2. Host-Specific Activation Notes

- **Codex CLI (`codex`):** Discovers project skills automatically under `<repo>/.agents/skills/caveman-jit/SKILL.md` (or `~/.agents/skills/caveman-jit`). Rollout telemetry is emitted via `codex exec --json` (`input_tokens`, `cached_input_tokens`, `output_tokens`, `reasoning_output_tokens`).
- **Gemini CLI (`gemini`):** Discovers project skills under `<repo>/.agents/skills/caveman-jit/SKILL.md` (or `~/.gemini/skills/caveman-jit`). Structured stats are collected via `gemini -p ... --output-format json` (`stats.models.*.tokens`).
- **Claude Code (`claude`):** Discovers skills under `<repo>/.claude/skills/caveman-jit/SKILL.md` (or `~/.claude/skills/caveman-jit`). Stream telemetry is collected via `claude -p ... --output-format stream-json` (`usage.input_tokens`, `cache_read_input_tokens`, `cache_creation_input_tokens`, `output_tokens`).

## 3. Running Paired Evaluation (`A` Vanilla -> `E` Phase IV CJIT)

To run all 7 frozen fixtures cleanly in an isolated `/tmp` workspace (automatically installs before `D`/`E`, scores tokens/KV-weighted cost/correctness, scrubs PII/secrets, and cleanly uninstalls on exit):
```bash
for cfg in A_vanilla B_concise_only C_native_tools D_phase2_cjit E_phase4_cjit; do
  ./evaluation/live_host_kit/run_live_eval.sh codex "$cfg"
  ./evaluation/live_host_kit/run_live_eval.sh gemini "$cfg"
done
```

If `codex`, `gemini`, or `claude` is absent on `PATH`, the runner exits with code `3` (`PENDING_LIVE_HOST_RUN`) and never synthesizes fake model sessions.

## 4. Scoring, Statistical Analysis & Privacy Redaction

Manual scoring / redaction on an existing runs folder:
```bash
python3 evaluation/live_host_kit/score_results.py \
  --runs-dir evaluation/live_runs/<run_dir>/runs \
  --out summary_raw.json

python3 evaluation/live_host_kit/export_redacted.py \
  --input summary_raw.json \
  --output summary_redacted.json
```

Primary endpoint checked: **Total inference tokens (and KV-cache-weighted cost) per correctly completed task**, paired with one-sided bootstrap non-inferiority ($\text{CI}_{95,\text{low}}(\text{Succ}_E - \text{Succ}_A) \ge -2.0\%$). `export_redacted.py` fails closed if any API secret, `/home/...` / `/Users/...` path, or email remains unredacted.

## 5. Cross-Model Capability Transfer & Drift Experiment (§8)

1. Run **Session 1 (`codex`)** on Fixture `T7_cross_session_transfer_and_drift`: compiles & HMAC-verifies an audit harness in `repo_a`, promotes to shared scope (`~/.cjit/shared_registry.sqlite`). Exit session.
2. Run **Session 2 (`gemini` or `claude`)** pointing `CJIT_HOME` to the same shared root over unseen `repo_b`: discovers existing `Active` harness (`cjit find`), checks live dependencies, executes via `cjit exec` without model recompilation.
3. Mutate `repo_b/schema.json` and run again: confirm immediate guard miss + `Active -> Invalidated` lifecycle transition.
4. Repeat in reverse (`gemini` -> `codex`).
