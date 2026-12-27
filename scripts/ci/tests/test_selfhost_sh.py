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
import shutil
import subprocess
import time

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]
# What `gaia up` writes into the checkout it boots.
SETTINGS = ("apps/api/.env", "packages/cli/selfhost/.env", "packages/cli/selfhost/.env.bak")

# `docker ps -aq --filter ...` answers the postgres container id only for the
# gaia-selfhost project's postgres service; the listings by name answer
# $PROJECT_CONTAINERS and $PROJECT_VOLUMES. Every call is recorded in $DOCKER_CALLS.
DOCKER_STUB = """#!/usr/bin/env bash
set -euo pipefail
echo "$*" >> "$DOCKER_CALLS"
[[ -z "${DOCKER_DOWN:-}" ]] || { echo "Cannot connect to the Docker daemon" >&2; exit 1; }
if [[ "$*" == *"com.docker.compose.project=gaia-selfhost"*"--format"* ]]; then
  [[ "$1" == "ps" ]] && printf '%s' "${PROJECT_CONTAINERS:-}"
  [[ "$1" == "volume" ]] && printf '%s' "${PROJECT_VOLUMES:-}"
  [[ "$1" == "volume" && -e "${LEFT_AFTER_DOWN:-/nonexistent}" ]] && echo gaia-selfhost_workspace
  exit 0
fi
if [[ "$1" == "compose" && -n "${LEFT_AFTER_DOWN:-}" ]]; then touch "$LEFT_AFTER_DOWN"; fi
if [[ "$*" == "ps -aq --filter volume=gaia-selfhost_workspace" ]]; then
  printf '%s' "${WORKSPACE_CONTAINERS:-}"
  exit 0
fi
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
    # A checkout of its own: the lane writes and removes settings files in the one it runs from.
    checkout = tmp_path / "checkout"
    for rel in ("scripts/ci/selfhost.sh", "scripts/ci/lib/log.sh"):
        (checkout / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(REPO_ROOT / rel, checkout / rel)
    for rel in SETTINGS:
        (checkout / rel).parent.mkdir(parents=True, exist_ok=True)
    home = tmp_path / "home"
    home.mkdir()
    result = dict(os.environ)
    result.update(
        PATH=f"{bin_dir}{os.pathsep}{result['PATH']}",
        HOME=str(home),
        CHECKOUT=str(checkout),
        DOCKER_CALLS=str(tmp_path / "docker-calls.txt"),
        RUNNER_TEMP=str(tmp_path / "runner-temp"),
        # A call that got past the stub must not reach a developer's real install.
        DOCKER_HOST=f"unix://{tmp_path}/no-docker.sock",
    )
    result.pop("GITHUB_ACTIONS", None)
    result.pop("GAIA_CONFIG_DIR", None)
    result.pop("LLM_STUB_PORT", None)
    return result


def _run(env: dict[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", f"{env['CHECKOUT']}/scripts/ci/selfhost.sh", *args],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def _lane_config_dir(env: dict[str, str]) -> Path:
    return Path(env["RUNNER_TEMP"]) / "gaia-config"


def test_prepare_records_this_checkout_as_the_install(env: dict[str, str]) -> None:
    result = _run(env, "prepare")

    assert result.returncode == 0, result.stderr
    config = json.loads((_lane_config_dir(env) / "config.json").read_text())
    assert config == {"repoPath": env["CHECKOUT"]}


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


COMPOSE_DOWN = "compose -p gaia-selfhost down --volumes --remove-orphans"


def _run_lane(
    env: dict[str, str], tmp_path: Path, *, command: str = "e2e", **extra: str
) -> subprocess.CompletedProcess[str]:
    """Run the lane with every program it starts stubbed: no CLI, stub server or browser."""
    bin_dir = Path(env["PATH"].split(os.pathsep)[0])
    for name, body in {
        "pnpm": 'echo "pnpm $*" >> "${STARTED:-/dev/null}"; [[ "$*" == "exec e2e run"* ]] && exit "${JOURNEY_EXIT:-0}"; exit "${PNPM_EXIT:-0}"',
        "node": 'echo "node $*" >> "${STARTED:-/dev/null}"; '
        + "; ".join(f'echo SETUP_MODE=selfhost > "$CHECKOUT/{rel}"' for rel in SETTINGS),
        "nohup": "exec sleep 60",
        "curl": "printf 200",
    }.items():
        (bin_dir / name).write_text(f"#!/usr/bin/env bash\n{body}\n")
        (bin_dir / name).chmod(0o755)
    return _run({**env, "OUT_DIR": str(tmp_path / "out"), **extra}, command)


@pytest.mark.parametrize(
    ("existing", "named"),
    [
        (
            {"PROJECT_VOLUMES": "gaia-selfhost_pgdata\ngaia-selfhost_workspace\n"},
            "gaia-selfhost_pgdata",
        ),
        ({"PROJECT_CONTAINERS": "gaia-selfhost-proxy-1\n"}, "gaia-selfhost-proxy-1"),
    ],
    ids=["volume", "container"],
)
def test_e2e_refuses_a_machine_with_a_self_host_install(
    env: dict[str, str], tmp_path: Path, existing: dict[str, str], named: str
) -> None:
    """Regression: the lane's teardown would have deleted a real install's volumes (#2462)."""
    result = _run_lane(env, tmp_path, **existing)

    assert result.returncode != 0
    assert named in result.stderr
    assert "would delete" in result.stderr
    assert COMPOSE_DOWN not in Path(env["DOCKER_CALLS"]).read_text().splitlines()
    assert not (tmp_path / "out").exists()
    assert not Path(env["RUNNER_TEMP"]).exists()


def test_e2e_refuses_when_docker_cannot_say_what_exists(
    env: dict[str, str], tmp_path: Path
) -> None:
    result = _run_lane(env, tmp_path, DOCKER_DOWN="1")

    assert result.returncode != 0
    assert COMPOSE_DOWN not in Path(env["DOCKER_CALLS"]).read_text().splitlines()
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize("pnpm_exit", ["0", "1"], ids=["green", "failed"])
def test_e2e_on_a_clean_machine_removes_the_stack_it_made(
    env: dict[str, str], tmp_path: Path, pnpm_exit: str
) -> None:
    result = _run_lane(env, tmp_path, PNPM_EXIT=pnpm_exit)

    assert (result.returncode == 0) == (pnpm_exit == "0"), result.stderr
    assert Path(env["DOCKER_CALLS"]).read_text().splitlines().count(COMPOSE_DOWN) == 1
    assert not (tmp_path / "out" / "llm-stub.pid").exists()


def test_e2e_removes_the_code_sandboxes_compose_does_not_know(
    env: dict[str, str], tmp_path: Path
) -> None:
    """Regression: a sandbox outlived the lane and kept the workspace volume (first full Mac run)."""
    result = _run_lane(env, tmp_path, WORKSPACE_CONTAINERS="sandbox-cid\nbackend-cid\n")

    assert result.returncode == 0, result.stderr
    calls = Path(env["DOCKER_CALLS"]).read_text().splitlines()
    assert calls.index("rm -f sandbox-cid backend-cid") < calls.index(COMPOSE_DOWN)


def test_e2e_fails_when_its_teardown_leaves_something(env: dict[str, str], tmp_path: Path) -> None:
    """`docker compose down` exits 0 even when a volume is still in use."""
    left = tmp_path / "left"
    result = _run_lane(env, tmp_path, LEFT_AFTER_DOWN=str(left))

    assert result.returncode != 0
    assert "gaia-selfhost_workspace" in result.stderr


@pytest.mark.parametrize(
    "existing",
    [
        {"PROJECT_VOLUMES": "gaia-selfhost_pgdata\n"},
        {"PROJECT_CONTAINERS": "gaia-selfhost-proxy-1\n"},
    ],
    ids=["volume", "container"],
)
def test_up_refuses_a_machine_with_a_self_host_install(
    env: dict[str, str], tmp_path: Path, existing: dict[str, str]
) -> None:
    """Regression: `up` would have run this checkout's migrations on a real install's data."""
    started = tmp_path / "started"
    result = _run_lane(env, tmp_path, command="up", STARTED=str(started), **existing)

    assert result.returncode != 0
    assert next(iter(existing.values())).strip() in result.stderr
    assert not started.exists()


def test_up_boots_on_a_clean_machine(env: dict[str, str], tmp_path: Path) -> None:
    started = tmp_path / "started"
    result = _run_lane(env, tmp_path, command="up", STARTED=str(started))

    assert result.returncode == 0, result.stderr
    assert "up --yes --code-sandbox --build" in started.read_text()


@pytest.mark.parametrize("command", ["e2e", "up"])
@pytest.mark.parametrize("settings", SETTINGS)
def test_the_lane_refuses_a_checkout_with_settings_of_its_own(
    env: dict[str, str], tmp_path: Path, settings: str, command: str
) -> None:
    """Regression: `gaia up` would have written self-host settings into a developer's real .env."""
    own = Path(env["CHECKOUT"]) / settings
    own.write_bytes(b"OPENROUTER_API_KEY=mine\n")

    result = _run_lane(env, tmp_path, command=command)

    assert result.returncode != 0
    assert settings in result.stderr
    assert own.read_bytes() == b"OPENROUTER_API_KEY=mine\n"
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize("journey", ["0", "1"], ids=["green", "failed"])
def test_e2e_leaves_no_settings_in_the_checkout(
    env: dict[str, str], tmp_path: Path, journey: str
) -> None:
    result = _run_lane(env, tmp_path, JOURNEY_EXIT=journey)

    assert (result.returncode == 0) == (journey == "0"), result.stderr
    assert [rel for rel in SETTINGS if (Path(env["CHECKOUT"]) / rel).exists()] == []


def test_teardown_is_not_a_command_of_its_own(env: dict[str, str]) -> None:
    """Only e2e, which proved the project was empty first, may delete its volumes."""
    result = _run(env, "down")

    assert result.returncode == 2
    assert not Path(env["DOCKER_CALLS"]).exists()


def test_prebuild_builds_the_images_gaia_up_builds(env: dict[str, str]) -> None:
    calls = Path(env["DOCKER_CALLS"])

    result = _run(env, "prebuild")

    assert result.returncode == 0, result.stderr
    deadline = time.monotonic() + 10
    while not (calls.exists() and calls.read_text()) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert calls.read_text().split() == [
        *("buildx", "bake", "-f", "docker-compose.selfhost.yml", "-f", "docker-compose.build.yml"),
        *("--allow", f"fs.read={env['CHECKOUT']}"),
        *("--set", "*.output=type=docker,compression=uncompressed", "--progress", "plain"),
    ]


def test_no_service_waits_a_whole_interval_for_its_first_check() -> None:
    """Regression: the web app was up at once, and `gaia up` waited 30 s for Docker to look at it."""
    compose = yaml.safe_load(
        (REPO_ROOT / "packages/cli/selfhost/docker-compose.selfhost.yml").read_text()
    )
    checks = {
        name: service["healthcheck"]
        for name, service in compose["services"].items()
        if "healthcheck" in service
    }

    assert checks
    # Docker reads start_interval only inside a start_period.
    assert [
        name for name, c in checks.items() if not {"start_interval", "start_period"} <= c.keys()
    ] == []


def test_a_source_build_builds_each_image_once() -> None:
    """Run 51422260201: two services exported one tag at once, and Docker refused the second."""
    selfhost = Path(__file__).parents[3] / "packages" / "cli" / "selfhost"
    base, built = (
        yaml.safe_load((selfhost / f"docker-compose.{name}.yml").read_text())["services"]
        for name in ("selfhost", "build")
    )

    tags = [base[name]["image"] for name, service in built.items() if "build" in service]

    assert len(tags) == len(set(tags)) > 0
