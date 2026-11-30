"""The E2B runner's phase order against a recorded sandbox: no secret before egress narrows, always killed."""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from e2b import AsyncSandbox, CommandExitException, CommandResult, SandboxException
import pytest

from app.constants.connectors import (
    CONNECTOR_INSTALL_SCRIPT_PATH,
    CONNECTOR_RAW_OUTPUT_MAX_BYTES,
    CONNECTOR_SANDBOX_LIFETIME_SECONDS,
)
from app.constants.sandbox import SANDBOX_USER_HOME
from app.models.connector_models import InstallPackage, PackageManager
from app.services.connectors import e2b_runner
from app.services.connectors.e2b_runner import E2BConnectorRunner
from app.services.connectors.install import install_script
from app.services.connectors.rest_helper import REST_HELPER_PATH, REST_HELPER_SOURCE
from app.services.connectors.runner import (
    CONNECTOR_CALL_WORKDIR,
    RunnerFile,
    RunOutcome,
    RunRequest,
)
from app.services.sandbox.lifecycle import E2BAccess

_DOMAIN = "e2b.self-hosted.example"
_SECRET = "ghp_secretvalue123"  # pragma: allowlist secret
_PIP = InstallPackage(manager=PackageManager.PIP, name="httpie", version="3.2.4")


@dataclass
class _Script:
    """What the fake sandbox's commands do, in run order."""

    exit_codes: list[int] = field(default_factory=list)
    stdout_chunks: list[str] = field(default_factory=list)
    stderr_chunks: list[str] = field(default_factory=list)
    hang: bool = False
    hang_on: str | None = None


class _Handle:
    def __init__(self, exit_code: int, hang: bool, events: list[tuple[str, Any]]) -> None:
        self._exit_code = exit_code
        self._done = asyncio.Event()
        self._events = events
        if not hang:
            self._done.set()

    async def wait(self) -> CommandResult:
        await self._done.wait()
        if self._exit_code != 0:
            raise CommandExitException(
                stderr="boom", stdout="", exit_code=self._exit_code, error=None
            )
        return CommandResult(stderr="", stdout="", exit_code=0, error=None)

    async def kill(self) -> bool:
        self._events.append(("kill_command", None))
        self._exit_code = -1
        self._done.set()
        return True


class _Sandbox:
    def __init__(self, script: _Script, events: list[tuple[str, Any]]) -> None:
        self._script = script
        self.events = events
        self.commands = self
        self.files = self

    async def run(self, cmd: str, **kwargs: Any) -> _Handle:
        on_stdout: Callable[[str], None] = kwargs.pop("on_stdout")
        on_stderr: Callable[[str], None] = kwargs.pop("on_stderr")
        self.events.append(("run", {"cmd": cmd, **kwargs}))
        exit_code = self._script.exit_codes.pop(0)
        hang = (self._script.hang and not self._script.exit_codes) or (
            self._script.hang_on is not None and self._script.hang_on in cmd
        )
        for chunk in self._script.stdout_chunks:
            on_stdout(chunk)
        for chunk in self._script.stderr_chunks:
            on_stderr(chunk)
        return _Handle(exit_code, hang, self.events)

    async def make_dir(self, path: str, user: str) -> bool:
        self.events.append(("make_dir", {"path": path, "user": user}))
        return True

    async def write(self, path: str, data: str, user: str) -> None:
        self.events.append(("write", {"path": path, "data": data, "user": user}))

    async def update_network(self, network: dict[str, list[str]]) -> None:
        self.events.append(("update_network", network))

    async def write_files(self, files: list[dict[str, str]], user: str) -> None:
        self.events.append(
            (
                "write_files",
                {
                    "paths": [f["path"] for f in files],
                    "data": [f["data"] for f in files],
                    "user": user,
                },
            )
        )

    async def kill(self) -> None:
        self.events.append(("kill", None))


@pytest.fixture
def events() -> list[tuple[str, Any]]:
    return []


def _patch(
    monkeypatch: pytest.MonkeyPatch,
    events: list[tuple[str, Any]],
    script: _Script,
    api_key: str | None = "e2b_test",  # pragma: allowlist secret
    create_error: Exception | None = None,
) -> None:
    async def resolve() -> E2BAccess | None:
        return E2BAccess(api_key, _DOMAIN) if api_key else None

    async def create(**kwargs: Any) -> _Sandbox:
        events.append(("create", kwargs))
        if create_error is not None:
            raise create_error
        return _Sandbox(script, events)

    monkeypatch.setattr(e2b_runner, "resolved_e2b_access", resolve)
    monkeypatch.setattr(AsyncSandbox, "create", create)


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


