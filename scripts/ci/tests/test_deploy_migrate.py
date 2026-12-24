"""deploy.sh migrate: the release step runs as a one-shot job of the new image, and touches no service.

``docker`` is a fake on PATH that plays a small Swarm: the backend's task template and one
task per job whose outcome the test sets. Every call is recorded, so a test asserts which
calls changed the Swarm: the release job's create and remove, and never a scale.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess

CI = Path(__file__).parent.parent
SCRIPT = CI / "deploy.sh"
ENTRYPOINT = CI.parent / "docker-entrypoint.sh"
IMAGE = "ghcr.io/theexperiencecompany/gaia:2611.21.abc1234"
ENV_SECRET = "postgresql://user:hunter2@postgres/gaia"

TEMPLATE_ENV = ["ENV=production", f"POSTGRES_HINT={ENV_SECRET}"]
TEMPLATE = {
    "ContainerSpec": {
        "Image": "ghcr.io/theexperiencecompany/gaia:2611.20.old0000@sha256:aaa",
        "Dir": "/app/apps/api",
        "Env": TEMPLATE_ENV,
        "Secrets": [
            {
                "SecretName": "gaia_infisical_project_id",
                "File": {"Name": "gaia_infisical_project_id"},
            },
            {"SecretName": "gaia_metrics_token", "File": {"Name": "gaia_metrics_token"}},
        ],
    },
    "Networks": [{"Target": "net-shared"}, {"Target": "net-browser"}],
}

DOCKER_STUB = r"""#!/usr/bin/env python3
import json, os, sys
from pathlib import Path

state = Path(os.environ["STATE"])
args = sys.argv[1:]
assert args[:2] == ["--context", "prod"], args
args = args[2:]
with (state / "calls").open("a") as log:
    log.write(json.dumps(args) + "\n")

def read(name, default=""):
    path = state / name
    return path.read_text().strip() if path.exists() else default

if args[:2] == ["service", "inspect"]:
    fmt = args[4]
    if fmt != "{{json .Spec.TaskTemplate}}":
        sys.exit(f"unexpected inspect format {fmt}")
    print(read("template"))
elif args[:2] == ["service", "create"]:
    name = args[args.index("--name") + 1]
    kind = args[args.index("--label") + 1].split("=", 1)[1]
    env_file = Path(args[args.index("--env-file") + 1])
    (state / f"env-{kind}").write_text(env_file.read_text())
    (state / f"job-{name}").write_text(kind)
elif args[:2] == ["service", "ps"] and "--quiet" in args:
    print(f"task-{args[2]}")
elif args[0] == "inspect":
    name = args[1].removeprefix("task-")
    kind = read(f"job-{name}")
    outcome = read(f"outcome-{kind}")
    if outcome.isdigit():
        state_name = "complete" if outcome == "0" else "failed"
        print(json.dumps({"State": state_name, "ContainerStatus": {"ExitCode": int(outcome)}}))
    elif outcome == "rejected":
        print(json.dumps({"State": "rejected", "Err": "No such image: gaia:2611.21.abc1234"}))
    else:
        print(json.dumps({"State": outcome}))
elif args[:2] == ["service", "logs"]:
    print(f"log of {args[3]}")
elif args[:2] == ["service", "rm"]:
    pass
else:
    sys.exit(f"unexpected docker call: {args}")
