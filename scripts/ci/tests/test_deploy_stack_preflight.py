"""deploy.sh stack: a rendered image missing from the registry stops the rollout.

``docker`` is a fake on PATH: ``stack config`` renders a fixed stack,
``manifest inspect`` succeeds for the refs in a file, and ``stack deploy`` is
recorded. A missing ``gaia-fortress`` tag used to surface only as a
half-rolled stack, after the services that did pull had already been replaced.
"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess

import pytest

SCRIPT = Path(__file__).parent.parent / "deploy.sh"
NS = "ghcr.io/theexperiencecompany"

DOCKER_STUB = """\
#!/usr/bin/env bash
case "$*" in
  *"stack config"*) cat "$STATE/rendered.yml" ;;
  "manifest inspect "*) grep -qxF "$3" "$STATE/registry" ;;
  *"stack deploy"*) echo "$*" >> "$STATE/deploys" ;;
  *) echo "unexpected docker call: $*" >&2; exit 1 ;;
esac
"""

RENDERED = f"""\
services:
  gaia-backend:
    image: {NS}/gaia:2612.02.abc
  voice-agent-worker:
    image: {NS}/gaia:2612.02.abc
  browser-host-fallback:
    image: {NS}/gaia-fortress:2612.02.abc
  chromadb:
    image: chromadb/chroma:1.5.1@sha256:ccc
"""


def _yq_dir() -> str:
    """Directory of a runnable yq: PATH's, else a mise install (its shim needs a repo config)."""
    candidates = [
        shutil.which("yq"),
        *map(str, (Path.home() / ".local/share/mise/installs/yq").glob("*/yq")),
    ]
    for candidate in candidates:
        if (
            candidate
            and subprocess.run(
                [candidate, "--version"], capture_output=True, check=False
            ).returncode
            == 0
        ):
            return str(Path(candidate).parent)
    pytest.skip("no runnable yq on this machine; the deploy runner has one")


def _deploy(tmp_path: Path, registry: list[str]) -> tuple[subprocess.CompletedProcess[str], Path]:
    state = tmp_path / "state"
    state.mkdir()
    (state / "rendered.yml").write_text(RENDERED)
    (state / "registry").write_text("".join(f"{ref}\n" for ref in registry))
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    docker = bin_dir / "docker"
    docker.write_text(DOCKER_STUB)
    docker.chmod(0o755)
    obs = tmp_path / ".infra/docker/observability"
    obs.mkdir(parents=True)
    for name in (
        "prometheus.yml",
        "loki-config.yaml",
        "promtail-config.yaml",
        "blackbox.yml",
        "rabbitmq-enabled-plugins",
    ):
        (obs / name).write_text("x\n")
    (tmp_path / ".infra/docker/docker-compose.prod.yml").write_text("services: {}\n")
    result = subprocess.run(
        ["bash", str(SCRIPT), "stack"],
        env={"PATH": f"{bin_dir}:{_yq_dir()}:{os.environ['PATH']}", "STATE": str(state)},
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    return result, state / "deploys"


def test_a_missing_image_stops_the_rollout_and_is_named(tmp_path: Path) -> None:
    result, deploys = _deploy(tmp_path, [f"{NS}/gaia:2612.02.abc"])
    assert result.returncode != 0
    assert f"{NS}/gaia-fortress:2612.02.abc" in result.stdout + result.stderr
    assert not deploys.exists()


def test_every_missing_image_is_named_in_one_failure(tmp_path: Path) -> None:
    result, deploys = _deploy(tmp_path, [])
    output = result.stdout + result.stderr
    assert result.returncode != 0
    assert f"{NS}/gaia:2612.02.abc" in output
    assert f"{NS}/gaia-fortress:2612.02.abc" in output
    assert "chromadb" not in output
    assert not deploys.exists()


def test_a_stack_whose_images_all_exist_is_deployed(tmp_path: Path) -> None:
    result, deploys = _deploy(
        tmp_path, [f"{NS}/gaia:2612.02.abc", f"{NS}/gaia-fortress:2612.02.abc"]
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert len(deploys.read_text().splitlines()) == 1


@pytest.mark.regression
def test_a_service_dropped_from_the_stack_file_is_pruned(tmp_path: Path) -> None:
    """Regression: arq_worker and embedding-sidecar kept running after the stack file dropped them."""
    result, deploys = _deploy(
        tmp_path, [f"{NS}/gaia:2612.02.abc", f"{NS}/gaia-fortress:2612.02.abc"]
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "--prune" in deploys.read_text().split()
