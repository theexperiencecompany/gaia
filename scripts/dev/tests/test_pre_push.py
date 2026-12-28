"""The push hook runs the checks without leaking the pushing repository into them."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess

import pytest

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


def _pushing_repository(tmp_path: Path) -> tuple[Path, Path]:
    """Return a checkout with the hook installed and a worktree of it to push from."""
    main, tree = tmp_path / "main", tmp_path / "tree"
    git(tmp_path, "init", "-q", "-b", "master", str(main))
    (main / "scripts/dev").mkdir(parents=True)
    shutil.copy(SCRIPT, main / "scripts/dev/pre-push.sh")
    git(main, "add", ".")
    git(main, "commit", "-qm", "first")
    git(main, "worktree", "add", "-q", str(tree))
    git(tmp_path, "init", "-q", "--bare", str(tmp_path / "remote.git"))
    subprocess.run(["bash", str(SCRIPT), "install"], cwd=main, env=CLEAN_ENV, check=True)
    return main, tree


def _push(tmp_path: Path, tree: Path, mise: str) -> subprocess.CompletedProcess[str]:
    """Push the worktree's branch with this shell script standing in for mise."""
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    checks = fake_bin / "mise"
    checks.write_text(f"#!/bin/sh\n{mise}\n")
    checks.chmod(0o755)
    return subprocess.run(
        ["git", "push", "-q", str(tmp_path / "remote.git"), "HEAD"],
        cwd=tree,
        env=CLEAN_ENV | {"PATH": f"{fake_bin}:{os.environ['PATH']}"},
        check=False,
        capture_output=True,
        text=True,
    )


def test_a_git_init_inside_the_checks_leaves_the_pushing_repository_alone(tmp_path: Path) -> None:
    """Regression: core.bare turned true on 2026-12-25 and broke git in every worktree."""
    main, tree = _pushing_repository(tmp_path)
    (tmp_path / "elsewhere").mkdir()

    pushed = _push(
        tmp_path, tree, f"cd {tmp_path}/elsewhere && git init -q && touch {tmp_path}/ran"
    )

    assert pushed.returncode == 0, pushed.stderr
    assert (tmp_path / "ran").exists()
    assert git(main, "config", "core.bare") == "false"


@pytest.mark.parametrize(
    ("failing", "ran"),
    [
        ("ci:local", ["ci:local"]),
        ("mutation:one", ["ci:local", "mutation:one"]),
    ],
)
def test_a_red_check_or_a_surviving_mutant_stops_the_push(
    tmp_path: Path, failing: str, ran: list[str]
) -> None:
    """Mutation runs last: a broken test kills every mutant, so it says nothing until the rest is green."""
    _, tree = _pushing_repository(tmp_path)

    pushed = _push(tmp_path, tree, f'echo "$1" >> {tmp_path}/ran\n[ "$1" != "{failing}" ]')

    assert pushed.returncode != 0
    assert (tmp_path / "ran").read_text().split() == ran
    assert not git(tmp_path / "remote.git", "for-each-ref")


def test_pushing_a_branch_that_is_not_checked_out_says_it_is_not_checked(tmp_path: Path) -> None:
    """The checks read the checkout, so a green run would vouch for a commit nothing read."""
    _, tree = _pushing_repository(tmp_path)
    git(tree, "branch", "other")
    git(tree, "commit", "-q", "--allow-empty", "-m", "second")
    remote = str(tmp_path / "remote.git")
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    (fake_bin / "mise").write_text("#!/bin/sh\n")
    (fake_bin / "mise").chmod(0o755)
    env = CLEAN_ENV | {"PATH": f"{fake_bin}:{os.environ['PATH']}"}

    def pushed(ref: str) -> str:
        return subprocess.run(
            ["git", "push", remote, ref],
            cwd=tree,
            env=env,
            check=True,
            capture_output=True,
            text=True,
        ).stderr

    assert "refs/heads/other is not what is checked out" in pushed("other")
    assert "is not what is checked out" not in pushed("HEAD:refs/heads/mine")
