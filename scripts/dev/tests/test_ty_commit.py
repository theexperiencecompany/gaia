"""scripts/dev/ty_commit.py, the commit hook: the files ty is handed for a commit."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

REPO_ROOT = Path(__file__).resolve().parents[3]
STAGED = "apps/api/app/a.py"
CALLER = "apps/api/app/b.py"
GRAPH = {STAGED: [CALLER], CALLER: ["apps/api/app/c.py"], "apps/api/app/c.py": []}


def _ty_targets(tmp_path: Path, *, deleted: str = "") -> list[str]:
    """Run the hook with stand-ins for git, ruff and ty, and return the paths ty got."""
    answers = {"git": deleted, "ruff": json.dumps(GRAPH)}
    for name, answer in answers.items():
        (tmp_path / f"{name}.out").write_text(answer)
        (tmp_path / name).write_text(f'#!/bin/sh\ncat "{tmp_path}/{name}.out"\n')
    (tmp_path / "ty").write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n')
    for name in ("git", "ruff", "ty"):
        (tmp_path / name).chmod(0o755)
    run = subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts/dev/ty_commit.py"), "app/a.py"],
        cwd=REPO_ROOT / "apps/api",
        env={**os.environ, "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}"},
        capture_output=True,
        text=True,
        check=True,
    )
    return [line for line in run.stdout.splitlines() if line.startswith("apps/api")]


def test_a_commit_checks_its_files_and_their_direct_importers(tmp_path: Path) -> None:
    assert _ty_targets(tmp_path) == [STAGED, CALLER]


def test_no_file_is_refused() -> None:
    script = str(REPO_ROOT / "scripts/dev/ty_commit.py")
    run = subprocess.run([sys.executable, script], capture_output=True, text=True, check=False)
    assert run.returncode == 1
    assert "name the staged files" in run.stderr


def test_a_deleted_file_checks_the_whole_api(tmp_path: Path) -> None:
    assert _ty_targets(tmp_path, deleted="apps/api/app/gone.py\n") == ["apps/api"]