"""


def _swarm(tmp_path: Path, *, release: str = "0") -> Path:
    state = tmp_path / "state"
    state.mkdir()
    (state / "template").write_text(json.dumps(TEMPLATE))
    (state / "outcome-release").write_text(release)
    return state


def _migrate(
    tmp_path: Path, state: Path, **env: str
) -> tuple[subprocess.CompletedProcess[str], list[list[str]]]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    docker = bin_dir / "docker"
    docker.write_text(DOCKER_STUB)
    docker.chmod(0o755)
    result = subprocess.run(
        ["bash", str(SCRIPT), "migrate"],
        env={
            "PATH": f"{bin_dir}:{os.environ['PATH']}",
            "STATE": str(state),
            "GAIA_IMAGE_TAG": "2611.21.abc1234",
            "MIGRATE_POLL_SECS": "0",
            **env,
        },
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    calls = [json.loads(line) for line in (state / "calls").read_text().splitlines()]
    return result, calls


def _steps(calls: list[list[str]]) -> list[str]:
    """List the calls that change the Swarm, in order: job creates and removes, and scales."""
    steps: list[str] = []
    for call in calls:
        if call[:2] == ["service", "create"]:
            steps.append("create " + call[call.index("--label") + 1].split("=", 1)[1])
        elif call[:2] == ["service", "rm"]:
            job = re.fullmatch(r"gaia-migrate-(.+)-local-\d+", call[2])
            assert job, call
            steps.append("rm " + job.group(1))
        elif call[:2] == ["service", "scale"]:
            steps.append("scale " + " ".join(call[3:]))
    return steps


def test_the_release_step_runs_as_one_job_and_touches_no_service(tmp_path: Path) -> None:
    state = _swarm(tmp_path)
    result, calls = _migrate(tmp_path, state)
    assert result.returncode == 0, result.stdout + result.stderr
    assert _steps(calls) == ["create release", "rm release"]


def test_the_job_does_not_wait_for_a_file_store_it_cannot_mount(tmp_path: Path) -> None:
    state = _swarm(tmp_path)
    _, calls = _migrate(tmp_path, state)
    create = next(call for call in calls if call[:2] == ["service", "create"])
    assert create[create.index("--env") + 1] == "JUICEFS_MOUNT=off"

    bin_dir = tmp_path / "entrypoint-bin"
    bin_dir.mkdir()
    touched = tmp_path / "touched"
    for tool in ("juicefs", "mountpoint", "python"):
        stub = bin_dir / tool
        stub.write_text(f'#!/bin/sh\necho "{tool} $*" >> "{touched}"\nexit 1\n')
        stub.chmod(0o755)
    storage = ("R2_ACCOUNT_ID", "R2_BUCKET", "R2_ACCESS_KEY", "R2_SECRET_KEY")
    result = subprocess.run(
        ["sh", str(ENTRYPOINT), "echo", "the job ran"],
        env={
            "PATH": f"{bin_dir}:{os.environ['PATH']}",
            **dict.fromkeys((*storage, "JUICEFS_META_URL_TEMPLATE"), "set"),
            "JUICEFS_MOUNT": "off",
        },
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[-1] == "the job ran"
    assert not touched.exists(), touched.read_text()


def test_a_failed_release_step_fails_the_deploy(tmp_path: Path) -> None:
    state = _swarm(tmp_path, release="1")
    result, calls = _migrate(tmp_path, state)
    assert result.returncode != 0
    assert _steps(calls) == ["create release", "rm release"]
    assert "the release's migrations failed (exit 1)" in result.stderr


def test_a_release_job_that_never_runs_names_the_task_error_and_is_removed(tmp_path: Path) -> None:
    state = _swarm(tmp_path, release="rejected")
    result, calls = _migrate(tmp_path, state)
    assert result.returncode != 0
    assert _steps(calls) == ["create release", "rm release"]
    assert "task rejected: No such image" in result.stderr


def test_a_job_past_its_timeout_fails_and_is_removed(tmp_path: Path) -> None:
    state = _swarm(tmp_path, release="running")
    result, calls = _migrate(tmp_path, state, MIGRATE_RELEASE_TIMEOUT_SECS="0")
    assert result.returncode != 0
    assert "did not finish within 0s (task running)" in result.stderr
    assert _steps(calls) == ["create release", "rm release"]


def test_the_job_runs_the_new_image_with_the_backends_secrets_networks_and_env(
    tmp_path: Path,
) -> None:
    state = _swarm(tmp_path)
    result, calls = _migrate(tmp_path, state)
    assert result.returncode == 0, result.stdout + result.stderr
    [release] = [call for call in calls if call[:2] == ["service", "create"]]
    assert release[release.index("--mode") : release.index("--mode") + 2] == [
        "--mode",
        "replicated-job",
    ]
    assert release[release.index("--restart-condition") + 1] == "none"
    assert release[release.index("--workdir") + 1] == "/app/apps/api"
    assert [release[i + 1] for i, a in enumerate(release) if a == "--secret"] == [
        "source=gaia_infisical_project_id,target=gaia_infisical_project_id",
        "source=gaia_metrics_token,target=gaia_metrics_token",
    ]
    assert [release[i + 1] for i, a in enumerate(release) if a == "--network"] == [
        "net-shared",
        "net-browser",
    ]
    assert release[release.index(IMAGE) :] == [
        IMAGE,
        "python",
        "-m",
        "scripts.post_deploy",
        "--apply",
    ]
    assert (state / "env-release").read_text().splitlines() == TEMPLATE_ENV
    assert ENV_SECRET not in json.dumps(calls) + result.stdout + result.stderr
