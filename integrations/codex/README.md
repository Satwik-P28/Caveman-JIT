# OpenAI Codex Integration

## Installation
```bash
# User-global (~/.agents/skills/caveman-jit + ~/.local/bin/cjit)
python3 install/install.py --target codex --scope user

# Project-local (<project>/.agents/skills/caveman-jit)
python3 install/install.py --target codex --scope project --project /path/to/repo
```

## Invocation & Codex >= 0.176.0 Discovery Nuance
Starting in Codex CLI `0.176.0`, Codex sets `omit_skill_descriptions = true` by default — the initial catalog shows only skill names and locations (`caveman-jit`).
- **Explicit invocation (always works):** `$caveman-jit` or `/skills`.
- **Optional description visibility:** Add to `~/.codex/config.toml` yourself (the installer **never** mutates your global config silently):
  ```toml
  [features]
  omit_skill_descriptions = false
  ```

## Sandbox & Cross-Model Sharing
- Codex's default sandbox may restrict user namespaces or writes outside the workspace. If `cjit doctor` reports `bwrap_available=false` inside a nested sandbox, Caveman JIT automatically fails closed for arbitrary L3 code and executes only trusted L0/L1/L2 primitives.
- Harnesses promoted explicitly to `~/.cjit/shared_registry.sqlite` are directly reusable between Claude Code and Codex.
