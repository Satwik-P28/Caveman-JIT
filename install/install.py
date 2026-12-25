#!/usr/bin/env python3
"""Transactional zero-friction installer and validator for Caveman JIT Agent Skill."""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import stat
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
SKILL_NAME = "caveman-jit"
ALLOWED_FRONTMATTER_KEYS = {"name", "description", "license", "allowed-tools", "metadata"}


def _parse_frontmatter(text: str) -> tuple[dict[str, Any] | None, str]:
    if not text.startswith("---"):
        return None, "missing_yaml_frontmatter"
    m = re.match(r"^---\n(.*?)\n---", text, re.DOTALL)
    if not m:
        return None, "unclosed_yaml_frontmatter"
    fm_text = m.group(1)
    try:
        import yaml  # type: ignore

        data = yaml.safe_load(fm_text)
        if not isinstance(data, dict):
            return None, "frontmatter_not_dict"
        return data, "ok"
    except ImportError:
        data: dict[str, Any] = {}
        cur_nested: str | None = None
        for line in fm_text.splitlines():
            if not line.strip() or line.strip().startswith("#"):
                continue
            if line.startswith("  ") and cur_nested:
                k, _, v = line.strip().partition(":")
                data[cur_nested][k.strip()] = v.strip().strip('"').strip("'")
            else:
                k, _, v = line.partition(":")
                k = k.strip()
                v = v.strip()
                if not v:
                    data[k] = {}
                    cur_nested = k
                else:
                    data[k] = v.strip('"').strip("'")
                    cur_nested = None
        return data, "ok"


def validate_skill(skill_dir: Path = REPO_ROOT) -> tuple[bool, list[str]]:
    """Validate SKILL.md against BOTH agentskills.io AND OpenAI Codex quick_validate.py rules."""
    errors: list[str] = []
    skill_md = skill_dir / "SKILL.md"
    if not skill_md.exists():
        return False, ["SKILL.md not found"]
    text = skill_md.read_text(encoding="utf-8")
    lines = text.splitlines()
    if len(lines) > 250:
        errors.append(f"SKILL.md too long: {len(lines)} lines (limit 250 for progressive disclosure)")
    fm, status = _parse_frontmatter(text)
    if fm is None:
        return False, [f"Invalid frontmatter: {status}"]
    unexpected = set(fm.keys()) - ALLOWED_FRONTMATTER_KEYS
    if unexpected:
        errors.append(
            f"Unexpected frontmatter keys (rejected by Codex quick_validate.py): {sorted(unexpected)}"
        )
    name = fm.get("name", "")
    if not isinstance(name, str) or not name:
        errors.append("Missing or non-string 'name'")
    elif (
        len(name) > 64
        or not re.match(r"^[a-z0-9-]+$", name)
        or name.startswith("-")
        or name.endswith("-")
        or "--" in name
    ):
        errors.append(f"Invalid skill name {name!r}")
    elif skill_dir.name == SKILL_NAME and name != skill_dir.name:
        errors.append(f"Skill name {name!r} does not match directory {skill_dir.name!r}")
    meta = fm.get("metadata")
    if meta is not None:
        if not isinstance(meta, dict):
            errors.append("metadata must be a dict")
        else:
            for mk, mv in meta.items():
                if not isinstance(mk, str) or not isinstance(mv, str):
                    errors.append(f"metadata[{mk!r}] must map string -> string")
    desc = fm.get("description", "")
    if not isinstance(desc, str) or not desc.strip():
        errors.append("Missing or empty 'description'")
    else:
        if len(desc) > 1024:
            errors.append(f"description exceeds 1024 chars ({len(desc)})")
        if "<" in desc or ">" in desc:
            errors.append("description cannot contain angle brackets (< or >)")
    for rel in re.findall(r"\((references/[^)]+)\)", text):
        if "/" in rel[len("references/") :]:
            errors.append(f"Reference link deeper than one level: {rel}")
        ref_path = (skill_dir / rel).resolve()
        if not ref_path.is_relative_to(skill_dir.resolve()):
            errors.append(f"Reference link escapes skill directory: {rel}")
        elif not ref_path.exists():
            errors.append(f"Missing referenced file: {rel}")
    if not (skill_dir / "scripts" / "cjit").exists():
        errors.append("Missing scripts/cjit launcher")
    return len(errors) == 0, errors


