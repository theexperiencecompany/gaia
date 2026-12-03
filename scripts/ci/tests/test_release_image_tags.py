"""`release.sh resolve-image-tags` names the image tags this run pushed, for every scheme.

A branch dispatch (develop scheme) must resolve its develop-<sha> tag too: the
multi-arch API manifest job runs only when apps_tag is non-empty, and a
self-host end-to-end run pins GAIA_VERSION to the commit it builds.
"""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import subprocess

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
RELEASE_SH = REPO_ROOT / "scripts" / "ci" / "release.sh"

# Answers `docker image ls --format '{{.Tag}}' <registry>/<repo>` from
# $LOCAL_TAGS/<repo> when the group has tags there, else $LOCAL_TAGS/default,
# and treats every pushed ref as present in GHCR.
DOCKER_STUB = """#!/usr/bin/env bash
set -euo pipefail
case "$1 $2" in
  "image ls")
    repo="${5##*/}"
    group=apps
    [[ "$repo" == gaia-bot-* ]] && group=bots
    cat "$LOCAL_TAGS/$group"
    ;;
  "manifest inspect") exit 0 ;;
  *) echo "docker stub: unexpected $*" >&2; exit 1 ;;
esac
"""

# Tags an earlier deploy left on a sticky-disk runner (the failing run 47058865973).
EARLIER_RUNS_TAGS = ["latest", "2612.02.1674234", "2612.02.d600454", "2612.02.64d53a9"]


@dataclass(frozen=True)
class Run:
    """A release job's git state: the run's commit, then the apps release's changelog commit on top."""

    workspace: Path
    run_sha: str
    apps_changelog_sha: str


def _git(workspace: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-C", str(workspace), *args],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


@pytest.fixture
def run(tmp_path: Path) -> Run:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    stub = bin_dir / "docker"
    stub.write_text(DOCKER_STUB)
    stub.chmod(0o755)
    (tmp_path / "tags").mkdir()
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "commit", "-q", "--allow-empty", "-m", "the commit this run builds")
    run_sha = _git(tmp_path, "rev-parse", "HEAD")
    _git(tmp_path, "commit", "-q", "--allow-empty", "-m", "chore(release): publish")
    return Run(tmp_path, run_sha, _git(tmp_path, "rev-parse", "HEAD"))


def _resolve(
    run: Run,
    *,
    scheme: str,
    apps_tags: list[str],
    bots_tags: list[str] | None = None,
) -> dict[str, str]:
    tags_dir = run.workspace / "tags"
    (tags_dir / "apps").write_text("\n".join(apps_tags) + "\n")
    (tags_dir / "bots").write_text("\n".join(bots_tags or []) + "\n")
    output = run.workspace / "github-output.txt"
    output.write_text("")
    env = dict(os.environ)
    env.update(
        PATH=f"{run.workspace / 'bin'}{os.pathsep}{env['PATH']}",
        LOCAL_TAGS=str(tags_dir),
        GITHUB_OUTPUT=str(output),
        GITHUB_SHA=run.run_sha,
        VERSION_SCHEME=scheme,
        APPS_RELEASE_OUTCOME="success",
        BOTS_RELEASE_OUTCOME="success" if bots_tags is not None else "skipped",
    )
    env.pop("GITHUB_STEP_SUMMARY", None)
    subprocess.run(
        ["bash", str(RELEASE_SH), "resolve-image-tags"],
        cwd=run.workspace,
        check=True,
        env=env,
        capture_output=True,
        text=True,
    )
    return dict(line.split("=", 1) for line in output.read_text().splitlines())


def test_a_master_run_resolves_its_production_tag(run: Run) -> None:
    tag = f"2612.03.{run.run_sha[:7]}"
    outputs = _resolve(run, scheme="production", apps_tags=["latest", tag])

    assert outputs["apps_tag"] == tag


def test_a_branch_run_resolves_its_develop_tag(run: Run) -> None:
    tag = f"develop-{run.run_sha[:7]}"
    outputs = _resolve(run, scheme="develop", apps_tags=["latest", tag])

    assert outputs["apps_tag"] == tag


def test_a_runner_keeping_earlier_runs_images_resolves_this_runs_tags(run: Run) -> None:
    apps_tag = f"2612.03.{run.run_sha[:7]}"
    bots_tag = f"2612.03.{run.apps_changelog_sha[:7]}"
    outputs = _resolve(
        run,
        scheme="production",
        apps_tags=[*EARLIER_RUNS_TAGS, apps_tag],
        bots_tags=[*EARLIER_RUNS_TAGS, bots_tag],
    )

    assert (outputs["apps_tag"], outputs["bots_tag"]) == (apps_tag, bots_tag)


def test_a_group_not_released_this_run_resolves_empty(run: Run) -> None:
    outputs = _resolve(run, scheme="develop", apps_tags=[f"develop-{run.run_sha[:7]}"])

    assert outputs["bots_tag"] == ""
