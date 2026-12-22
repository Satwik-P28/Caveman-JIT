# Installation Guide

Caveman JIT requires **Python 3.12+** (core runtime uses standard library only). Optional packages (`bubblewrap`, `z3-solver`, `hypothesis`, `sympy`, `pyyaml`, `pytest`) enable OS kernel sandboxing for untrusted L3 code and SMT/property verification.

## One-Command Installation

```bash
# Inspect skill validity first
python3 install/install.py --validate-skill

# Install for Claude Code only (user-global)
python3 install/install.py --target claude --scope user

# Install for OpenAI Codex only (user-global)
python3 install/install.py --target codex --scope user

# Install for BOTH Claude Code and OpenAI Codex simultaneously (user-global + ~/.local/bin/cjit)
python3 install/install.py --target all --scope user

# Project-local installation
python3 install/install.py --target all --scope project --project /path/to/repo
```

## Installed Locations
- **Claude Code (user):** `~/.claude/skills/caveman-jit` (plus `~/.local/bin/cjit` shim)
- **Claude Code (project):** `<repo>/.claude/skills/caveman-jit`
- **OpenAI Codex (user):** `~/.agents/skills/caveman-jit`
- **OpenAI Codex (project):** `<repo>/.agents/skills/caveman-jit` (also discovered by Antigravity)

The installer **never** edits `~/.claude/settings.json` or `~/.codex/config.toml` silently, refuses to overwrite existing files without `--force`, and preserves all unrelated skills.

## Codex CLI >= 0.176.0 Note
Codex CLI `0.176.0+` omits skill descriptions from the initial catalog by default. Invoke explicitly with `$caveman-jit` or `/skills`, or opt into descriptions in `~/.codex/config.toml`:
```toml
[features]
omit_skill_descriptions = false
```

## Verify, Rollback, Uninstall
```bash
cjit doctor --format compact
python3 install/install.py --status
python3 install/install.py --rollback --scope user
python3 install/install.py --uninstall --scope user
```