def _manifest_path(scope: str, project_root: Path | None) -> Path:
    if scope == "project" and project_root is not None:
        return project_root / ".cjit" / "install_manifest.json"
    return Path(os.environ.get("CJIT_HOME", Path.home() / ".cjit")) / "install_manifest.json"


def _load_manifest(path: Path) -> dict[str, Any]:
    if path.is_symlink():
        raise PermissionError(f"Refusing to read symlinked manifest {path}")
    if not path.exists():
        return {"installs": []}
    return json.loads(path.read_text(encoding="utf-8"))


def _save_manifest_atomic(path: Path, data: dict[str, Any]) -> None:
    if path.is_symlink():
        raise PermissionError(f"Refusing to overwrite symlinked manifest {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".cjit_manifest_", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(data, indent=2, sort_keys=True))
        os.replace(tmp_name, path)
    except Exception:
        Path(tmp_name).unlink(missing_ok=True)
        raise


def _target_paths(target: str, scope: str, project_root: Path | None) -> list[tuple[str, Path]]:
    home = Path.home()
    targets = ["claude", "codex", "gemini"] if target == "all" else [target]
    out: list[tuple[str, Path]] = []
    seen: set[Path] = set()
    for t in targets:
        if scope == "project":
            assert project_root is not None
            if t == "claude":
                p = project_root / ".claude" / "skills" / SKILL_NAME
            elif t in {"codex", "gemini", "antigravity"}:
                p = project_root / ".agents" / "skills" / SKILL_NAME
            else:
                raise ValueError(f"Unknown target: {t}")
        else:
            if t == "claude":
                p = home / ".claude" / "skills" / SKILL_NAME
            elif t == "codex":
                p = home / ".agents" / "skills" / SKILL_NAME
            elif t == "gemini":
                p = home / ".gemini" / "skills" / SKILL_NAME
            elif t == "antigravity":
                p = home / ".gemini" / "config" / "skills" / SKILL_NAME
            else:
                raise ValueError(f"Unknown target: {t}")
        if p not in seen:
            seen.add(p)
            out.append((t, p))
    return out


def _allowed_uninstall_paths(scope: str, project_root: Path | None) -> set[Path]:
    home = Path.home().resolve()
    allowed: set[Path] = set()
    if scope == "project" and project_root is not None:
        pr = project_root.resolve()
        allowed.add(pr / ".claude" / "skills" / SKILL_NAME)
        allowed.add(pr / ".agents" / "skills" / SKILL_NAME)
    else:
        allowed.add(home / ".claude" / "skills" / SKILL_NAME)
        allowed.add(home / ".agents" / "skills" / SKILL_NAME)
        allowed.add(home / ".gemini" / "skills" / SKILL_NAME)
        allowed.add(home / ".gemini" / "config" / "skills" / SKILL_NAME)
        allowed.add(home / ".local" / "bin" / "cjit")
    return allowed


def _install_skill_link(dest: Path, *, mode: str = "symlink", force: bool = False, dry_run: bool = False) -> str:
    try:
        st = os.lstat(dest)
        exists = True
    except FileNotFoundError:
        st = None
        exists = False
    if exists and st is not None:
        is_sym = stat.S_ISLNK(st.st_mode)
        if not force:
            if is_sym and dest.resolve() == REPO_ROOT.resolve():
                return "already_installed"
            raise FileExistsError(f"Refusing to overwrite existing path {dest} without --force")
        if not dry_run:
            if is_sym or stat.S_ISREG(st.st_mode):
                dest.unlink()
            elif stat.S_ISDIR(st.st_mode):
                shutil.rmtree(dest)
            else:
                raise PermissionError(f"Refusing to remove non-regular destination {dest}")
    if dry_run:
        return f"would_{mode}:{dest}"
    dest.parent.mkdir(parents=True, exist_ok=True)
    if mode == "symlink":
        os.symlink(str(REPO_ROOT), str(dest))
    else:
        shutil.copytree(
            REPO_ROOT,
            dest,
            ignore=shutil.ignore_patterns(".git", ".cjit", "__pycache__", "*.pyc", ".pytest_cache", ".hypothesis"),
        )
    return mode


def _resolve_fast_python() -> str:
    """Resolve real Python interpreter avoiding slow pyenv shims when /usr/bin/python3 exists."""
    candidate = Path("/usr/bin/python3")
    if candidate.exists() and os.access(candidate, os.X_OK):
        return str(candidate.resolve())
    return str(Path(sys.executable).resolve())


def _install_cli_shim(bin_dir: Path, *, dry_run: bool = False, force: bool = False) -> tuple[Path, str]:
    shim = bin_dir / "cjit"
    script_target = REPO_ROOT / "scripts" / "cjit"
    py_bin = shlex.quote(_resolve_fast_python())
    quoted = shlex.quote(str(script_target))
    content = f'#!/usr/bin/env bash\nexec {py_bin} -S {quoted} "$@"\n'
    if shim.exists() or shim.is_symlink():
        if (
            not force
            and not shim.is_symlink()
            and shim.is_file()
            and shim.read_text(encoding="utf-8", errors="ignore") == content
        ):
            return shim, "already_installed"
        if not force:
            raise FileExistsError(f"Refusing to overwrite existing CLI {shim} without --force")
        if not dry_run:
            # Always unlink first so we never follow a symlink and overwrite its target!
            shim.unlink()
    if dry_run:
        return shim, f"would_write:{shim}"
    bin_dir.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(shim), os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o755)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(content)
    return shim, "shim_written"


