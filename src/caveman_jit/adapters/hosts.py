"""Model-agnostic host adapter descriptors exposing capability differences explicitly."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class HostAdapter:
    id: str
    display_name: str
    project_skill_dir: str
    user_skill_dir: str
    supports_pre_post_hooks: bool
    supports_description_catalog: bool
    supports_token_telemetry: bool
    invocation_hint: str
    notes: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "display_name": self.display_name,
            "project_skill_dir": self.project_skill_dir,
            "user_skill_dir": self.user_skill_dir,
            "supports_pre_post_hooks": self.supports_pre_post_hooks,
            "supports_description_catalog": self.supports_description_catalog,
            "supports_token_telemetry": self.supports_token_telemetry,
            "invocation_hint": self.invocation_hint,
            "notes": self.notes,
        }


HOST_ADAPTERS: dict[str, HostAdapter] = {
    "claude-code": HostAdapter(
        id="claude-code",
        display_name="Claude Code",
        project_skill_dir=".claude/skills/caveman-jit",
        user_skill_dir="~/.claude/skills/caveman-jit",
        supports_pre_post_hooks=True,
        supports_description_catalog=True,
        supports_token_telemetry=False,
        invocation_hint="/caveman-jit (or auto-discovered via description)",
        notes="Uses SKILL.md + optional PreToolUse/PostToolUse hooks in settings.json (opt-in only).",
    ),
    "codex": HostAdapter(
        id="codex",
        display_name="OpenAI Codex",
        project_skill_dir=".agents/skills/caveman-jit",
        user_skill_dir="~/.agents/skills/caveman-jit",
        supports_pre_post_hooks=False,
        supports_description_catalog=False,
        supports_token_telemetry=False,
        invocation_hint="$caveman-jit or /skills",
        notes=(
            "Codex CLI >=0.176.0 sets omit_skill_descriptions=true by default; invoke explicitly "
            "with $caveman-jit or opt into descriptions via [features] omit_skill_descriptions = false."
        ),
    ),
    "antigravity": HostAdapter(
        id="antigravity",
        display_name="Antigravity (Dev Environment)",
        project_skill_dir=".agents/skills/caveman-jit",
        user_skill_dir="~/.gemini/config/skills/caveman-jit",
        supports_pre_post_hooks=True,
        supports_description_catalog=True,
        supports_token_telemetry=False,
        invocation_hint="Auto-discovered via .agents/skills/caveman-jit/SKILL.md",
        notes="Development host; also shares .agents/skills convention with Codex.",
    ),
    "gemini-cli": HostAdapter(
        id="gemini-cli",
        display_name="Gemini CLI",
        project_skill_dir=".agents/skills/caveman-jit",
        user_skill_dir="~/.gemini/skills/caveman-jit",
        supports_pre_post_hooks=False,
        supports_description_catalog=True,
        supports_token_telemetry=False,
        invocation_hint="Auto-discovered via .agents/skills/caveman-jit or ~/.gemini/skills/caveman-jit",
        notes="Native Phase III installer target (--target gemini); invokes `cjit` CLI directly.",
    ),
    "cli": HostAdapter(
        id="cli",
        display_name="Standalone CLI",
        project_skill_dir=".cjit",
        user_skill_dir="~/.cjit",
        supports_pre_post_hooks=False,
        supports_description_catalog=False,
        supports_token_telemetry=False,
        invocation_hint="cjit <command>",
        notes="Direct deterministic CLI execution with zero LLM calls.",
    ),
}


def get_adapter(adapter_id: str) -> HostAdapter:
    if adapter_id not in HOST_ADAPTERS:
        raise KeyError(f"Unknown adapter: {adapter_id!r}. Valid: {sorted(HOST_ADAPTERS)}")
    return HOST_ADAPTERS[adapter_id]
