"""The self-host runner against a stand-in docker CLI: what docker is told to run, and what comes back."""

import asyncio
import base64
import dataclasses
import io
import json
import re
import tarfile
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.config.deployment import DeploymentKind
from app.config.settings import settings
from app.constants.connectors import (
    CONNECTOR_DOCKER_USER,
    CONNECTOR_NON_PUBLIC_RANGES,
    CONNECTOR_RAW_OUTPUT_MAX_BYTES,
)
from app.constants.sandbox import SANDBOX_USER_HOME
from app.models.connector_packages import (
    InstallPackage,
    PackageManager,
)
from app.services.connectors import docker_runner
from app.services.connectors.docker_egress import EgressRules, squid_config
from app.services.connectors.docker_runner import (
    DockerConnectorRunner,
    _image_script,
    connector_image,
)
from app.services.connectors.install import install_script
from app.services.connectors.runner import (
    CONNECTOR_CALL_WORKDIR,
    RunnerFile,
    RunnerNotReadyError,
    RunOutcome,
    RunRequest,
    RunResult,
)
from app.services.sandbox import local_sandbox
from app.services.sandbox.local_sandbox import LOCAL_SANDBOX_IMAGE, LocalSandboxError
from app.utils.url_safety import NEVER_DIALED_RANGES
from tests.unit.services.connectors.conftest import FROZEN_NOW, FakeDocker, Spawned

_SECRET = "ghp_docker_runner_secret"  # pragma: allowlist secret
_PIP = InstallPackage(manager=PackageManager.PIP, name="httpie", version="3.2.4")
# A call lives its timeout, an install its own, each plus the sweep slack.
_TODAY = FROZEN_NOW // 86_400
# A call holds its slot, and its containers, for the install, its timeout and the runner slack.
_CALL_EXPIRES = f"gaia.connector.expires={FROZEN_NOW + 240 + 30 + 60 + 60}"
_INSTALL_EXPIRES = f"gaia.connector.expires={FROZEN_NOW + 240 + 60}"
_ENTRYPOINT = "/usr/local/lib/gaia-connector/entrypoint.py"
_FOREVER = "import time; time.sleep(60)"


def _request(**overrides: Any) -> RunRequest:
    fields: dict[str, Any] = {
        "install": (_PIP,),
        "install_hosts": ("pypi.org",),
        "call_hosts": ("api.github.com",),
        "argv": ("gh", "api", "user"),
        "timeout_seconds": 30,
        "env": {"GH_TOKEN": _SECRET},
        "files": (RunnerFile("~/.config/gh/hosts.yml", f"token: {_SECRET}".encode()),),
    }
    return RunRequest(**{**fields, **overrides})


def _without_duration(result: RunResult) -> RunResult:
    return dataclasses.replace(result, duration_ms=0)


def _proxy_env(owner: str) -> dict[str, str]:
    url = f"http://{owner}-proxy:3128"
    return {
        "HTTPS_PROXY": url,
        "https_proxy": url,
        "HTTP_PROXY": url,
        "http_proxy": url,
        "NO_PROXY": "",
        "no_proxy": "",
        "NODE_USE_ENV_PROXY": "1",
    }


def _only(spawns: list[Spawned]) -> Spawned:
    (spawn,) = spawns
    return spawn


def _name_after(spawn: Spawned) -> str:
    return spawn.args[spawn.args.index("--name") + 1]


def _image_missing(docker: FakeDocker, image: str) -> None:
    docker.answer("image", "inspect", "--format", "{{.Id}}", image, rc=1)


async def test_a_call_runs_in_a_locked_down_container_that_only_its_proxy_lets_out(
    fake_docker: FakeDocker,
) -> None:
    fake_docker.call_body = (
        "import sys; sys.stdout.write(sys.stdin.read()); sys.stderr.write('note')"
    )

    result = await DockerConnectorRunner().run(_request())

    call = _only(fake_docker.containers("call"))
    name = _name_after(call)
    assert re.fullmatch(r"gaia-connector-[0-9a-f]{12}", name)
    egress = [arg for key, value in _proxy_env(name).items() for arg in ("--env", f"{key}={value}")]
    assert call.args == [
        "run",
        "--interactive",
        "--name",
        name,
        "--label",
        "gaia.connector=call",
        "--label",
        _CALL_EXPIRES,
        "--network",
        f"{name}-net",
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges",
        "--memory",
        "1g",
        "--memory-swap",
        "1g",
        "--pids-limit",
        "256",
        "--cpus",
        "1",
        "--user",
        "1000:1000",
        "--workdir",
        CONNECTOR_CALL_WORKDIR,
        "--env",
        "HOME=/home/user",
        *egress,
        "--env",
        f"NODE_OPTIONS=--require {docker_runner._NODE_PROXY_PATH}",
        "--init",
        connector_image((_PIP,)),
        "python3",
        _ENTRYPOINT,
        "gh",
        "api",
        "user",
    ]
    # The payload reaches the entrypoint on stdin, which this call echoed back.
    assert call.stdin is not None and result.stdout == call.stdin.decode()
    assert json.loads(result.stdout) == {
        "env": {"GH_TOKEN": _SECRET},
        "files": [
            {
                "path": "/home/user/.config/gh/hosts.yml",
                "content": base64.b64encode(f"token: {_SECRET}".encode()).decode(),
            }
        ],
    }
    assert _without_duration(result) == RunResult(RunOutcome.OK, 0, result.stdout, "note")
    assert not any(_SECRET in arg for args in fake_docker.commands() for arg in args)


