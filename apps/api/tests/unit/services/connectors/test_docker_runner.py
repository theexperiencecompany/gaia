"""The self-host docker runner: the call image, and how a call or a login gets its payload."""

import asyncio
from asyncio.subprocess import Process
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
import json
import sys
import time
from unittest.mock import ANY, AsyncMock, MagicMock, patch

from app.constants.connectors import CONNECTOR_DOCKER_CONTAINER_PREFIX, CONNECTOR_DOCKER_USER
from app.constants.sandbox import SANDBOX_USER_HOME
from app.models.connector_models import InstallPackage, PackageManager
from app.services.connectors import docker_runner
from app.services.connectors.docker_egress import EgressProxy
from app.services.connectors.docker_runner import _image_script, connector_image
from app.services.connectors.runner import RunRequest

MODULE = "app.services.connectors.docker_runner"
ENTRYPOINT = "/usr/local/lib/gaia-connector/entrypoint.py"
_PIP = InstallPackage(manager=PackageManager.PIP, name="httpie", version="3.2.4")
_SECRET = "gho_runner-secret-0123456789"  # pragma: allowlist secret
_EGRESS = EgressProxy(network="gaia-call-net", env={"HTTPS_PROXY": "http://egress:3128"})


def test_the_image_gives_the_call_uid_a_passwd_entry_with_the_runner_home() -> None:
    uid, gid = CONNECTOR_DOCKER_USER.split(":")

    assert f"useradd --uid {uid} --gid {gid} --home-dir {SANDBOX_USER_HOME}" in _image_script(())


def test_a_different_package_set_runs_in_a_different_image() -> None:
    assert connector_image(()) != connector_image((_PIP,))
    assert connector_image((_PIP,)) == connector_image((_PIP,))


def _request(argv: tuple[str, ...]) -> RunRequest:
    return RunRequest(
        install=(),
        install_hosts=(),
        call_hosts=("api.github.com",),
        argv=argv,
        timeout_seconds=10,
        env={"GH_TOKEN": _SECRET},
    )


@asynccontextmanager
async def _egress(name: str, hosts: tuple[str, ...]) -> AsyncIterator[EgressProxy]:
    yield _EGRESS


async def test_a_call_hands_its_payload_to_the_entrypoint_on_stdin_never_in_argv() -> None:
    spawned: list[tuple[list[str], bytes | None]] = []

    async def echo_stdin(argv: list[str], *, stdin: bytes | None = None) -> Process:
        spawned.append((argv, stdin))
        return await asyncio.create_subprocess_exec(
            sys.executable,
            "-c",
            "import sys; sys.stdout.write(sys.stdin.read())",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )

    with (
        patch(f"{MODULE}.egress_proxy", _egress),
        patch(f"{MODULE}.spawn_process", echo_stdin),
        patch(f"{MODULE}._remove", AsyncMock()),
    ):
        result = await docker_runner._call(
            "img:1", _request(("gh", "pr", "list")), time.monotonic()
        )

    [(argv, stdin)] = spawned
    assert stdin is not None
    assert json.loads(stdin) == {"env": {"GH_TOKEN": _SECRET}, "files": []}
    assert result.stdout == stdin.decode()
    assert "--interactive" in argv
    assert "--detach" not in argv
    assert argv[argv.index("img:1") + 1 :] == ["python3", ENTRYPOINT, "gh", "pr", "list"]
    assert not any(_SECRET in arg for arg in argv)


async def test_a_login_writes_its_payload_by_exec_once_its_keep_alive_container_is_up() -> None:
    calls = MagicMock()
    calls.start_detached = AsyncMock()
    calls.docker = AsyncMock()
    session = MagicMock(start=AsyncMock(), stop=AsyncMock())
    with (
        patch(f"{MODULE}._ready_image", AsyncMock(return_value="img:1")),
        patch(f"{MODULE}.egress_proxy", _egress),
        patch(f"{MODULE}._start_detached", calls.start_detached),
        patch(f"{MODULE}._docker_or_raise", calls.docker),
        patch(f"{MODULE}._DockerLogin", MagicMock(return_value=session)),
        patch(f"{MODULE}._remove", AsyncMock()),
    ):
        async with docker_runner.DockerConnectorRunner().login(_request(("gh", "auth", "login"))):
            pass

    [run_argv] = calls.start_detached.await_args.args
    name = run_argv[run_argv.index("--name") + 1]
    assert name.startswith(f"{CONNECTOR_DOCKER_CONTAINER_PREFIX}login-")
    assert "--detach" in run_argv
    assert "--interactive" not in run_argv
    assert run_argv[run_argv.index("img:1") + 1] == "sleep"
    assert [c[0] for c in calls.mock_calls] == ["start_detached", "docker"]
    calls.docker.assert_awaited_once_with(
        "exec", "--interactive", name, "python3", ENTRYPOINT, "true", stdin=ANY
    )
    payload = calls.docker.await_args.kwargs["stdin"]
    assert json.loads(payload) == {"env": {"GH_TOKEN": _SECRET}, "files": []}
    session.start.assert_awaited_once_with(("gh", "auth", "login"))
