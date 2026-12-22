"""deploy.sh keep-web-static: a build's hashed files are copied before it goes live.

A tab opened before a deploy asks for chunks only the old build had. Only the
network is stubbed (curl, aws); the script and its key derivation are real.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
import subprocess

SCRIPT = Path(__file__).parent.parent / "deploy.sh"
TOKEN = "cf-token"


def _keep(tmp_path: Path, *, files: int, aws_exit: int = 0) -> subprocess.CompletedProcess[str]:
    static = tmp_path / "assets" / "_next" / "static"
    static.mkdir(parents=True)
    for index in range(files):
        (static / f"{index}.js").write_text("x")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    stubs = {
        "curl": 'case "$*" in *"/accounts/account/tokens/verify"*) '
        """echo '{"result":{"id":"token-id"}}';; *) exit 22;; esac""",
        "aws": f'echo "$AWS_ACCESS_KEY_ID $AWS_SECRET_ACCESS_KEY $*" > {tmp_path}/aws\nexit {aws_exit}',
        "sha256sum": "python3 -c 'import hashlib,sys;"
        'print(hashlib.sha256(sys.stdin.buffer.read()).hexdigest(), "-")\'',
    }
    for name, body in stubs.items():
        stub = bin_dir / name
        stub.write_text(f"#!/bin/sh\n{body}\n")
        stub.chmod(0o755)
    return subprocess.run(
        ["bash", str(SCRIPT), "keep-web-static", str(tmp_path / "assets")],
        env={
            "PATH": f"{bin_dir}:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin",
            "CLOUDFLARE_API_TOKEN": TOKEN,
            "CLOUDFLARE_ACCOUNT_ID": "account",
            "WEB_STATIC_BUCKET": "bucket",
        },
        capture_output=True,
        text=True,
        check=False,
    )


def test_copies_the_build_under_the_paths_the_worker_asks_for(tmp_path: Path) -> None:
    proc = _keep(tmp_path, files=2)
    assert proc.returncode == 0, proc.stderr
    key_id, secret, *command = (tmp_path / "aws").read_text().split()
    assert (key_id, secret) == ("token-id", hashlib.sha256(TOKEN.encode()).hexdigest())
    assert command[-1] == "s3://bucket/_next/static"
    assert "kept 2 files" in proc.stdout
    assert TOKEN not in proc.stdout + proc.stderr


def test_a_failed_copy_stops_the_deploy(tmp_path: Path) -> None:
    assert _keep(tmp_path, files=1, aws_exit=1).returncode != 0


def test_an_empty_build_stops_the_deploy(tmp_path: Path) -> None:
    proc = _keep(tmp_path, files=0)
    assert proc.returncode != 0
    assert not (tmp_path / "aws").exists()