async def test_a_run_prepares_docker_sweeps_and_wraps_the_call_in_its_egress(
    fake_docker: FakeDocker,
) -> None:
    await DockerConnectorRunner().run(_request())

    commands = fake_docker.commands()
    name = _name_after(_only(fake_docker.containers("call")))
    assert commands[0] == ["image", "inspect", "--format", "{{.Id}}", LOCAL_SANDBOX_IMAGE]
    assert commands[4][:2] == ["image", "ls"]
    assert commands[5] == [
        "image",
        "ls",
        "gaia-connector-used",
        "--format",
        "{{.Repository}}:{{.Tag}}",
    ]
    image = connector_image((_PIP,))
    assert commands[6] == ["image", "inspect", "--format", "{{.Id}}", image]
    assert commands[7] == ["tag", image, f"gaia-connector-used:{image.split(':')[1]}-{_TODAY}"]
    assert commands[9][:4] == ["run", "--detach", "--name", f"{name}-proxy"]
    assert (
        f"SQUID_CONF={squid_config(EgressRules(('api.github.com',), denied_ranges=NEVER_DIALED_RANGES))}"
        in commands[9]
    )
    assert [args[:2] for args in commands] == [
        ["image", "inspect"],
        ["network", "create"],
        ["container", "ls"],
        ["network", "ls"],
        ["image", "ls"],
        ["image", "ls"],
        ["image", "inspect"],
        ["tag", connector_image((_PIP,))],
        ["network", "create"],
        ["run", "--detach"],
        ["network", "connect"],
        ["run", "--interactive"],
        ["rm", "-f"],
        ["rm", "--force"],
        ["network", "rm"],
    ]


