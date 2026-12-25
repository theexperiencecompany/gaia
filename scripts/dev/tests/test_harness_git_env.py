"""The harness tests' own git calls, when a git hook started them."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys

CONFTEST = Path(__file__).resolve().parents[2] / "conftest.py"

_A_TESTS_GIT = """
import runpy, subprocess, sys
runpy.run_path(sys.argv[1])
subprocess.run(["git", "init", "-q", "--bare", sys.argv[2]], check=True)
subprocess.run(["git", "config", "user.name", "t"], cwd=sys.argv[2], check=True)
"""


def test_a_tests_git_never_writes_to_the_repository_whose_hook_started_it(tmp_path: Path) -> None:
    """Every worktree's git stopped working, and its commits would have been by "t"."""
    started_from, its_own = tmp_path / "started-from", tmp_path / "its-own.git"
    subprocess.run(["git", "init", "-q", str(started_from)], check=True)
    config = started_from / ".git" / "config"
    before = config.read_text()

    subprocess.run(
        [sys.executable, "-c", _A_TESTS_GIT, str(CONFTEST), str(its_own)],
        env={**os.environ, "GIT_DIR": str(started_from / ".git")},
        cwd=tmp_path,
        check=True,
    )

    assert config.read_text() == before
    assert "name = t" in (its_own / "config").read_text()
