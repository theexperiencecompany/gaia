"""`selfhost.sh` boots the checkout under test and freezes exactly the stack's PostgreSQL.

`gaia up` boots the CLI's recorded install, so `prepare` must record THIS
checkout or the lane would clone master and test that instead, and record it in
a config dir of the lane's own, never the developer's ~/.gaia. `postgres` must
target the self-host project's postgres container, never another project's.
"""

from __future__ import annotations

import ipaddress
import json
import os
from pathlib import Path
import subprocess

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT = REPO_ROOT / "scripts" / "ci" / "selfhost.sh"

# `docker ps -aq --filter ...` answers the postgres container id only for the
# gaia-selfhost project's postgres service; every call is recorded in $DOCKER_CALLS.
DOCKER_STUB = """#!/usr/bin/env bash
set -euo pipefail
echo "$*" >> "$DOCKER_CALLS"
if [[ "$1" == "ps" ]]; then
  [[ "$*" == *"com.docker.compose.project=gaia-selfhost"* \\
    && "$*" == *"com.docker.compose.service=postgres"* ]] && echo "postgres-cid"
  exit 0
fi
"""


@pytest.fixture
def env(tmp_path: Path) -> dict[str, str]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    stub = bin_dir / "docker"
    stub.write_text(DOCKER_STUB)
    stub.chmod(0o755)
    home = tmp_path / "home"
    home.mkdir()
    result = dict(os.environ)
    result.update(
        PATH=f"{bin_dir}{os.pathsep}{result['PATH']}",
        HOME=str(home),
        DOCKER_CALLS=str(tmp_path / "docker-calls.txt"),
        RUNNER_TEMP=str(tmp_path / "runner-temp"),
    )
    result.pop("GITHUB_ACTIONS", None)
    result.pop("GAIA_CONFIG_DIR", None)
    result.pop("LLM_STUB_PORT", None)
    return result


def _run(env: dict[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(SCRIPT), *args], env=env, capture_output=True, text=True, check=False
    )


def _lane_config_dir(env: dict[str, str]) -> Path:
    return Path(env["RUNNER_TEMP"]) / "gaia-config"


def test_prepare_records_this_checkout_as_the_install(env: dict[str, str]) -> None:
    result = _run(env, "prepare")

    assert result.returncode == 0, result.stderr
    config = json.loads((_lane_config_dir(env) / "config.json").read_text())
    assert config == {"repoPath": str(REPO_ROOT)}


def test_prepare_leaves_the_developers_own_cli_config_alone(env: dict[str, str]) -> None:
    """Regression: prepare overwrote ~/.gaia/config.json, losing a developer's real self-host install."""
    own = Path(env["HOME"]) / ".gaia" / "config.json"
    own.parent.mkdir()
    own.write_bytes(b'{"repoPath": "/Users/me/gaia", "setupComplete": true}\n')

    result = _run(env, "prepare")

    assert result.returncode == 0, result.stderr
    assert own.read_bytes() == b'{"repoPath": "/Users/me/gaia", "setupComplete": true}\n'
    assert sorted(p.name for p in own.parent.iterdir()) == ["config.json"]


def test_postgres_pause_freezes_the_selfhost_postgres_container(env: dict[str, str]) -> None:
    result = _run(env, "postgres", "pause")

    assert result.returncode == 0, result.stderr
    assert Path(env["DOCKER_CALLS"]).read_text().splitlines()[-1] == "pause postgres-cid"


def test_postgres_refuses_an_unknown_action(env: dict[str, str]) -> None:
    result = _run(env, "postgres", "stop")

    assert result.returncode != 0
    assert not Path(env["DOCKER_CALLS"]).exists()


def test_logs_keeps_the_cli_build_log_a_failed_up_points_at(
    env: dict[str, str], tmp_path: Path
) -> None:
    cli_logs = _lane_config_dir(env) / "logs"
    cli_logs.mkdir(parents=True)
    (cli_logs / "compose-build-2026-11-22T23-39-02.log").write_text("Type error: boom\n")
    out_dir = tmp_path / "out"

    result = _run({**env, "OUT_DIR": str(out_dir)}, "logs")

    assert result.returncode == 0, result.stderr
    kept = out_dir / "gaia-cli" / "compose-build-2026-11-22T23-39-02.log"
    assert kept.read_text() == "Type error: boom\n"


def test_stub_finds_the_host_address_without_linux_only_tools(
    env: dict[str, str], tmp_path: Path
) -> None:
    """Regression: `ip route get` does not exist on macOS, so the stub never started there."""
    bin_dir = Path(env["PATH"].split(os.pathsep)[0])
    (bin_dir / "ip").write_text("#!/bin/sh\nexit 127\n")
    (bin_dir / "ip").chmod(0o755)
    (bin_dir / "nohup").write_text("#!/bin/sh\nexit 0\n")
    (bin_dir / "nohup").chmod(0o755)
    (bin_dir / "curl").write_text('#!/bin/sh\necho "$*" >> "$DOCKER_CALLS"\n')
    (bin_dir / "curl").chmod(0o755)
    output = tmp_path / "steps.out"

    result = _run({**env, "OUT_DIR": str(tmp_path / "out"), "GITHUB_OUTPUT": str(output)}, "stub")

    assert result.returncode == 0, result.stderr
    base_url = output.read_text().strip().removeprefix("base_url=")
    host = base_url.removeprefix("http://").split(":")[0]
    assert ipaddress.ip_address(host).is_private
    assert base_url == f"http://{host}:9797/api/v1"


def test_down_removes_the_selfhost_project_with_its_volumes(env: dict[str, str]) -> None:
    result = _run(env, "down")

    assert result.returncode == 0, result.stderr
    assert Path(env["DOCKER_CALLS"]).read_text().splitlines() == [
        "compose -p gaia-selfhost down --volumes --remove-orphans"
    ]