async def test_leftovers_and_unused_images_are_swept_again_only_once_the_interval_passed(
    fake_docker: FakeDocker, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner = DockerConnectorRunner()

    await runner.run(_request())
    await runner.run(_request())
    swept_at_first = len(fake_docker.ran("image", "ls", "gaia-connector-used"))
    monkeypatch.setattr(docker_runner._sweeper, "_due_at", 0.0)
    await runner.run(_request())

    # A server stays up for weeks: swept once per process, its unused images would never go.
    assert (swept_at_first, len(fake_docker.ran("image", "ls", "gaia-connector-used"))) == (1, 2)
    assert len(fake_docker.containers("call")) == 3


async def test_a_failed_prune_makes_docker_unavailable_and_is_retried_next_run(
    fake_docker: FakeDocker,
) -> None:
    fake_docker.answer("image", "ls", rc=1, stderr="disk full\n")
    runner = DockerConnectorRunner()

    failed = await runner.run(_request())
    fake_docker.answer("image", "ls")
    retried = await runner.run(_request())

    assert _without_duration(failed) == RunResult(
        RunOutcome.RUNNER_UNAVAILABLE,
        None,
        "",
        "local docker is unavailable: docker image ls failed: disk full",
    )
    assert retried.outcome is RunOutcome.OK
    assert (len(fake_docker.ran("image", "ls")), len(fake_docker.containers("call"))) == (3, 1)


async def test_no_docker_binary_makes_the_runner_unavailable(
    fake_docker: FakeDocker, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def no_docker(argv: list[str], **_: object) -> None:
        raise FileNotFoundError("docker is not on PATH")

    monkeypatch.setattr(local_sandbox, "spawn_process", no_docker)

    result = await DockerConnectorRunner().run(_request())

    assert (result.outcome, result.stderr) == (
        RunOutcome.RUNNER_UNAVAILABLE,
        "local docker is unavailable: docker is not on PATH",
    )


# A registry's name can resolve to the LAN or the cloud's metadata address: never dialed.
_REGISTRY_RULES = EgressRules(
    ("pypi.org",), plain_http=True, denied_ranges=CONNECTOR_NON_PUBLIC_RANGES
)


async def test_a_missing_image_is_built_once_behind_the_install_proxy_with_no_secret(
    fake_docker: FakeDocker,
) -> None:
    image = connector_image((_PIP,))
    _image_missing(fake_docker, image)

    result = await DockerConnectorRunner().run(_request())

    install = _only(fake_docker.containers("install"))
    name = _name_after(install)
    assert re.fullmatch(r"gaia-connector-install-[0-9a-f]{12}", name)
    assert install.args == [
        "run",
        "--interactive",
        "--name",
        name,
        "--label",
        "gaia.connector=install",
        "--label",
        _INSTALL_EXPIRES,
        "--network",
        f"{name}-net",
        LOCAL_SANDBOX_IMAGE,
        "bash",
        "-s",
    ]
    exports = (
        f"export HTTPS_PROXY=http://{name}-proxy:3128\n"
        f"export https_proxy=http://{name}-proxy:3128\n"
        f"export HTTP_PROXY=http://{name}-proxy:3128\n"
        f"export http_proxy=http://{name}-proxy:3128\n"
        "export NO_PROXY=''\n"
        "export no_proxy=''\n"
        "export NODE_USE_ENV_PROXY=1\n"
    )
    assert install.stdin == (exports + _image_script((_PIP,))).encode()
    install_proxy = _only(fake_docker.ran("run", "--detach", "--name", f"{name}-proxy"))
    assert f"SQUID_CONF={squid_config(_REGISTRY_RULES)}" in install_proxy.args
    after_install = fake_docker.commands()[fake_docker.commands().index(install.args) + 1 :]
    assert after_install[2:5] == [
        ["cp", "-", f"{name}:/"],
        [
            "commit",
            "--change",
            "LABEL gaia.connector=image",
            "--change",
            "LABEL gaia.connector.expires=",
            "--change",
            'CMD ["python3"]',
            name,
            image,
        ],
        ["rm", "--force", name],
    ]
    call = _only(fake_docker.containers("call"))
    assert call.args[-6:] == [image, "python3", _ENTRYPOINT, "gh", "api", "user"]
    assert result.outcome is RunOutcome.OK


async def test_the_image_carries_the_entrypoint_and_node_preload_as_readable_files(
    fake_docker: FakeDocker,
) -> None:
    _image_missing(fake_docker, connector_image((_PIP,)))

    await DockerConnectorRunner().run(_request())

    copied = _only(fake_docker.ran("cp"))
    assert copied.stdin is not None
    members: dict[str, tuple[int, str]] = {}
    with tarfile.open(fileobj=io.BytesIO(copied.stdin)) as tar:
        for member in tar.getmembers():
            content = tar.extractfile(member)
            assert content is not None
            members[member.name] = (member.mode, content.read().decode())
    assert members == {
        _ENTRYPOINT.lstrip("/"): (0o644, docker_runner._ENTRYPOINT_SOURCE),
        docker_runner._NODE_PROXY_PATH.lstrip("/"): (0o644, docker_runner._NODE_PROXY_SOURCE),
    }


async def test_a_failed_install_is_reported_with_its_output_and_nothing_is_committed(
    fake_docker: FakeDocker,
) -> None:
    _image_missing(fake_docker, connector_image((_PIP,)))
    fake_docker.install_body = (
        "import sys; sys.stdin.read(); print('E: no such package'); "
        "sys.stderr.write('pip failed'); sys.exit(100)"
    )

    result = await DockerConnectorRunner().run(_request())

    assert _without_duration(result) == RunResult(
        RunOutcome.INSTALL_FAILED, 100, "E: no such package\n", "pip failed"
    )
    name = _name_after(_only(fake_docker.containers("install")))
    assert (
        fake_docker.ran("cp") == fake_docker.ran("commit") == fake_docker.containers("call") == []
    )
    assert fake_docker.commands()[-1] == ["rm", "--force", name]


async def test_the_install_container_reads_the_script_and_its_bad_bytes_read_as_replacements(
    fake_docker: FakeDocker,
) -> None:
    _image_missing(fake_docker, connector_image((_PIP,)))
    fake_docker.install_body = (
        "import sys; sys.stdout.buffer.write(sys.stdin.buffer.read() + b'\\xff'); "
        "sys.stderr.buffer.write(b'bad \\xfe'); sys.exit(1)"
    )

    result = await DockerConnectorRunner().run(_request())

    install = _only(fake_docker.containers("install"))
    assert install.stdin is not None
    assert result.stdout == install.stdin.decode() + "�"
    assert result.stderr == "bad �"
    assert result.stdout.endswith(install_script((_PIP,)) + "�")


async def test_an_install_past_its_deadline_is_killed_and_reported(
    fake_docker: FakeDocker, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(docker_runner, "CONNECTOR_INSTALL_TIMEOUT_SECONDS", 0)
    _image_missing(fake_docker, connector_image((_PIP,)))
    fake_docker.install_body = _FOREVER

    result = await DockerConnectorRunner().run(_request())

    assert _without_duration(result) == RunResult(
        RunOutcome.INSTALL_FAILED, None, "", "install did not finish within 0s"
    )
    assert fake_docker.ran("commit") == fake_docker.containers("call") == []


async def test_an_image_that_cannot_be_committed_makes_the_runner_unavailable(
    fake_docker: FakeDocker,
) -> None:
    _image_missing(fake_docker, connector_image((_PIP,)))
    fake_docker.answer("commit", rc=1, stderr="no space left\n")

    result = await DockerConnectorRunner().run(_request())

    assert (result.outcome, result.stderr) == (
        RunOutcome.RUNNER_UNAVAILABLE,
        "connector image build failed: docker commit failed: no space left",
    )
    name = _name_after(_only(fake_docker.containers("install")))
    assert fake_docker.commands()[-1] == ["rm", "--force", name]
    assert fake_docker.containers("call") == []


async def test_a_call_that_exits_nonzero_returns_its_code_and_output(
    fake_docker: FakeDocker,
) -> None:
    fake_docker.call_body = "import sys; print('out'); sys.stderr.write('err'); sys.exit(3)"

    result = await DockerConnectorRunner().run(_request())

    assert _without_duration(result) == RunResult(RunOutcome.EXIT_NONZERO, 3, "out\n", "err")


async def test_a_call_past_its_deadline_is_removed_and_times_out(fake_docker: FakeDocker) -> None:
    fake_docker.call_body = _FOREVER

    result = await DockerConnectorRunner().run(_request(timeout_seconds=0))

    name = _name_after(_only(fake_docker.containers("call")))
    assert _without_duration(result) == RunResult(
        RunOutcome.TIMEOUT, None, "", "\nthe call did not finish within 0s"
    )
    assert fake_docker.ran("rm", "-f", name) != []


@pytest.mark.parametrize("stream", ["stdout", "stderr"])
async def test_output_past_the_cap_removes_the_container_and_flags_the_result(
    fake_docker: FakeDocker, stream: str
) -> None:
    fake_docker.call_body = (
        f"import sys, time; sys.{stream}.write('y' * {CONNECTOR_RAW_OUTPUT_MAX_BYTES + 1}); "
        f"sys.{stream}.flush(); time.sleep(60)"
    )

    result = await DockerConnectorRunner().run(_request())

    name = _name_after(_only(fake_docker.containers("call")))
    assert result.output_capped
    assert len(getattr(result, stream)) == CONNECTOR_RAW_OUTPUT_MAX_BYTES
    assert result.outcome is RunOutcome.EXIT_NONZERO
    assert fake_docker.ran("rm", "-f", name) != []


async def test_a_call_whose_egress_cannot_be_built_never_runs(fake_docker: FakeDocker) -> None:
    fake_docker.answer("network", "create", "--internal", rc=1, stderr="address pools exhausted")

    result = await DockerConnectorRunner().run(_request())

    assert (result.outcome, result.stderr) == (
        RunOutcome.RUNNER_UNAVAILABLE,
        "connector egress proxy failed: docker network create failed: address pools exhausted",
    )
    assert fake_docker.containers("call") == []


async def test_a_container_docker_cannot_remove_makes_the_runner_unavailable(
    fake_docker: FakeDocker,
) -> None:
    fake_docker.call_body = _FOREVER
    fake_docker.answer("kill", rc=1, stderr="daemon gone\n")
    fake_docker.answer("rm", "-f", rc=1, stderr="daemon gone\n")

    result = await DockerConnectorRunner().run(_request(timeout_seconds=0))

    name = _name_after(_only(fake_docker.containers("call")))
    assert (result.outcome, result.stderr) == (
        RunOutcome.RUNNER_UNAVAILABLE,
        f"connector egress proxy failed: docker rm failed for {name}: daemon gone",
    )


async def test_a_timed_out_call_whose_container_is_already_gone_still_times_out(
    fake_docker: FakeDocker,
) -> None:
    fake_docker.call_body = "import time; time.sleep(0.5)"
    fake_docker.answer("rm", "-f", rc=1, stderr="Error response from daemon: No such container\n")

    result = await DockerConnectorRunner().run(_request(timeout_seconds=0))

    assert (result.outcome, result.stderr) == (
        RunOutcome.TIMEOUT,
        "\nthe call did not finish within 0s",
    )


def test_an_image_tag_names_the_hash_of_what_is_baked_in() -> None:
    tag = connector_image((_PIP,))

    assert re.fullmatch(r"gaia-connector:[0-9a-f]{12}", tag)
    assert connector_image((_PIP,)) == tag
    assert connector_image(()) != tag


@pytest.mark.parametrize(
    "baked_in",
    ["LOCAL_SANDBOX_IMAGE", "_ENTRYPOINT_SOURCE", "_NODE_PROXY_SOURCE"],
)
def test_an_edit_to_anything_baked_in_names_a_new_image(
    monkeypatch: pytest.MonkeyPatch, baked_in: str
) -> None:
    before = connector_image((_PIP,))
    monkeypatch.setattr(docker_runner, baked_in, getattr(docker_runner, baked_in) + "\n# edited")

    assert connector_image((_PIP,)) != before


_PIP_HTTPIE = InstallPackage(manager=PackageManager.PIP, name="httpie", version="3.2.4")


def test_the_image_gives_the_call_uid_a_passwd_entry_with_the_runner_home() -> None:
    uid, gid = CONNECTOR_DOCKER_USER.split(":")

    assert f"useradd --uid {uid} --gid {gid} --home-dir {SANDBOX_USER_HOME}" in _image_script(())


def test_a_different_package_set_runs_in_a_different_image() -> None:
    assert connector_image(()) != connector_image((_PIP_HTTPIE,))
    assert connector_image((_PIP_HTTPIE,)) == connector_image((_PIP_HTTPIE,))


_LOGIN_FILES = {"~/.config/gh/hosts.yml": b"oauth_token: gho_new"}


async def test_a_call_reads_back_its_capture_paths_from_its_own_container(
    fake_docker: FakeDocker, monkeypatch: pytest.MonkeyPatch
) -> None:
    capture = AsyncMock(return_value=_LOGIN_FILES)
    monkeypatch.setattr(docker_runner, "capture", capture)

    result = await DockerConnectorRunner().run(_request(capture_paths=("~/.config/gh",)))

    name = _name_after(_only(fake_docker.containers("call")))
    capture.assert_awaited_once_with(name, ("~/.config/gh",))
    assert result.captured == _LOGIN_FILES


async def test_a_call_that_asked_for_nothing_reads_nothing_back(
    fake_docker: FakeDocker, monkeypatch: pytest.MonkeyPatch
) -> None:
    capture = AsyncMock(return_value=_LOGIN_FILES)
    monkeypatch.setattr(docker_runner, "capture", capture)

    result = await DockerConnectorRunner().run(_request(capture_paths=()))

    capture.assert_not_awaited()
    assert result.captured is None


async def test_a_timed_out_call_is_stopped_then_its_login_read_back_before_it_is_removed(
    fake_docker: FakeDocker, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The CLI may have rotated its refresh token before the deadline: the old one is dead.
    seen: list[list[str]] = []

    async def capture(name: str, paths: tuple[str, ...]) -> dict[str, bytes]:
        del name, paths
        seen.extend(fake_docker.commands())
        return _LOGIN_FILES

    monkeypatch.setattr(docker_runner, "capture", capture)
    fake_docker.call_body = _FOREVER

    result = await DockerConnectorRunner().run(
        _request(timeout_seconds=0, capture_paths=("~/.config/gh",))
    )

    name = _name_after(_only(fake_docker.containers("call")))
    assert (result.outcome, result.captured) == (RunOutcome.TIMEOUT, _LOGIN_FILES)
    assert ["kill", name] in seen
    assert ["rm", "-f", name] not in seen
    assert ["rm", "-f", name] in fake_docker.commands()


async def test_a_proxy_that_cannot_be_removed_leaves_the_calls_own_result_standing(
    fake_docker: FakeDocker,
) -> None:
    # Reported as never run, the agent would make the same write again.
    fake_docker.call_body = "print('sent')"
    fake_docker.answer("rm", "--force", rc=1, stderr="daemon busy")
    fake_docker.answer("network", "rm", rc=1, stderr="has active endpoints")

    result = await DockerConnectorRunner().run(_request())

    assert (result.outcome, result.stdout) == (RunOutcome.OK, "sent\n")


_LOGIN_NAME = "gaia-connector-login-0123456789ab"
_LOGIN_REQUEST = _request(
    argv=("gh", "auth", "login"),
    call_hosts=("github.com",),
    env={"NO_BROWSER": "1"},
    files=(),
    timeout_seconds=60,
    capture_paths=("~/.config/gh",),
)


@pytest.fixture
def login_name(monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setattr(
        docker_runner,
        "uuid",
        SimpleNamespace(uuid4=lambda: SimpleNamespace(hex="0123456789abcdef")),
    )
    return _LOGIN_NAME


async def _read_all(session: Any) -> str:
    out = ""
    while (chunk := await session.read(5)) is not None:
        out += chunk
    return out


async def test_a_login_runs_its_commands_in_one_held_container_and_reads_back_its_files(
    fake_docker: FakeDocker, monkeypatch: pytest.MonkeyPatch, login_name: str
) -> None:
    fake_docker.login_body = (
        "import sys; line = sys.stdin.readline(); print('got', line.strip()); "
        "sys.stdout.flush(); sys.stderr.write('warn\\n'); sys.exit(3)"
    )
    fake_docker.answer("exec", "--env", rc=0, stdout="aside out ", stderr="aside err")
    read_back: list[tuple[str, tuple[str, ...]]] = []

    async def capture(name: str, paths: tuple[str, ...]) -> dict[str, bytes]:
        read_back.append((name, paths))
        return _LOGIN_FILES

    monkeypatch.setattr(docker_runner, "capture", capture)

    async with DockerConnectorRunner().login(_LOGIN_REQUEST) as session:
        await session.write("the-code\n")
        output = await _read_all(session)
        exit_code = session.exit_code
        aside = await session.run_aside(("gh", "auth", "status"))
        files = await session.capture(("~/.config/gh",))

    assert sorted(output.splitlines()) == ["got the-code", "warn"]
    assert (exit_code, aside, files) == (3, (0, "aside out aside err"), _LOGIN_FILES)
    assert read_back == [(login_name, ("~/.config/gh",))]
    held = _only(fake_docker.ran("run", "--detach", "--name", login_name))
    assert held.args[held.args.index("--network") + 1] == f"{login_name}-net"
    assert held.args[-3:] == [connector_image((_PIP,)), "sleep", "360"]
    # The login's containers live as long as its slot (install, timeout, runner slack), plus the sweep slack.
    login_expires = f"gaia.connector.expires={FROZEN_NOW + 240 + 60 + 60 + 60}"
    proxy_name = f"{login_name}-proxy"
    assert login_expires in held.args
    assert login_expires in _only(fake_docker.ran("run", "--detach", "--name", proxy_name)).args
    assert held.stdin is None
    # The login's files go in by exec once its container is up, the payload on stdin.
    payload = _only(fake_docker.ran("exec", "--interactive", login_name))
    assert payload.args == ["exec", "--interactive", login_name, "python3", _ENTRYPOINT, "true"]
    assert payload.stdin is not None
    assert json.loads(payload.stdin) == {"env": {"NO_BROWSER": "1"}, "files": []}
    proxy = _only(fake_docker.ran("run", "--detach", "--name", f"{login_name}-proxy"))
    assert (
        f"SQUID_CONF={squid_config(EgressRules(('github.com',), denied_ranges=NEVER_DIALED_RANGES))}"
        in proxy.args
    )
    command = _only(fake_docker.ran("exec", "--interactive", "--env"))
    assert fake_docker.spawned.index(held) < fake_docker.spawned.index(payload)
    assert fake_docker.spawned.index(payload) < fake_docker.spawned.index(command)
    assert command.args == [
        "exec",
        "--interactive",
        "--env",
        "NO_BROWSER=1",
        login_name,
        "gh",
        "auth",
        "login",
    ]
    assert _only(fake_docker.ran("exec", "--env")).args == [
        "exec",
        "--env",
        "NO_BROWSER=1",
        login_name,
        "gh",
        "auth",
        "status",
    ]
    assert fake_docker.ran("rm", "-f", login_name) != []


async def test_a_login_command_still_running_when_the_login_ends_is_killed(
    fake_docker: FakeDocker, login_name: str
) -> None:
    fake_docker.login_body = _FOREVER

    async with DockerConnectorRunner().login(_LOGIN_REQUEST) as session:
        assert await session.read(0.05) == ""

    # Killed, not left running: the process is reaped a moment after the login ends.
    assert await asyncio.wait_for(session._current.proc.wait(), 5) != 0


async def test_a_login_whose_container_never_started_is_not_ready_and_says_why(
    fake_docker: FakeDocker, login_name: str
) -> None:
    fake_docker.answer("run", "--detach", "--name", login_name, rc=1, stderr="no space\n")

    with pytest.raises(RunnerNotReadyError) as refused:
        async with DockerConnectorRunner().login(_LOGIN_REQUEST):
            pass

    assert _without_duration(refused.value.result) == RunResult(
        RunOutcome.RUNNER_UNAVAILABLE,
        None,
        "",
        "connector egress proxy failed: docker run failed: no space",
    )
    assert fake_docker.ran("exec") == []


async def test_a_login_on_a_docker_that_cannot_prepare_is_not_ready_and_says_why(
    fake_docker: FakeDocker,
) -> None:
    fake_docker.answer("image", "ls", rc=1, stderr="disk full")

    with pytest.raises(RunnerNotReadyError) as refused:
        async with DockerConnectorRunner().login(_LOGIN_REQUEST):
            pass

    assert _without_duration(refused.value.result) == RunResult(
        RunOutcome.RUNNER_UNAVAILABLE,
        None,
        "",
        "local docker is unavailable: docker image ls failed: disk full",
    )


async def test_docker_words_that_are_not_utf8_still_reach_the_login(
    fake_docker: FakeDocker, login_name: str
) -> None:
    fake_docker.answer("exec", "--env", rc=1, stdout=b"bad \xff", stderr=b"worse \xfe")
    fake_docker.answer("run", "--detach", "--name", login_name, rc=1, stderr=b"no \xffspace")

    with pytest.raises(RunnerNotReadyError) as refused:
        async with DockerConnectorRunner().login(_LOGIN_REQUEST):
            pass
    fake_docker.answer("run", "--detach", "--name", login_name, rc=0)
    async with DockerConnectorRunner().login(_LOGIN_REQUEST) as session:
        aside = await session.run_aside(("gh", "auth", "status"))

    assert refused.value.result.stderr == (
        "connector egress proxy failed: docker run failed: no �space"
    )
    assert aside == (1, "bad �worse �")


async def test_a_login_hands_over_all_of_a_long_output_before_its_exit(
    fake_docker: FakeDocker,
) -> None:
    fake_docker.login_body = "import sys; sys.stdout.write('x' * 400000); sys.stdout.flush()"

    async with DockerConnectorRunner().login(_LOGIN_REQUEST) as session:
        output = await _read_all(session)

    assert len(output) == 400000


_RETENTION_DAYS = 30


def _answer_images(fake_docker: FakeDocker, images: list[str], used: list[str]) -> None:
    fake_docker.answer("image", "ls", "--filter", stdout="\n".join(images))
    fake_docker.answer("image", "ls", "gaia-connector-used", stdout="\n".join(used))


async def test_an_image_is_removed_for_going_unused_not_for_being_old(
    fake_docker: FakeDocker,
) -> None:
    _answer_images(
        fake_docker,
        ["gaia-connector:busy", "gaia-connector:idle", "gaia-connector-used:busy-1"],
        [
            f"gaia-connector-used:busy-{_TODAY - 1}",
            f"gaia-connector-used:idle-{_TODAY - _RETENTION_DAYS - 1}",
        ],
    )

    await DockerConnectorRunner().run(_request())

    removed = [args[2] for args in fake_docker.commands() if args[:2] == ["image", "rm"]]
    assert removed == [
        f"gaia-connector-used:idle-{_TODAY - _RETENTION_DAYS - 1}",
        "gaia-connector:idle",
    ]


async def test_an_image_nobody_marked_as_used_is_removed(fake_docker: FakeDocker) -> None:
    _answer_images(fake_docker, ["gaia-connector:legacy"], [])

    await DockerConnectorRunner().run(_request())

    assert [args for args in fake_docker.commands() if args[:2] == ["image", "rm"]] == [
        ["image", "rm", "gaia-connector:legacy"]
    ]


async def test_an_image_a_running_call_holds_is_left_and_the_run_goes_on(
    fake_docker: FakeDocker,
) -> None:
    _answer_images(fake_docker, ["gaia-connector:idle"], [])
    fake_docker.answer("image", "rm", rc=1, stderr="image is being used by running container")

    result = await DockerConnectorRunner().run(_request())

    assert result.outcome is RunOutcome.OK


async def test_a_capture_docker_cannot_read_leaves_the_completed_call_standing(
    fake_docker: FakeDocker, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        docker_runner, "capture", AsyncMock(side_effect=LocalSandboxError("docker cp failed"))
    )

    result = await DockerConnectorRunner().run(_request(capture_paths=("~/.config/gh",)))

    assert (result.outcome, result.captured) == (RunOutcome.OK, None)


async def test_a_container_that_will_not_go_does_not_hide_the_calls_own_result(
    fake_docker: FakeDocker,
) -> None:
    fake_docker.answer("rm", "-f", rc=1, stderr="daemon gone\n")

    result = await DockerConnectorRunner().run(_request())

    assert result.outcome is RunOutcome.OK


def test_the_image_makes_the_calls_workdir_owned_by_the_call_uid() -> None:
    uid, gid = CONNECTOR_DOCKER_USER.split(":")

    assert f"install -d --owner {uid} --group {gid} {CONNECTOR_CALL_WORKDIR}" in _image_script(())


async def test_the_image_sweep_lists_only_images_carrying_the_connector_label(
    fake_docker: FakeDocker,
) -> None:
    _answer_images(fake_docker, [], [])

    await DockerConnectorRunner().run(_request())

    (listing,) = fake_docker.ran("image", "ls", "--filter")
    assert listing.args[:4] == ["image", "ls", "--filter", "label=gaia.connector=image"]


async def test_an_image_used_on_any_recent_day_is_kept_whatever_order_the_tags_list_in(
    fake_docker: FakeDocker,
) -> None:
    _answer_images(
        fake_docker,
        ["gaia-connector:busy"],
        [f"gaia-connector-used:busy-{_TODAY - 1}", f"gaia-connector-used:busy-{_TODAY - 90}"],
    )

    await DockerConnectorRunner().run(_request())

    assert [args for args in fake_docker.commands() if args[:2] == ["image", "rm"]] == []


async def test_an_image_last_used_on_the_last_day_of_the_window_is_kept_and_a_day_later_goes(
    fake_docker: FakeDocker,
) -> None:
    _answer_images(
        fake_docker,
        ["gaia-connector:edge", "gaia-connector:past"],
        [
            f"gaia-connector-used:edge-{_TODAY - _RETENTION_DAYS}",
            f"gaia-connector-used:past-{_TODAY - _RETENTION_DAYS - 1}",
        ],
    )

    await DockerConnectorRunner().run(_request())

    removed = [args[2] for args in fake_docker.commands() if args[:2] == ["image", "rm"]]
    assert "gaia-connector:past" in removed
    assert "gaia-connector:edge" not in removed


async def test_an_image_whose_digest_has_a_dash_is_read_back_whole_from_its_use_tag(
    fake_docker: FakeDocker,
) -> None:
    _answer_images(
        fake_docker, ["gaia-connector:ab-cd"], [f"gaia-connector-used:ab-cd-{_TODAY - 1}"]
    )

    await DockerConnectorRunner().run(_request())

    assert [args for args in fake_docker.commands() if args[:2] == ["image", "rm"]] == []


async def test_an_image_docker_will_not_remove_is_logged_and_one_it_removes_is_not(
    fake_docker: FakeDocker, monkeypatch: pytest.MonkeyPatch
) -> None:
    log = MagicMock()
    monkeypatch.setattr(docker_runner, "log", log)
    _answer_images(fake_docker, ["gaia-connector:held"], [])
    fake_docker.answer("image", "rm", rc=1, stderr="image is being used\n")

    await DockerConnectorRunner().run(_request())

    log.warning.assert_called_once()
    assert log.warning.call_args.kwargs == {
        "image": "gaia-connector:held",
        "error": "image is being used",
    }


async def test_an_image_docker_removes_leaves_no_warning(
    fake_docker: FakeDocker, monkeypatch: pytest.MonkeyPatch
) -> None:
    log = MagicMock()
    monkeypatch.setattr(docker_runner, "log", log)
    _answer_images(fake_docker, ["gaia-connector:idle"], [])

    await DockerConnectorRunner().run(_request())

    log.warning.assert_not_called()


async def test_a_call_trusts_the_provider_simulators_ca_only_when_a_dev_stack_names_one(
    fake_docker: FakeDocker, monkeypatch: pytest.MonkeyPatch
) -> None:
    await DockerConnectorRunner().run(_request())
    monkeypatch.setattr(settings, "CONNECTOR_SIM_CA_PATH", "/tmp/provider-sim/ca.pem")
    await DockerConnectorRunner().run(_request())

    plain, trusting = fake_docker.containers("call")
    assert "--volume" not in plain.args
    mount = "/etc/gaia-provider-sim-ca.pem"
    trust = [
        "--volume",
        f"/tmp/provider-sim/ca.pem:{mount}:ro",
        *[
            arg
            for name in (
                "SSL_CERT_FILE",
                "NODE_EXTRA_CA_CERTS",
                "REQUESTS_CA_BUNDLE",
                "CURL_CA_BUNDLE",
            )
            for arg in ("--env", f"{name}={mount}")
        ],
    ]
    start = trusting.args.index("--volume")
    assert trusting.args[start : start + len(trust)] == trust


_GLAB = InstallPackage(
    manager=PackageManager.SCRIPT, name="glab", version="1.46.1", commands=["bash get-glab.sh"]
)


def _proxy_config(spawn: Spawned) -> str:
    return next(arg for arg in spawn.args if arg.startswith("SQUID_CONF=")).removeprefix(
        "SQUID_CONF="
    )


async def test_a_script_install_builds_behind_a_proxy_open_to_public_hosts_with_no_secret(
    fake_docker: FakeDocker,
) -> None:
    image = connector_image((_GLAB,))
    _image_missing(fake_docker, image)

    result = await DockerConnectorRunner().run(
        _request(install=(_GLAB,), install_hosts=(), install_open=True)
    )

    install = _only(fake_docker.containers("install"))
    proxy = _only(fake_docker.ran("run", "--detach", "--name", f"{_name_after(install)}-proxy"))
    assert result.outcome is RunOutcome.OK
    assert _proxy_config(proxy) == squid_config(
        EgressRules((), plain_http=True, any_host=True, denied_ranges=CONNECTOR_NON_PUBLIC_RANGES)
    )
    assert install.stdin is not None and b"bash get-glab.sh" in install.stdin
    assert _SECRET.encode() not in install.stdin and _SECRET not in repr(install.args)


async def test_a_script_changes_the_image_a_call_runs_in() -> None:
    other = _GLAB.model_copy(update={"commands": ["bash get-glab.sh --edge"]})

    assert connector_image((_GLAB,)) != connector_image((other,))
    assert connector_image((_GLAB,)) == connector_image((_GLAB.model_copy(),))


@pytest.mark.parametrize(
    ("env", "denied"),
    [
        (DeploymentKind.PRODUCTION, CONNECTOR_NON_PUBLIC_RANGES),
        (DeploymentKind.SELFHOST, NEVER_DIALED_RANGES),
    ],
)
async def test_a_calls_hosts_catalog_and_users_alike_are_dialled_only_at_the_deployments_addresses(
    fake_docker: FakeDocker,
    monkeypatch: pytest.MonkeyPatch,
    env: DeploymentKind,
    denied: tuple[str, ...],
) -> None:
    monkeypatch.setattr(settings, "ENV", env.value)
    hosts = ("gitlab.com", "gitlab.mycompany.com")

    await DockerConnectorRunner().run(_request(call_hosts=hosts))

    call = _only(fake_docker.containers("call"))
    proxy = _only(fake_docker.ran("run", "--detach", "--name", f"{_name_after(call)}-proxy"))
    assert _proxy_config(proxy) == squid_config(EgressRules(hosts, denied_ranges=denied))


async def test_a_long_call_keeps_its_container_and_proxy_for_the_time_it_asked(
    fake_docker: FakeDocker,
) -> None:
    await DockerConnectorRunner().run(_request(timeout_seconds=900))

    expires = f"gaia.connector.expires={FROZEN_NOW + 240 + 900 + 60 + 60}"
    call = _only(fake_docker.containers("call"))
    proxy = _only(fake_docker.ran("run", "--detach", "--name", f"{_name_after(call)}-proxy"))
    assert expires in call.args and expires in proxy.args


async def test_a_code_command_that_never_ends_is_stopped_and_has_no_exit_code(
    fake_docker: FakeDocker, login_name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with DockerConnectorRunner().login(_LOGIN_REQUEST) as session:
        monkeypatch.setattr(docker_runner, "CLI_LOGIN_ASIDE_TIMEOUT_SECONDS", 0)
        exit_code, _ = await session.run_aside(("gh", "auth", "status"))

    assert exit_code is None
