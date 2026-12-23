"""`release.sh` names, pushes and reports one commit's backend images."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess
from typing import Any

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]
RELEASE_SH = REPO_ROOT / "scripts" / "ci" / "release.sh"
BUILD_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "build.yml"
SHA = "0123456789abcdef0123456789abcdef01234567"
# Records each nx call with what the build reads from the environment; the first
# $REFUSED fail the way GHCR refuses a push.
PNPM_STUB = """#!/usr/bin/env bash
echo "$* | $IMAGE_TAG $GIT_COMMIT_SHA $IMAGE_OUTPUT" >> "$CALLS"
if [ "$(wc -l < "$CALLS")" -le "$REFUSED" ]; then
  echo "unknown blob" >&2
  exit 1
fi
"""


def _release(
    tmp_path: Path, *args: str, **env: str
) -> tuple[subprocess.CompletedProcess[str], dict[str, str]]:
    output = tmp_path / "output"
    output.touch()
    run = subprocess.run(
        ["bash", str(RELEASE_SH), *args],
        env={**os.environ, "GITHUB_OUTPUT": str(output), **env},
        capture_output=True,
        text=True,
        check=False,
    )
    return run, dict(line.split("=", 1) for line in output.read_text().splitlines())


def _image(tmp_path: Path, *, refused: int) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    pnpm = bin_dir / "pnpm"
    pnpm.write_text(PNPM_STUB)
    pnpm.chmod(0o755)
    calls = tmp_path / "calls"
    run, _ = _release(
        tmp_path,
        "image",
        "api",
        PATH=f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        CALLS=str(calls),
        REFUSED=str(refused),
        IMAGE_TAG="2612.23.0123456",
        GIT_COMMIT_SHA=SHA,
        IMAGE_PUSH_RETRY_SECONDS="0",
    )
    return run, calls.read_text().splitlines()


def test_a_refused_push_is_tried_again(tmp_path: Path) -> None:
    run, calls = _image(tmp_path, refused=2)

    assert run.returncode == 0, run.stdout + run.stderr
    assert (
        calls
        == [f"exec nx run api:docker:build --skip-nx-cache | 2612.23.0123456 {SHA} --push"] * 3
    )


def test_a_push_refused_every_time_fails_the_release(tmp_path: Path) -> None:
    run, calls = _image(tmp_path, refused=99)

    assert run.returncode != 0
    assert len(calls) == 5


@pytest.mark.parametrize(
    ("ref", "shape"),
    [("refs/heads/master", r"\d{4}\.\d{2}\.0123456"), ("refs/heads/x", "develop-0123456")],
)
def test_the_tag_names_the_commit(tmp_path: Path, ref: str, shape: str) -> None:
    run, output = _release(tmp_path, "image-tag", GITHUB_SHA=SHA, GITHUB_REF=ref)

    assert run.returncode == 0, run.stderr
    assert re.fullmatch(shape, output["tag"])


@pytest.mark.parametrize(
    ("apps", "bots", "passes", "tags", "published"),
    [
        ("success", "success", True, ("t", "t"), "true"),
        ("success", "skipped", True, ("t", ""), "true"),
        ("skipped", "skipped", True, ("", ""), "false"),
        # What did land still says so, so the orphan alert names it.
        ("success", "failure", False, ("t", ""), "true"),
        ("failure", "skipped", False, ("", ""), "false"),
        ("cancelled", "skipped", False, ("", ""), "false"),
    ],
)
def test_a_group_has_a_tag_only_when_all_its_images_were_pushed(
    tmp_path: Path, apps: str, bots: str, passes: bool, tags: tuple[str, str], published: str
) -> None:
    run, output = _release(
        tmp_path,
        "published",
        IMAGE_TAG="t",
        APPS_RESULT=apps,
        BOTS_RESULT=bots,
        API_AFFECTED="true",
        BOTS_AFFECTED="true",
    )

    assert (run.returncode == 0) is passes
    assert (output["apps_tag"], output["bots_tag"]) == tags
    assert output["published"] == published


def test_images_a_cli_release_alone_built_are_not_an_undeployed_backend(tmp_path: Path) -> None:
    _, output = _release(
        tmp_path,
        "published",
        IMAGE_TAG="t",
        APPS_RESULT="success",
        BOTS_RESULT="success",
        API_AFFECTED="false",
        BOTS_AFFECTED="false",
    )

    assert output["published"] == "false"


@pytest.mark.parametrize(
    ("job", "tag"), [("docker-apps", "release:apps"), ("docker-bots", "release:bots")]
)
def test_the_workflow_builds_every_image_of_a_release_group(job: str, tag: str) -> None:
    """A project tagged for release but missing from the matrix would deploy a tag that does not exist."""
    projects: list[dict[str, Any]] = [
        json.loads(path.read_text())
        for path in REPO_ROOT.glob("apps/**/project.json")
        if "node_modules" not in path.parts
    ]
    matrix = yaml.safe_load(BUILD_WORKFLOW.read_text())["jobs"][job]["strategy"]["matrix"]

    assert sorted(matrix["project"]) == sorted(
        project["name"] for project in projects if tag in project.get("tags", [])
    )
