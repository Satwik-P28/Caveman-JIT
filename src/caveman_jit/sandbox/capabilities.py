"""Capability model and workspace-confined path resolution."""

from __future__ import annotations

from enum import Enum
from pathlib import Path


class Capability(str, Enum):
    PURE = "PURE"
    FS_READ_WORKSPACE = "FS_READ_WORKSPACE"
    FS_WRITE_SCRATCH = "FS_WRITE_SCRATCH"
    FS_WRITE_WORKSPACE = "FS_WRITE_WORKSPACE"
    SUBPROCESS_BOUNDED = "SUBPROCESS_BOUNDED"
    MODEL_HOST_ESCALATION = "MODEL_HOST_ESCALATION"
    NET_NONE = "NET_NONE"


class PathSecurityError(PermissionError):
    """Raised when a path escapes the allowed workspace root or traverses an unsafe symlink."""


class SafePathResolver:
    """Enforces workspace confinement and rejects escaping symlinks and traversal."""

    def __init__(self, workspace_root: Path | str) -> None:
        self.root = Path(workspace_root).resolve()

    def resolve(self, raw_path: str | Path, must_exist: bool = False) -> Path:
        candidate = Path(raw_path)
        if "\x00" in str(candidate):
            raise PathSecurityError("Null byte in path rejected")
        joined = candidate if candidate.is_absolute() else (self.root / candidate)
        resolved = joined.resolve(strict=False)
        if not resolved.is_relative_to(self.root):
            raise PathSecurityError(
                f"Path {str(raw_path)!r} resolves to {resolved}, outside workspace {self.root}"
            )
        # Walk every component under root to reject outside-then-back symlink bounces
        if joined.is_relative_to(self.root):
            cur = self.root
            for part in joined.relative_to(self.root).parts:
                if part in ("", "."):
                    continue
                cur = cur / part
                if cur.is_symlink():
                    target = cur.resolve(strict=False)
                    if not target.is_relative_to(self.root):
                        raise PathSecurityError(
                            f"Symlink component {str(cur)!r} escapes workspace root {self.root}"
                        )
        elif joined.is_symlink():
            target = joined.resolve(strict=False)
            if not target.is_relative_to(self.root):
                raise PathSecurityError(
                    f"Symlink {str(raw_path)!r} escapes workspace root {self.root}"
                )
        if must_exist and not resolved.exists():
            raise FileNotFoundError(f"Workspace path does not exist: {raw_path}")
        return resolved

    def relative(self, path: Path) -> str:
        resolved = self.resolve(path)
        return str(resolved.relative_to(self.root))
