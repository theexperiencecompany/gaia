"""docker-up.sh leaves running shared containers alone, except one booting an image the compose file no longer names, and reaches its Postgres step from any directory."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess

import yaml

REPO = Path(__file__).resolve().parents[3]
SCRIPT = Path(__file__).resolve().parents[1] / "docker-up.sh"
COMPOSE_IMAGES = {"postgres": "gaia-postgres:local", "redis": "redis:8-alpine"}
# Stands in for docker: `compose config` prints the compose file's images, `compose ps`
# finds a container only for a service in $FAKE_STATE/running-<service> (whose content is
# the image it was created from), and every call is recorded.
FAKE_DOCKER = """#!/bin/bash
echo "$*" >> "$FAKE_STATE/log"
args=" $* "
if [[ "$args" == *" config --format json "* ]]; then
  cat "$FAKE_STATE/config.json"
elif [[ "$args" == *" ps -a -q "* ]]; then
  service="${*: -1}"
  [ -e "$FAKE_STATE/running-$service" ] && echo "cid-$service"
elif [ "$1" = inspect ]; then
  container="${*: -1}"
  cat "$FAKE_STATE/running-${container#cid-}"
fi
exit 0
"""
# docker and curl stand-ins that succeed and record what they were asked.
FAKE_RECORDER = """#!/bin/bash
echo "$(basename "$0") $*" >> "$FAKE_STATE/log"
exit 0
"""


def _run(tmp_path: Path, running: dict[str, str]) -> list[str]:
    repo = tmp_path / "repo"
    (repo / "infra" / "docker").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    state = tmp_path / "state"
    state.mkdir()
    services = {name: {"image": image} for name, image in COMPOSE_IMAGES.items()}
    (state / "config.json").write_text(json.dumps({"services": services}))
    for service, image in running.items():
        (state / f"running-{service}").write_text(image)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake = bin_dir / "docker"
    fake.write_text(FAKE_DOCKER)
    fake.chmod(0o755)
    env = {
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "FAKE_STATE": str(state),
        "GAIA_WT_SLOT": "0",
    }
    result = subprocess.run(
        ["bash", str(SCRIPT)], cwd=repo, env=env, check=False, capture_output=True, text=True
    )
    assert result.returncode == 0, result.stderr
    return (state / "log").read_text().splitlines()


def _recreated(calls: list[str]) -> list[str]:
    return [call for call in calls if "--force-recreate" in call]


def test_a_container_on_an_image_the_compose_file_dropped_is_recreated(tmp_path: Path) -> None:
    calls = _run(tmp_path, {"postgres": "postgres:18-alpine", "redis": "redis:8-alpine"})

    assert _recreated(calls) == ["compose up -d --no-deps --force-recreate postgres"]


def test_containers_on_their_compose_images_are_left_running(tmp_path: Path) -> None:
    calls = _run(tmp_path, {"postgres": "gaia-postgres:local", "redis": "redis:8-alpine"})

    assert "compose up -d --no-recreate" in calls
    assert _recreated(calls) == []


def test_a_worktree_start_creates_its_postgres_database(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name in ("docker", "curl"):
        fake = bin_dir / name
        fake.write_text(FAKE_RECORDER)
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
        ["bash", str(SCRIPT)], cwd=REPO, env=env, check=False, capture_output=True, text=True
    )

    assert run.returncode == 0, run.stderr
    assert "gaia_wt50" in (tmp_path / "log").read_text()


def test_a_worktrees_services_take_no_network_of_their_own() -> None:
    """Docker's address pools hold about 30 networks; with one per worktree the next start failed."""
    compose = yaml.safe_load((REPO / "infra/docker/docker-compose.worktree.yml").read_text())
    assert {service.get("network_mode") for service in compose["services"].values()} == {"bridge"}