async def test_the_secret_arrives_only_after_egress_narrows_to_the_call_hosts(
    monkeypatch: pytest.MonkeyPatch, events: list[tuple[str, Any]]
) -> None:
    _patch(monkeypatch, events, _Script(exit_codes=[0, 0, 0], stdout_chunks=["ok"]))

    result = await E2BConnectorRunner().run(_request())

    assert result.outcome is RunOutcome.OK
    names = [name for name, _ in events]
    assert names == [
        "create",
        "make_dir",
        "write",
        "run",
        "update_network",
        "write_files",
        "run",
        "run",
        "kill",
    ]
    create, install = events[0][1], events[3][1]
    assert create["network"]["allow_out"] == ["api.github.com", "pypi.org"]
    assert (install["user"], install["envs"]) == ("root", {})
    assert _SECRET not in repr(events[:5])
    assert events[4][1] == {"allow_out": ["api.github.com"], "deny_out": ["0.0.0.0/0"]}
    assert REST_HELPER_PATH in events[5][1]["paths"]
    call = events[7][1]
    assert call["cmd"] == "gh api user < /dev/null"
    assert (call["user"], call["envs"]) == ("user", {"GH_TOKEN": _SECRET})


async def test_credential_files_are_made_owner_only_before_the_call(
    monkeypatch: pytest.MonkeyPatch, events: list[tuple[str, Any]]
) -> None:
    _patch(monkeypatch, events, _Script(exit_codes=[0, 0, 0]))

    await E2BConnectorRunner().run(_request())

    names = [name for name, _ in events]
    chmod = events[names.index("write_files") + 1][1]
    assert chmod["cmd"] == f"chmod 600 {SANDBOX_USER_HOME}/.config/gh/hosts.yml"
    assert chmod["user"] == "user"
    assert events[names.index("write_files") + 2][1]["cmd"] == "gh api user < /dev/null"


async def test_a_chmod_that_never_finishes_is_killed_at_its_deadline(
    monkeypatch: pytest.MonkeyPatch, events: list[tuple[str, Any]]
) -> None:
    monkeypatch.setattr(e2b_runner, "_CHMOD_TIMEOUT_SECONDS", 0.05)
    _patch(monkeypatch, events, _Script(exit_codes=[0, 0], hang_on="chmod"))

    result = await asyncio.wait_for(E2BConnectorRunner().run(_request()), timeout=5)

    assert result.outcome is RunOutcome.RUNNER_UNAVAILABLE
    assert ("kill_command", None) in events


async def test_a_chmod_that_fails_names_why_the_credential_files_could_not_be_made_private(
    monkeypatch: pytest.MonkeyPatch, events: list[tuple[str, Any]]
) -> None:
    _patch(monkeypatch, events, _Script(exit_codes=[0, 1], stderr_chunks=["chmod: denied"]))

    result = await E2BConnectorRunner().run(_request())

    assert result.outcome is RunOutcome.RUNNER_UNAVAILABLE
    assert "could not make the call's credential files private: chmod: denied" in result.stderr


async def test_a_call_with_no_files_runs_no_chmod(
    monkeypatch: pytest.MonkeyPatch, events: list[tuple[str, Any]]
) -> None:
    _patch(monkeypatch, events, _Script(exit_codes=[0, 0]))

    await E2BConnectorRunner().run(_request(files=()))

    assert [name for name, _ in events].count("run") == 2


async def test_a_failed_install_never_writes_the_secret_or_runs_the_call(
    monkeypatch: pytest.MonkeyPatch, events: list[tuple[str, Any]]
) -> None:
    _patch(monkeypatch, events, _Script(exit_codes=[1]))

    result = await E2BConnectorRunner().run(_request())

    assert (result.outcome, result.exit_code) == (RunOutcome.INSTALL_FAILED, 1)
    assert [name for name, _ in events] == ["create", "make_dir", "write", "run", "kill"]
    assert _SECRET not in repr(events)


async def test_the_sandbox_is_created_against_the_resolved_e2b_domain(
    monkeypatch: pytest.MonkeyPatch, events: list[tuple[str, Any]]
) -> None:
    _patch(monkeypatch, events, _Script(exit_codes=[0, 0, 0]))

    await E2BConnectorRunner().run(_request())

    create = events[0][1]
    assert (create["api_key"], create["domain"]) == ("e2b_test", _DOMAIN)


