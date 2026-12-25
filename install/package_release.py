#!/usr/bin/env python3
"""Build a deterministic, byte-for-byte reproducible release tarball and SHA-256 manifest."""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def build_reproducible_archive(
    version: str = "0.4.0-rc",
    out_dir: Path | None = None,
    mtime: str = "2026-12-24T15:00:00Z",
) -> tuple[Path, Path, str]:
    dist = (out_dir or (REPO_ROOT / "dist")).resolve()
    dist.mkdir(parents=True, exist_ok=True)
    archive = dist / f"caveman-jit-{version}.tar.gz"
    sha_file = dist / f"caveman-jit-{version}.tar.gz.sha256"

    excludes = [
        "--exclude=.git",
        "--exclude=.cjit",
        "--exclude=.pytest_cache",
        "--exclude=.hypothesis",
        "--exclude=__pycache__",
        "--exclude=*.pyc",
        "--exclude=*.pyo",
        "--exclude=dist",
    ]

    # Collect deterministic sorted member paths (including evaluation/baseline_*!)
    tar_path = dist / f".tmp_caveman-jit-{version}.tar"
    tar_cmd = [
        "tar",
        "--sort=name",
        f"--mtime={mtime}",
        "--owner=0",
        "--group=0",
        "--numeric-owner",
        "-cf",
        str(tar_path),
        "--transform",
        f"s,^\\.,caveman-jit-{version},",
        *excludes,
        ".",
    ]
    subprocess.run(tar_cmd, cwd=str(REPO_ROOT), check=True)

    # Deterministic gzip -n (omits filename & mtime in gzip header!)
    with tar_path.open("rb") as tf:
        raw_tar = tf.read()
    tar_path.unlink(missing_ok=True)

    import gzip

    with gzip.GzipFile(filename="", mode="wb", compresslevel=9, mtime=0, fileobj=archive.open("wb")) as gz:
        gz.write(raw_tar)

    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    sha_file.write_text(f"{digest}  {archive.name}\n", encoding="utf-8")
    return archive, sha_file, digest


if __name__ == "__main__":
    ver = sys.argv[1] if len(sys.argv) > 1 else "0.4.0-rc"
    arc, sf, dig = build_reproducible_archive(ver)
    print(f"BUILT {arc.name} sha256={dig} manifest={sf.name}")
