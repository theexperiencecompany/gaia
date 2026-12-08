"""A worktree's infra start reaches its Postgres step from the directory nx runs it in."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess

REPO = Path(__file__).resolve().parents[3]
SCRIPT = "scripts/dev/docker-up.sh"
# docker and curl stand-ins that succeed and record what they were asked.
FAKE = """#!/bin/bash
echo "$(basename "$0") $*" >> "$FAKE_STATE/log"
exit 0
"""


def test_a_worktree_start_creates_its_postgres_database(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name in ("docker", "curl"):
        fake = bin_dir / name
        fake.write_text(FAKE)
        fake.chmod(0o755)
    env = {
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "FAKE_STATE": str(tmp_path),
        "GAIA_WT_SLOT": "5",
        "WT_REDIS_PORT": "7850",
        "RABBITMQ_VHOST": "wt50",
        "RABBITMQ_URL": "amqp://guest:guest@localhost:5672/wt50",  # pragma: allowlist secret
        "POSTGRES_URL": "postgresql://postgres:postgres@localhost:5432/gaia_wt50",  # pragma: allowlist secret
    }

    run = subprocess.run(
        ["bash", SCRIPT], cwd=REPO, env=env, check=False, capture_output=True, text=True
    )

    assert run.returncode == 0, run.stderr
    assert "gaia_wt50" in (tmp_path / "log").read_text()
