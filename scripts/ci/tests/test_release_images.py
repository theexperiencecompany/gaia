"""`release.sh images` pushes again when the registry refuses a push it has just taken."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess

RELEASE_SH = Path(__file__).resolve().parents[1] / "release.sh"
# Records each nx call; the first $REFUSED publishes fail the way GHCR refused them.
PNPM_STUB = """#!/usr/bin/env bash
echo "$*" >> "$CALLS"
[[ "$*" == *"release publish"* ]] || exit 0
if [ "$(grep -c 'release publish' "$CALLS")" -le "$REFUSED" ]; then
  echo "unknown blob" >&2
  exit 1
fi
"""


def _images(tmp_path: Path, *, refused: int) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    pnpm = bin_dir / "pnpm"
    pnpm.write_text(PNPM_STUB)
    pnpm.chmod(0o755)
    calls = tmp_path / "calls"
    run = subprocess.run(
        ["bash", str(RELEASE_SH), "images", "apps", "production"],
        env={
            **os.environ,
            "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
            "CALLS": str(calls),
            "REFUSED": str(refused),
            "IMAGE_PUSH_RETRY_SECONDS": "0",
        },
        capture_output=True,
        text=True,
        check=False,
    )
    return run, calls.read_text().splitlines()


def test_a_refused_push_is_tried_again_without_building_again(tmp_path: Path) -> None:
    run, calls = _images(tmp_path, refused=2)

    assert run.returncode == 0, run.stdout + run.stderr
    build, *pushes = calls
    # nx refuses --yes beside --skip-publish, so the exact command matters.
    assert build == (
        "exec nx release --group=apps --dockerVersionScheme=production --skip-publish --verbose"
    )
    assert pushes == ["exec nx release publish --group=apps --verbose"] * 3


def test_a_push_refused_every_time_fails_the_release(tmp_path: Path) -> None:
    run, calls = _images(tmp_path, refused=99)

    assert run.returncode != 0
    assert len([call for call in calls if "release publish" in call]) == 5
