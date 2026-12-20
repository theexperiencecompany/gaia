"""release.sh mirror-semgrep: the GHCR copy of the semgrep engine holds the platform images service-images.sh pins."""

from __future__ import annotations

import os
from pathlib import Path
import re
import subprocess

SCRIPTS = Path(__file__).resolve().parents[1]
RELEASE_SH = SCRIPTS / "release.sh"
SERVICE_IMAGES = SCRIPTS / "lib" / "service-images.sh"

# `imagetools create` logs its argv; `inspect --raw` lists the platform manifests of the ref
# ($UPSTREAM_CHILDREN for docker.io, $MIRROR_CHILDREN otherwise); `inspect --format` answers
# with the mirror's index digest, $MIRROR_DIGEST.
DOCKER_STUB = """\
#!/usr/bin/env bash
case "$1 $2 $3" in
  "buildx imagetools create") echo "$*" >> "$STUB_LOG" ;;
  "buildx imagetools inspect")
    case "$*" in
      *--raw*docker.io*) children="$UPSTREAM_CHILDREN" ;;
      *--raw*) children="$MIRROR_CHILDREN" ;;
      *) echo "$MIRROR_DIGEST"; exit 0 ;;
    esac
    printf '{"manifests":[%s]}' "$(printf '{"digest":"%s"},' $children | sed 's/,$//')" ;;
  *) echo "docker stub: unexpected $*" >&2; exit 1 ;;
esac
"""


def _pin(name: str) -> str:
    match = re.search(rf'^{name}="([^"]+)"$', SERVICE_IMAGES.read_text(), re.MULTILINE)
    assert match, f"{name} is not pinned in service-images.sh"
    return match.group(1)


def _mirror(
    tmp_path: Path, *, mirror_digest: str | None = None, mirror_children: str = "a b"
) -> tuple[subprocess.CompletedProcess[str], str]:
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
            "MIRROR_DIGEST": mirror_digest or _pin("SEMGREP_IMAGE").rpartition("@")[2],
            "UPSTREAM_CHILDREN": "a b",
            "MIRROR_CHILDREN": mirror_children,
        },
        capture_output=True,
        text=True,
        check=False,
    )
    return proc, log.read_text()


def test_mirror_copies_the_dockerhub_source_to_the_ghcr_tag_with_the_repo_link(
    tmp_path: Path,
) -> None:
    proc, log = _mirror(tmp_path)

    assert proc.returncode == 0, proc.stderr
    target = _pin("SEMGREP_IMAGE").rpartition("@")[0]
    assert f"-t {target}" in log
    assert "index:org.opencontainers.image.source=https://github.com/" in log
    assert f"docker.io/{_pin('SEMGREP_MIRROR_SOURCE')}" in log


def test_a_mirror_with_other_platform_images_fails_loud(tmp_path: Path) -> None:
    proc, _ = _mirror(tmp_path, mirror_children="a c")

    assert proc.returncode != 0
    assert "different platform images" in proc.stderr + proc.stdout


def test_a_mirror_index_other_than_the_pinned_one_fails_loud(tmp_path: Path) -> None:
    proc, _ = _mirror(tmp_path, mirror_digest="sha256:" + "0" * 64)

    assert proc.returncode != 0
    assert "pin the new digest" in proc.stderr + proc.stdout
