"""Expo's build servers receive every file the phone app loads from elsewhere in the repo.

eas-cli copies the repo folder by folder and asks .easignore about each folder with no trailing
slash, so "!/images/" never lets a folder through and nothing under it is sent.
"""

from __future__ import annotations

import os
from pathlib import Path, PurePosixPath
import re
import subprocess

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
APP = "apps/mobile/"
SENT_WHOLE = (APP, "libs/shared/")
RELATIVE_LOAD = re.compile(r"""(?:from|import|require\()\s*["'](\.\.?/[^"']+)["']""")


def _loaded_from_elsewhere() -> list[str]:
    """Return each repo path the app's code loads that is outside the app and the shared library."""
    sources = subprocess.run(
        ["git", "ls-files", f"{APP}*.ts", f"{APP}*.tsx", f"{APP}*.js"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.splitlines()
    loaded = {
        os.path.normpath(PurePosixPath(source).parent / target)
        for source in sources
        for target in RELATIVE_LOAD.findall((REPO_ROOT / source).read_text())
    }
    return sorted(path for path in loaded if not path.startswith(SENT_WHOLE))


def _skipped(rules: str, paths: list[str], empty_repo: Path) -> list[str]:
    """Return which of some paths and their parent folders the rules skip, asked as eas-cli asks."""
    subprocess.run(["git", "init", "-q", empty_repo], check=True)
    (empty_repo / ".gitignore").write_text(rules)
    asked = {
        str(part)
        for path in paths
        for part in (PurePosixPath(path), *PurePosixPath(path).parents)
        if part.name
    }
    # None of them exists here, so git sees no folder: the same as a name with no slash.
    answer = subprocess.run(
        ["git", "check-ignore", "--no-index", "--stdin"],
        cwd=empty_repo,
        input="\n".join(sorted(asked)),
        capture_output=True,
        text=True,
        check=False,
    )
    assert answer.returncode in (0, 1), answer.stderr
    return answer.stdout.splitlines()


def test_the_app_loads_files_from_elsewhere() -> None:
    assert "apps/web/public/images/icons/macos/telegram.webp" in _loaded_from_elsewhere()


@pytest.mark.parametrize("path", _loaded_from_elsewhere())
def test_a_file_the_app_loads_is_sent_with_every_folder_above_it(path: str, tmp_path: Path) -> None:
    assert (REPO_ROOT / path).exists()
    assert _skipped((REPO_ROOT / ".easignore").read_text(), [path], tmp_path) == []


def test_every_mascot_picture_is_sent(tmp_path: Path) -> None:
    """The Chrome skin lives in a folder named like the browser profiles these rules skip."""
    art = REPO_ROOT / "libs/shared/assets/mascot"
    pictures = [str(p.relative_to(REPO_ROOT)) for p in art.rglob("*") if p.is_file()]

    assert any("/skin/chrome/" in picture for picture in pictures)
    assert _skipped((REPO_ROOT / ".easignore").read_text(), pictures, tmp_path) == []


def test_the_animation_the_build_unpacks_is_sent(tmp_path: Path) -> None:
    """metro.config.js makes the phone's animation from it, so no build works without it."""
    packed = "libs/shared/ts/src/sign-in/gaia.riv.gz"

    assert (REPO_ROOT / packed).exists()
    assert _skipped((REPO_ROOT / ".easignore").read_text(), [packed], tmp_path) == []
