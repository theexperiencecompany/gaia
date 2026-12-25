"""The push hook runs the checks without leaking the pushing repository into them."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess

SCRIPT = Path(__file__).resolve().parents[1] / "pre-push.sh"
CLEAN_ENV = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}


def git(cwd: Path, *args: str, **env: str) -> str:
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
    return subprocess.run(
        ["git", *identity, *args],
        cwd=cwd,
        env=CLEAN_ENV | env,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def test_a_git_init_inside_the_checks_leaves_the_pushing_repository_alone(tmp_path: Path) -> None:
    """Regression: core.bare turned true on 2026-12-25 and broke git in every worktree."""
    main, tree = tmp_path / "main", tmp_path / "tree"
    git(tmp_path, "init", "-q", "-b", "master", str(main))
    (main / "scripts/dev").mkdir(parents=True)
    shutil.copy(SCRIPT, main / "scripts/dev/pre-push.sh")
    git(main, "add", ".")
    git(main, "commit", "-qm", "first")
    git(main, "worktree", "add", "-q", str(tree))
    git(tmp_path, "init", "-q", "--bare", str(tmp_path / "remote.git"))
    subprocess.run(["bash", str(SCRIPT), "install"], cwd=main, env=CLEAN_ENV, check=True)
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    (tmp_path / "elsewhere").mkdir()
    checks = fake_bin / "mise"
    checks.write_text(
        f"#!/bin/sh\ncd {tmp_path}/elsewhere && git init -q && touch {tmp_path}/ran\n"
    )
    checks.chmod(0o755)

    git(
        tree,
        "push",
        "-q",
        str(tmp_path / "remote.git"),
        "HEAD",
        PATH=f"{fake_bin}:{os.environ['PATH']}",
    )

    assert (tmp_path / "ran").exists()
    assert git(main, "config", "core.bare") == "false"