async def test_no_e2b_key_is_runner_unavailable_without_creating_a_sandbox(
    monkeypatch: pytest.MonkeyPatch, events: list[tuple[str, Any]]
) -> None:
    _patch(monkeypatch, events, _Script(), api_key=None)

    result = await E2BConnectorRunner().run(_request())

    assert result.outcome is RunOutcome.RUNNER_UNAVAILABLE
    assert events == []


async def test_a_create_failure_is_runner_unavailable(
    monkeypatch: pytest.MonkeyPatch, events: list[tuple[str, Any]]
) -> None:
    _patch(monkeypatch, events, _Script(), create_error=SandboxException("quota"))

    result = await E2BConnectorRunner().run(_request())

    assert result.outcome is RunOutcome.RUNNER_UNAVAILABLE
    assert "quota" in result.stderr


async def test_output_past_the_cap_kills_the_command_and_flags_it(
    monkeypatch: pytest.MonkeyPatch, events: list[tuple[str, Any]]
) -> None:
    chunk = "y" * (CONNECTOR_RAW_OUTPUT_MAX_BYTES // 2)
    _patch(monkeypatch, events, _Script(exit_codes=[0, 0], stdout_chunks=[chunk] * 3, hang=True))

    result = await E2BConnectorRunner().run(_request(install=()))

    assert result.output_capped
    assert len(result.stdout) == CONNECTOR_RAW_OUTPUT_MAX_BYTES
    assert ("kill_command", None) in events
    assert result.outcome is RunOutcome.EXIT_NONZERO


async def test_a_call_past_its_deadline_is_killed_and_times_out(
    monkeypatch: pytest.MonkeyPatch, events: list[tuple[str, Any]]
) -> None:
    _patch(monkeypatch, events, _Script(exit_codes=[0, 0], hang=True))

    result = await E2BConnectorRunner().run(_request(install=(), timeout_seconds=0))

    assert (result.outcome, result.exit_code) == (RunOutcome.TIMEOUT, None)
    assert [name for name, _ in events][-2:] == ["kill_command", "kill"]


async def test_a_sandbox_that_fails_mid_call_is_runner_unavailable_and_still_killed(
    monkeypatch: pytest.MonkeyPatch, events: list[tuple[str, Any]]
) -> None:
    _patch(monkeypatch, events, _Script(exit_codes=[0]))

    async def broken(*_: Any, **__: Any) -> None:
        raise SandboxException("envd went away")

    monkeypatch.setattr(_Sandbox, "write_files", broken)

    result = await E2BConnectorRunner().run(_request(install=()))

    assert result.outcome is RunOutcome.RUNNER_UNAVAILABLE
    assert "envd went away" in result.stderr
    assert events[-1] == ("kill", None)


async def test_e2b_receives_exactly_the_sandbox_commands_and_files_of_a_call(
    monkeypatch: pytest.MonkeyPatch, events: list[tuple[str, Any]]
) -> None:
    _patch(monkeypatch, events, _Script(exit_codes=[0, 0, 0], stderr_chunks=["warn"]))

    result = await E2BConnectorRunner().run(_request())

    assert events[0] == (
        "create",
        {
            "template": "base",
            "timeout": CONNECTOR_SANDBOX_LIFETIME_SECONDS,
            "api_key": "e2b_test",  # pragma: allowlist secret
            "domain": _DOMAIN,
            "metadata": {"purpose": "connector"},
            "network": {"allow_out": ["api.github.com", "pypi.org"], "deny_out": ["0.0.0.0/0"]},
        },
    )
    install, call = events[3][1], events[7][1]
    assert install == {
        "cmd": f"bash {CONNECTOR_INSTALL_SCRIPT_PATH}",
        "envs": {},
        "user": "root",
        "background": True,
        "cwd": CONNECTOR_CALL_WORKDIR,
        "timeout": 0,
    }
    assert (call["background"], call["timeout"]) == (True, 0)
    assert events[1] == ("make_dir", {"path": CONNECTOR_CALL_WORKDIR, "user": "user"})
    assert events[2] == (
        "write",
        {
            "path": CONNECTOR_INSTALL_SCRIPT_PATH,
            "data": install_script((_PIP,)),
            "user": "root",
        },
    )
    assert call["cwd"] == CONNECTOR_CALL_WORKDIR
    assert events[5][1] == {
        "paths": [f"{SANDBOX_USER_HOME}/.config/gh/hosts.yml", REST_HELPER_PATH],
        "data": [f"token: {_SECRET}".encode(), REST_HELPER_SOURCE.encode()],
        "user": "user",
    }
    assert (result.exit_code, result.stderr) == (0, "warn")


async def test_no_e2b_key_tells_the_caller_why(
    monkeypatch: pytest.MonkeyPatch, events: list[tuple[str, Any]]
) -> None:
    _patch(monkeypatch, events, _Script(), api_key="")

    result = await E2BConnectorRunner().run(_request())

    assert (result.exit_code, result.stderr) == (None, "no E2B API key is configured")


async def test_an_install_past_its_deadline_is_killed_and_never_runs_the_call(
    monkeypatch: pytest.MonkeyPatch, events: list[tuple[str, Any]]
) -> None:
    monkeypatch.setattr(e2b_runner, "CONNECTOR_INSTALL_TIMEOUT_SECONDS", 0)
    _patch(monkeypatch, events, _Script(exit_codes=[0], hang=True))

    result = await E2BConnectorRunner().run(_request())

    assert (result.outcome, result.exit_code) == (RunOutcome.INSTALL_FAILED, None)
    assert result.stderr == "install did not finish within 0s"
    assert [name for name, _ in events] == [
        "create",
        "make_dir",
        "write",
        "run",
        "kill_command",
        "kill",
    ]


async def test_a_timed_out_call_says_so_after_its_own_stderr(
    monkeypatch: pytest.MonkeyPatch, events: list[tuple[str, Any]]
) -> None:
    _patch(monkeypatch, events, _Script(exit_codes=[0, 0], stderr_chunks=["partial"], hang=True))

    result = await E2BConnectorRunner().run(_request(install=(), timeout_seconds=0))

    assert result.stderr == "partial\nthe call did not finish within 0s"


async def test_stderr_past_the_cap_kills_the_command_too(
    monkeypatch: pytest.MonkeyPatch, events: list[tuple[str, Any]]
) -> None:
    chunk = "e" * (CONNECTOR_RAW_OUTPUT_MAX_BYTES // 2)
    _patch(monkeypatch, events, _Script(exit_codes=[0, 0], stderr_chunks=[chunk] * 3, hang=True))

    result = await E2BConnectorRunner().run(_request(install=()))

    assert (result.output_capped, len(result.stderr)) == (True, CONNECTOR_RAW_OUTPUT_MAX_BYTES)
    assert ("kill_command", None) in events


_LOGIN_FILES = {"~/.config/gh/hosts.yml": b"oauth_token: gho_new"}


@pytest.mark.parametrize(
    ("capture_paths", "captured"), [(("~/.config/gh",), _LOGIN_FILES), ((), None)]
)
async def test_a_call_reads_back_only_the_capture_paths_it_asked_for(
    monkeypatch: pytest.MonkeyPatch,
    events: list[tuple[str, Any]],
    capture_paths: tuple[str, ...],
    captured: dict[str, bytes] | None,
) -> None:
    _patch(monkeypatch, events, _Script(exit_codes=[0, 0, 0]))
    read_back: list[tuple[object, tuple[str, ...]]] = []

    async def capture(sandbox: object, paths: tuple[str, ...]) -> dict[str, bytes]:
        read_back.append((sandbox, paths))
        return _LOGIN_FILES

    monkeypatch.setattr(e2b_runner, "capture", capture)

    result = await E2BConnectorRunner().run(_request(capture_paths=capture_paths))

    assert result.captured == captured
    assert [paths for _, paths in read_back] == ([capture_paths] if capture_paths else [])
    assert all(isinstance(sandbox, _Sandbox) for sandbox, _ in read_back)


async def test_a_capture_the_sandbox_refuses_leaves_the_completed_call_result_standing(
    monkeypatch: pytest.MonkeyPatch, events: list[tuple[str, Any]]
) -> None:
    _patch(monkeypatch, events, _Script(exit_codes=[0, 0, 0]))

    async def capture(sandbox: object, paths: tuple[str, ...]) -> dict[str, bytes]:
        raise SandboxException("sandbox went away")

    monkeypatch.setattr(e2b_runner, "capture", capture)

    result = await E2BConnectorRunner().run(_request(capture_paths=("~/.config/gh",)))

    assert (result.outcome, result.captured) == (RunOutcome.OK, None)
