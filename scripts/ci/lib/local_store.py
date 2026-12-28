"""Where this machine remembers what already passed: one directory per kind, shared by every worktree."""

from __future__ import annotations

from pathlib import Path
import subprocess
import time

KEPT_SECONDS = 14 * 24 * 3600


def shared_store(root: Path, name: str) -> Path:
    """Return a directory in the repository's shared git directory; a writer creates it."""
    common = subprocess.run(
        ["git", "rev-parse", "--git-common-dir"],
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    return (root / common).resolve() / name


def forget_old(store: Path) -> None:
    """Drop the records no run has written for KEPT_SECONDS."""
    for old in store.iterdir():
        if time.time() - old.stat().st_mtime > KEPT_SECONDS:
            old.unlink(missing_ok=True)
