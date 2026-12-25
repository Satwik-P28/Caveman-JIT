# Installation Guide (`v0.3.0-rc`)

Caveman JIT requires **Python 3.12+** (core runtime uses standard library only). Optional packages (`bubblewrap`, `numpy`, `ripgrep`, `z3-solver`, `hypothesis`, `sympy`, `pyyaml`, `pytest`) accelerate OS kernel sandboxing, vectorized math sweeps, native repo search, and formal/property verification.

> **Startup Latency Note:** Standard `pyenv` shims add ~`370 ms` over direct `/usr/bin/python3 -S`. Running `install/install.py` automatically writes a fast direct-interpreter `/usr/bin/python3 -S` shim (~`237 ms` cold), and running `cjit worker start` drops CLI turn latency further to **~`84 ms`** (or **~`12.8 ms`** direct Unix socket RPC).

## One-Command Installation (Claude Code, Codex & Gemini CLI)

```bash
# Validate skill package (`SKILL.md`: 305 len/4 / 398 subword tokens; Agent Skills + Codex compliant)
/usr/bin/python3 install/install.py --validate-skill

# Install per target or all 3 hosts simultaneously (+ fast ~/.local/bin/cjit shim)
/usr/bin/python3 install/install.py --target claude --scope user
/usr/bin/python3 install/install.py --target codex --scope user
/usr/bin/python3 install/install.py --target gemini --scope user
/usr/bin/python3 install/install.py --target all --scope user

# Project-local installation (.claude/skills & shared .agents/skills for Codex/Gemini/Antigravity)
/usr/bin/python3 install/install.py --target all --scope project --project /path/to/repo
```

### Installing from Reproducible Release Archive (`dist/caveman-jit-0.3.0-rc.tar.gz`)

```bash
(cd dist && sha256sum -c caveman-jit-0.3.0-rc.tar.gz.sha256)
tar -xzf dist/caveman-jit-0.3.0-rc.tar.gz
cd caveman-jit-0.3.0-rc
/usr/bin/python3 install/install.py --validate-skill
/usr/bin/python3 install/install.py --target all --scope user
```

## Installed Locations
- **Claude Code:** `~/.claude/skills/caveman-jit` (user) · `<repo>/.claude/skills/caveman-jit` (project)
- **OpenAI Codex:** `~/.agents/skills/caveman-jit` (user) · `<repo>/.agents/skills/caveman-jit` (project)
- **Gemini CLI:** `~/.gemini/skills/caveman-jit` (user) · `<repo>/.agents/skills/caveman-jit` (project, shared with Codex/Antigravity)
- **Antigravity:** `~/.gemini/config/skills/caveman-jit` (`--target antigravity`)
- **CLI Shim:** `~/.local/bin/cjit` (`exec /usr/bin/python3 -S .../scripts/cjit "$@"`)

The installer preserves unrelated skills cleanly, never modifies `~/.claude/settings.json`, `~/.codex/config.toml`, or `~/.gemini/settings.json` without authorization, and refuses overwrites without `--force`.

## Quick Single-Turn Execution & Persistent Worker

```bash
cjit doctor --format compact
cjit worker start --workspace /path/to/repo
cjit exec swe.repo_inventory --workspace /path/to/repo --format compact
cjit worker stop --workspace /path/to/repo
```

## Rollback, Uninstall & Live Host Evaluation

```bash
/usr/bin/python3 install/install.py --status
/usr/bin/python3 install/install.py --rollback --scope user
/usr/bin/python3 install/install.py --uninstall --scope user
```

Live-host verification steps for Claude Code, Codex (`>= 0.176.0` `$caveman-jit` nuance), and Gemini CLI live in [`evaluation/LIVE_HOST_EVAL.md`](../evaluation/LIVE_HOST_EVAL.md).
