"""Tests for Codex/AgentSkills validation and transactional installer (install/status/rollback/uninstall)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
INSTALLER = REPO_ROOT / "install" / "install.py"


def _run_installer(args: list[str], home: Path) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["HOME"] = str(home)
    env["CJIT_HOME"] = str(home / ".cjit")
    return subprocess.run(
        [sys.executable, str(INSTALLER)] + args,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )


def test_skill_passes_strict_validation():
    proc = subprocess.run(
        [sys.executable, str(INSTALLER), "--validate-skill"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    data = json.loads(proc.stdout)
    assert data["valid"] is True and data["errors"] == []


def test_installer_user_and_project_lifecycle_preserves_unrelated(tmp_path: Path):
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    # Pre-existing unrelated skill must stay untouched
    unrelated = fake_home / ".claude" / "skills" / "my-other-skill"
    unrelated.mkdir(parents=True)
    (unrelated / "SKILL.md").write_text("unrelated", encoding="utf-8")

    # 1. Install Claude only
    r1 = _run_installer(["--target", "claude", "--scope", "user"], fake_home)
    assert r1.returncode == 0, r1.stderr
    assert (fake_home / ".claude" / "skills" / "caveman-jit" / "SKILL.md").exists()
    assert not (fake_home / ".agents" / "skills" / "caveman-jit").exists()

    # 2. Rollback removes only caveman-jit, leaves unrelated
    rb = _run_installer(["--scope", "user", "--rollback"], fake_home)
    assert rb.returncode == 0, rb.stderr
    assert not (fake_home / ".claude" / "skills" / "caveman-jit").exists()
    assert (unrelated / "SKILL.md").exists()

    # 3. Install all (Claude + Codex + Gemini) user-global + fast direct-Python CLI shim
    r2 = _run_installer(["--target", "all", "--scope", "user"], fake_home)
    assert r2.returncode == 0, r2.stderr
    assert (fake_home / ".claude" / "skills" / "caveman-jit" / "SKILL.md").exists()
    assert (fake_home / ".agents" / "skills" / "caveman-jit" / "SKILL.md").exists()
    assert (fake_home / ".gemini" / "skills" / "caveman-jit" / "SKILL.md").exists()
    shim = fake_home / ".local" / "bin" / "cjit"
    assert shim.exists()
    assert " -S " in shim.read_text(encoding="utf-8")

    # 4. Uninstall cleanly
    u = _run_installer(["--scope", "user", "--uninstall"], fake_home)
    assert u.returncode == 0, u.stderr
    assert not (fake_home / ".claude" / "skills" / "caveman-jit").exists()
    assert not (fake_home / ".agents" / "skills" / "caveman-jit").exists()
    assert not (fake_home / ".gemini" / "skills" / "caveman-jit").exists()
    assert not (fake_home / ".local" / "bin" / "cjit").exists()
    assert (unrelated / "SKILL.md").exists()

    # 4b. Gemini standalone user install & rollback
    rg = _run_installer(["--target", "gemini", "--scope", "user"], fake_home)
    assert rg.returncode == 0, rg.stderr
    assert (fake_home / ".gemini" / "skills" / "caveman-jit" / "SKILL.md").exists()
    rbg = _run_installer(["--scope", "user", "--rollback"], fake_home)
    assert rbg.returncode == 0, rbg.stderr
    assert not (fake_home / ".gemini" / "skills" / "caveman-jit").exists()

    # 5. Project-local install + uninstall
    proj = tmp_path / "proj"
    proj.mkdir()
    rp = _run_installer(["--target", "all", "--scope", "project", "--project", str(proj)], fake_home)
    assert rp.returncode == 0, rp.stderr
    assert (proj / ".claude" / "skills" / "caveman-jit" / "SKILL.md").exists()
    assert (proj / ".agents" / "skills" / "caveman-jit" / "SKILL.md").exists()
    up = _run_installer(["--scope", "project", "--project", str(proj), "--uninstall"], fake_home)
    assert up.returncode == 0, up.stderr
    assert not (proj / ".claude" / "skills" / "caveman-jit").exists()
    assert not (proj / ".agents" / "skills" / "caveman-jit").exists()