def cmd_install(args: argparse.Namespace) -> int:
    ok, errs = validate_skill(REPO_ROOT)
    if not ok:
        print(json.dumps({"status": "validation_failed", "errors": errs}, indent=2))
        return 1
    proj_root = Path(args.project).resolve() if args.scope == "project" else None
    if args.scope == "project" and proj_root is None:
        print("Error: --project required when --scope=project", file=sys.stderr)
        return 1
    if args.scope == "project":
        assert proj_root is not None
        proj_root.mkdir(parents=True, exist_ok=True)

    mpath = _manifest_path(args.scope, proj_root)
    manifest = _load_manifest(mpath)
    created: list[dict[str, str]] = []
    dests = _target_paths(args.target, args.scope, proj_root)
    try:
        for tname, dest in dests:
            act = _install_skill_link(dest, mode=args.mode, force=args.force, dry_run=args.dry_run)
            created.append({"kind": "skill", "target": tname, "path": str(dest), "action": act})
        if args.scope == "user" and not args.no_shim:
            shim_path, shim_act = _install_cli_shim(Path.home() / ".local" / "bin", dry_run=args.dry_run, force=args.force)
            created.append({"kind": "cli_shim", "target": "user", "path": str(shim_path), "action": shim_act})
    except Exception as exc:
        if not args.dry_run:
            for item in reversed(created):
                if item["action"] in {"symlink", "copy", "shim_written"}:
                    p = Path(item["path"])
                    if p.is_symlink() or p.is_file():
                        p.unlink(missing_ok=True)
                    elif p.exists():
                        shutil.rmtree(p, ignore_errors=True)
        print(json.dumps({"status": "error", "error": str(exc)}, indent=2), file=sys.stderr)
        return 1

    if not args.dry_run:
        if args.scope == "project" and proj_root is not None:
            (proj_root / ".cjit").mkdir(parents=True, exist_ok=True)
        manifest["installs"].append({
            "ts": time.time(),
            "target": args.target,
            "scope": args.scope,
            "entries": created,
        })
        _save_manifest_atomic(mpath, manifest)

    print(json.dumps({"status": "ok", "dry_run": args.dry_run, "scope": args.scope, "target": args.target, "entries": created}, indent=2))
    return 0


