"""release.sh mirror-semgrep: the GHCR copy of the semgrep engine is the image service-images.sh pins."""

from __future__ import annotations

import os
from pathlib import Path
import re
import subprocess

SCRIPTS = Path(__file__).resolve().parents[1]
RELEASE_SH = SCRIPTS / "release.sh"
SERVICE_IMAGES = SCRIPTS / "lib" / "service-images.sh"

# `imagetools create` logs its argv; `imagetools inspect` answers with $MIRROR_DIGEST.
DOCKER_STUB = """\
#!/usr/bin/env bash
case "$1 $2 $3" in
  "buildx imagetools create") echo "$*" >> "$STUB_LOG" ;;
  "buildx imagetools inspect") echo "$MIRROR_DIGEST" ;;
  *) echo "docker stub: unexpected $*" >&2; exit 1 ;;
esac
"""


def _pin(name: str) -> str:
    match = re.search(rf'^{name}="([^"]+)"$', SERVICE_IMAGES.read_text(), re.MULTILINE)
    assert match, f"{name} is not pinned in service-images.sh"
    return match.group(1)


def _mirror(tmp_path: Path, mirror_digest: str) -> tuple[subprocess.CompletedProcess[str], str]:
    stub = tmp_path / "docker"
    stub.write_text(DOCKER_STUB)
    stub.chmod(0o755)
    log = tmp_path / "docker.log"
    log.touch()
    proc = subprocess.run(
        ["bash", str(RELEASE_SH), "mirror-semgrep"],
        env={
            **os.environ,
            "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}",
            "STUB_LOG": str(log),
            "MIRROR_DIGEST": mirror_digest,
        },
        capture_output=True,
        text=True,
        check=False,
    )
    return proc, log.read_text()


def test_the_mirror_and_its_source_pin_the_same_digest() -> None:
    assert (
        _pin("SEMGREP_IMAGE").rpartition("@")[2] == _pin("SEMGREP_MIRROR_SOURCE").rpartition("@")[2]
    )


def test_mirror_copies_the_dockerhub_source_to_the_ghcr_tag(tmp_path: Path) -> None:
    digest = _pin("SEMGREP_IMAGE").rpartition("@")[2]
    proc, log = _mirror(tmp_path, digest)

    assert proc.returncode == 0, proc.stderr
    target = _pin("SEMGREP_IMAGE").rpartition("@")[0]
    assert f"-t {target} docker.io/{_pin('SEMGREP_MIRROR_SOURCE')}" in log


def test_a_copy_with_another_digest_fails_loud(tmp_path: Path) -> None:
    proc, _ = _mirror(tmp_path, "sha256:" + "0" * 64)

    assert proc.returncode != 0
    assert "the mirror is not the pinned image" in proc.stderr + proc.stdout
