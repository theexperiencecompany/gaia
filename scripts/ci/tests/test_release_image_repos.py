"""lib/image-repos.sh names exactly the repos the image jobs push to, and the bots the CLI self-hosts.

The release and deploy scripts are bash in jobs with no node, so they read
these arrays rather than nx. A bot given a release:bots tag but not named here
was never pinned or re-pointed at deploy; one added to the CLI's SELFHOST_BOTS
but not here was never tagged for `gaia bots add` to pull.
"""

from __future__ import annotations

import json
from pathlib import Path
import re
import subprocess

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
IMAGE_REPOS = REPO_ROOT / "scripts" / "ci" / "lib" / "image-repos.sh"


def _array(name: str) -> list[str]:
    out = subprocess.run(
        ["bash", "-c", f'source "$0"; printf "%s\\n" "${{{name}[@]}}"', str(IMAGE_REPOS)],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return out.split()


def _released_repos(tag: str) -> list[str]:
    """Return the GHCR repo each project with the release group's tag pushes its image to."""
    repos = []
    for path in REPO_ROOT.glob("apps/**/project.json"):
        if "node_modules" in path.parts:
            continue
        project = json.loads(path.read_text())
        if tag in project.get("tags", []):
            command = project["targets"]["docker:build"]["options"]["command"]
            repos += re.findall(r"-t ghcr\.io/theexperiencecompany/([\w-]+):", command)
    return sorted(repos)


@pytest.mark.parametrize(
    ("array", "tag"), [("APPS_IMAGE_REPOS", "release:apps"), ("BOTS_IMAGE_REPOS", "release:bots")]
)
def test_an_image_group_is_the_release_group(array: str, tag: str) -> None:
    assert sorted(_array(array)) == _released_repos(tag)


def test_the_self_host_bots_are_the_clis() -> None:
    source = (REPO_ROOT / "packages" / "cli" / "src" / "lib" / "bots.ts").read_text()
    match = re.search(r"SELFHOST_BOTS = \[([^\]]*)\]", source)
    assert match, "SELFHOST_BOTS not found in packages/cli/src/lib/bots.ts"
    cli = sorted(f"gaia-bot-{b}" for b in re.findall(r'"([a-z]+)"', match.group(1)))
    assert sorted(_array("SELFHOST_BOT_IMAGE_REPOS")) == cli
