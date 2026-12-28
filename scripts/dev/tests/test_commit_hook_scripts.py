"""The commit hooks' own scripts: regenerate.sh stages what it rebuilt, design-commit.sh picks the files."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess

import pytest

SCRIPTS = Path(__file__).resolve().parents[1]


def _git(repo: Path, *args: str) -> str:
    identity = ("-c", "user.email=t@t", "-c", "user.name=t")
    return subprocess.run(
        ["git", *identity, *args], cwd=repo, check=True, capture_output=True, text=True
    ).stdout


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / "out").mkdir(parents=True)
    (root / "out" / "kept.css").write_text("old\n")
    (root / "mine.txt").write_text("old\n")
    _git(root, "init", "-q")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "base")
    return root


def _regenerate(repo: Path, command: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(SCRIPTS / "regenerate.sh"), "sheets", "out", "--", "sh", "-c", command],
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
    )


def test_a_regenerated_file_joins_the_commit_and_other_edits_do_not(repo: Path) -> None:
    (repo / "mine.txt").write_text("unstaged\n")
    done = _regenerate(repo, "echo new > out/kept.css; echo new > out/added.css")
    assert done.returncode == 0, done.stderr
    assert _git(repo, "diff", "--cached", "--name-only").split() == [
        "out/added.css",
        "out/kept.css",
    ]
    assert "out/kept.css" in done.stdout


def test_a_generator_that_changes_nothing_stages_nothing(repo: Path) -> None:
    done = _regenerate(repo, "true")
    assert (done.returncode, done.stdout) == (0, "sheets: already in sync\n")
    assert _git(repo, "status", "--porcelain") == ""


def test_a_generator_that_fails_fails_the_commit_and_stages_nothing(repo: Path) -> None:
    done = _regenerate(repo, "echo half > out/kept.css; exit 3")
    assert done.returncode == 3
    assert _git(repo, "diff", "--cached", "--name-only") == ""


@pytest.mark.parametrize(
    ("staged", "expected"),
    [
        (
            ["apps/web/src/a.tsx", "apps/web/src/b.ts"],
            "oxlint apps/web/src/a.tsx apps/web/src/b.ts",
        ),
        (
            ["apps/web/src/a.tsx", "apps/web/src/app/styles/gaia.css"],
            "pnpm run --silent quality:design",
        ),
        ([".oxlintrc.json"], "pnpm run --silent quality:design"),
        (
            ["apps/web/src/a.tsx", "apps/web/src/app/styles/generated/app.css"],
            "oxlint apps/web/src/a.tsx",
        ),
        (["apps/web/src/app/styles/generated/app.css"], ""),
    ],
)
def test_the_design_hook_lints_the_staged_files_or_all_when_the_theme_changed(
    tmp_path: Path, staged: list[str], expected: str
) -> None:
    bins = tmp_path / "node_modules" / ".bin"
    bins.mkdir(parents=True)
    for name in ("oxlint", "pnpm"):
        (bins / name).write_text(f'#!/bin/sh\necho "{name} $*"\n')
        (bins / name).chmod(0o755)
    done = subprocess.run(
        ["bash", str(SCRIPTS / "design-commit.sh"), *staged],
        cwd=tmp_path,
        env={**os.environ, "PATH": f"{bins}{os.pathsep}{os.environ['PATH']}"},
        capture_output=True,
        text=True,
        check=True,
    )
    assert done.stdout.strip() == expected
