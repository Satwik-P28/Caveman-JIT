# User-Executable Live Host Evaluation Guide (Claude Code, OpenAI Codex & Gemini CLI)

Because `claude`, `codex`, and `gemini` CLIs are absent inside this sandbox VM, run these exact commands on your local workstation to complete Gates **G4** (native host integration), **G7** (live paired A–E effectiveness), and **G8** (live bidirectional cross-model transfer).

## 1. Validate Package & Install Locally
```bash
cd /path/to/caveman-jit

# Validate SKILL.md against Agent Skills + OpenAI Codex quick_validate rules
python3 install/install.py --validate-skill

# Install user-global for Claude Code (~/.claude/skills), Codex (~/.agents/skills),
# Gemini CLI (~/.gemini/skills) + CLI shim (~/.local/bin/cjit)
python3 install/install.py --target all --scope user

# Optional: start workspace-scoped warm worker daemon for ~84ms CLI turns
cjit worker start --workspace /path/to/repo

# Confirm PATH includes ~/.local/bin and runtime health is green
cjit doctor --format compact
```

## 2. Verify Native Discovery & Explicit Invocation
- **Claude Code:** Launch `claude` inside a fresh test repo. Verify `/skills` lists `caveman-jit`. Invoke `/caveman-jit` directly and also test implicit triggering by asking: `"Audit this repository's Python AST dangerous calls, import cycles, and test count."`
- **OpenAI Codex (`>= 0.176.0`):** Launch `codex` inside a fresh test repo. Note Codex omits skill descriptions by default unless `[features] omit_skill_descriptions = false` is set in `~/.codex/config.toml`. Invoke `$caveman-jit` or select via `/skills`.
- **Gemini CLI:** Launch `gemini` inside a repo containing `.agents/skills/caveman-jit` or with `~/.gemini/skills/caveman-jit` installed. Confirm `caveman-jit` appears in skill discovery and executes `cjit exec`.

## 3. Run Bidirectional Cross-Model Transfer (Claude Code ↔ Codex)
```bash
# Create two clean isolated test workspaces
mkdir -p /tmp/cjit_eval/{repo_a,repo_b}
cat <<'EOF' > /tmp/cjit_eval/repo_a/mod_a.py
def compute(x, y):
    return (x + y) * 2
EOF
cat <<'EOF' > /tmp/cjit_eval/repo_b/app_b.py
def metric(vals):
    return sum(vals) / len(vals)
EOF
```
1. **Claude Code Session (`repo_a`):**
   `cd /tmp/cjit_eval/repo_a && claude`
   Prompt:
   `Use /caveman-jit to compile and activate a reusable shared harness named portable_py_audit that runs swe.repo_inventory and swe.symbol_extract, verify it on repo_a with sample_inputs={}, and return the harness ID and ev: reference.`
2. **Exit Claude Code.** Inspect `~/.cjit/shared_registry.sqlite`:
   `cjit find portable_py_audit --format json`
3. **Codex Session (unseen `repo_b`):**
   `cd /tmp/cjit_eval/repo_b && codex`
   Prompt:
   `Use $caveman-jit to find and execute portable_py_audit on this repo without re-synthesizing, verify 1 symbol found, and record token/turn usage.`
4. **Test Live Dependency Invalidation:**
   `cjit invalidate --harness-id <HARNESS_ID> --scope shared --reason "live_dep_bump"`
   Confirm next Codex `cjit exec <HARNESS_ID>` refuses execution cleanly (`status=blocked`, state=`Invalidated`).
5. **Reverse Direction:** Repeat creating a `portable_stats` (`sci.exact_stats`) shared harness in Codex first, exiting, and executing from a fresh Claude Code session.

## 4. Score Transcripts & Resource Ledgers (Zero Paid Inference)
After finishing paired runs for Configs A–E (`REAL_AGENT_PROTOCOL.md`), run the zero-cost scorer against exported Claude/Codex JSONL transcripts and workspace `.cjit/`:
```bash
python3 evaluation/score_host_session.py \
  --workspace /tmp/cjit_eval/repo_b \
  --transcript ~/.claude/projects/<slug>/<session_id>.jsonl \
  --out evaluation/live_host_scores.json
```

## 5. Clean Uninstallation
```bash
python3 install/install.py --uninstall --scope user
python3 install/install.py --status
```
