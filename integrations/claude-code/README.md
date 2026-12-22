# Claude Code Integration

## Installation
```bash
# User-global (~/.claude/skills/caveman-jit + ~/.local/bin/cjit)
python3 install/install.py --target claude --scope user

# Project-local (<project>/.claude/skills/caveman-jit)
python3 install/install.py --target claude --scope project --project /path/to/repo
```

## Invocation
- **Auto-discovery:** Claude Code reads the `SKILL.md` frontmatter `description` and loads `caveman-jit` when relevant.
- **Explicit:** `/caveman-jit`

## Optional Hooks (Opt-In Only)
The installer **never** edits `~/.claude/settings.json` silently. If you want deterministic session-start health or post-tool reminders, inspect `hooks.example.json` and merge explicitly or pass `--with-claude-hooks` on project scope.