def cmd_uninstall(args: argparse.Namespace, last_only: bool = False) -> int:
    proj_root = Path(args.project).resolve() if args.scope == "project" else None
    mpath = _manifest_path(args.scope, proj_root)
    manifest = _load_manifest(mpath)
    records = manifest.get("installs", [])
    if not records:
        print(json.dumps({"status": "ok", "removed": [], "note": "nothing_in_manifest"}))
        return 0
    allowed = _allowed_uninstall_paths(args.scope, proj_root)
    to_remove = [records.pop()] if last_only else list(reversed(records))
    if not last_only:
        manifest["installs"] = []
    removed: list[str] = []
    for rec in to_remove:
        for entry in reversed(rec.get("entries", [])):
            if entry.get("action") == "already_installed":
                continue
            p = Path(entry["path"])
            # Validate parent resolved + exact filename matches allowlist (do not follow final symlink!)
            norm_p = p.parent.resolve(strict=False) / p.name
            if norm_p not in allowed:
                raise PermissionError(
                    f"Refusing to delete path {p!s} from manifest: outside allowed install destinations"
                )
            if args.dry_run:
                removed.append(f"would_remove:{p}")
                continue
            if p.is_symlink() or p.is_file():
                p.unlink(missing_ok=True)
                removed.append(str(p))
            elif p.exists():
                shutil.rmtree(p)
                removed.append(str(p))
    if not args.dry_run:
        _save_manifest_atomic(mpath, manifest)
    print(json.dumps({"status": "ok", "dry_run": args.dry_run, "removed": removed}, indent=2))
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    proj_root = Path(args.project).resolve() if args.project else Path.cwd()
    home = Path.home()
    paths = {
        "claude_user": home / ".claude" / "skills" / SKILL_NAME,
        "codex_user": home / ".agents" / "skills" / SKILL_NAME,
        "gemini_user": home / ".gemini" / "skills" / SKILL_NAME,
        "antigravity_user": home / ".gemini" / "config" / "skills" / SKILL_NAME,
        "cli_shim": home / ".local" / "bin" / "cjit",
        "claude_project": proj_root / ".claude" / "skills" / SKILL_NAME,
        "codex_project": proj_root / ".agents" / "skills" / SKILL_NAME,
    }
    status = {k: (p.exists() or p.is_symlink()) for k, p in paths.items()}
    print(json.dumps({"status": "ok", "installed": status, "paths": {k: str(v) for k, v in paths.items()}}, indent=2))
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Caveman JIT Agent Skill installer and validator")
    p.add_argument("--validate-skill", action="store_true", help="Validate SKILL.md against Agent Skills + Codex rules")
    p.add_argument("--target", choices=["claude", "codex", "gemini", "antigravity", "all"], default="all")
    p.add_argument("--scope", choices=["project", "user"], default="user")
    p.add_argument("--project", default=None, help="Project root for --scope=project")
    p.add_argument("--mode", choices=["symlink", "copy"], default="symlink")
    p.add_argument("--no-shim", action="store_true")
    p.add_argument("--force", action="store_true")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--status", action="store_true")
    p.add_argument("--uninstall", action="store_true")
    p.add_argument("--rollback", action="store_true")
    args = p.parse_args(argv)

    if args.validate_skill:
        ok, errs = validate_skill(REPO_ROOT)
        print(json.dumps({"valid": ok, "errors": errs}, indent=2))
        return 0 if ok else 1
    if args.status:
        return cmd_status(args)
    if args.rollback:
        return cmd_uninstall(args, last_only=True)
    if args.uninstall:
        return cmd_uninstall(args, last_only=False)
    return cmd_install(args)


if __name__ == "__main__":
    raise SystemExit(main())
