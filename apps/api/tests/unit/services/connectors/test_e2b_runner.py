"""The E2B runner's phase order against a recorded sandbox: the install never shares the call's sandbox."""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
import json
from typing import Any

from e2b import (
    AsyncSandbox,
    AuthenticationException,
    CommandExitException,
    CommandResult,
    SandboxException,
)
import pytest

from app.config.settings import settings
from app.constants.connectors import (
    CONNECTOR_INSTALL_CACHE_KEY,
    CONNECTOR_INSTALL_SCRIPT_PATH,
    CONNECTOR_INSTALL_TIMEOUT_SECONDS,
    CONNECTOR_RAW_OUTPUT_MAX_BYTES,
    CONNECTOR_RUNNER_SLACK_SECONDS,
)
from app.constants.sandbox import SANDBOX_USER_HOME
from app.db.redis import redis_cache
from app.models.connector_packages import (
    InstallPackage,
    PackageManager,
)
from app.services.connectors import e2b_runner, install_cache
from app.services.connectors.e2b_runner import E2BConnectorRunner, stray_reaper
from app.services.connectors.install import install_script
from app.services.connectors.rest_helper import REST_HELPER_PATH, REST_HELPER_SOURCE
from app.services.connectors.runner import (
    CONNECTOR_CALL_WORKDIR,
    RunnerFile,
    RunOutcome,
    RunRequest,
)
from app.services.sandbox.lifecycle import E2BAccess
from shared.py.wide_events import log

_DOMAIN = "e2b.self-hosted.example"
_SECRET = "ghp_secretvalue123"  # pragma: allowlist secret
_PIP = InstallPackage(manager=PackageManager.PIP, name="httpie", version="3.2.4")
_NARROWED = {"allow_out": ["api.github.com"], "deny_out": ["0.0.0.0/0"]}
_LIST = e2b_runner._LIST_PROCESSES
_BASELINE = "1 2 323"

pytestmark = pytest.mark.usefixtures("fake_redis")


@dataclass
class _Script:
    """What the fake sandbox's commands do, in run order; the process listing prints _BASELINE."""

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
        for chunk in [_BASELINE] if cmd == _LIST else self._script.stdout_chunks:
            on_stdout(chunk)
        for chunk in self._script.stderr_chunks:
            on_stderr(chunk)
        return _Handle(exit_code, hang, self.events)

    async def make_dir(self, path: str, user: str) -> bool:
        self.events.append(("make_dir", {"path": path, "user": user}))
        return True

    async def write(self, path: str, data: str, user: str) -> None:
        self.events.append(("write", {"path": path, "data": data, "user": user}))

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


def _names(events: list[tuple[str, Any]]) -> list[str]:
    return [name for name, _ in events]


def _creates(events: list[tuple[str, Any]]) -> list[dict[str, Any]]:
    return [kwargs for name, kwargs in events if name == "create"]


def _commands(events: list[tuple[str, Any]]) -> list[str]:
    return [kwargs["cmd"] for name, kwargs in events if name == "run"]


# An install whose steps all had markers already: the call starts from the template, fresh.
_INSTALL_THAT_RAN_NOTHING = [
    "create",
    "make_dir",
    "run",
    "write",
    "run",
    "kill",
    "create",
    "make_dir",
    "write_files",
    "run",
    "run",
    "kill",
]


async def test_the_secret_only_reaches_a_fresh_sandbox_narrowed_to_the_call_hosts(
    monkeypatch: pytest.MonkeyPatch, events: list[tuple[str, Any]]
) -> None:
    _patch(monkeypatch, events, _Script(exit_codes=[0, 0, 0, 0], stdout_chunks=["ok"]))

    result = await E2BConnectorRunner().run(_request())

    assert result.outcome is RunOutcome.OK
    assert _names(events) == _INSTALL_THAT_RAN_NOTHING
    install_sandbox, call_sandbox = _creates(events)
    assert install_sandbox["network"]["allow_out"] == ["api.github.com", "pypi.org"]
    assert call_sandbox["network"] == _NARROWED
    install = events[4][1]
    assert (install["user"], install["envs"]) == ("root", {})
    assert _SECRET not in repr(events[:7])
    assert REST_HELPER_PATH in events[8][1]["paths"]
    call = events[10][1]
    assert call["cmd"] == "gh api user < /dev/null"
    assert (call["user"], call["envs"]) == ("user", {"GH_TOKEN": _SECRET})


async def test_credential_files_are_made_owner_only_before_the_call(
    monkeypatch: pytest.MonkeyPatch, events: list[tuple[str, Any]]
) -> None:
    _patch(monkeypatch, events, _Script(exit_codes=[0, 0, 0, 0]))

    await E2BConnectorRunner().run(_request())

    names = _names(events)
    chmod = events[names.index("write_files") + 1][1]
    assert chmod["cmd"] == f"chmod 600 {SANDBOX_USER_HOME}/.config/gh/hosts.yml"
    assert chmod["user"] == "user"
    assert events[names.index("write_files") + 2][1]["cmd"] == "gh api user < /dev/null"


async def test_a_chmod_that_never_finishes_is_killed_at_its_deadline(
    monkeypatch: pytest.MonkeyPatch, events: list[tuple[str, Any]]
) -> None:
    monkeypatch.setattr(e2b_runner, "_CHMOD_TIMEOUT_SECONDS", 0.05)
    _patch(monkeypatch, events, _Script(exit_codes=[0, 0, 0], hang_on="chmod"))

    result = await asyncio.wait_for(E2BConnectorRunner().run(_request()), timeout=5)

    assert result.outcome is RunOutcome.RUNNER_UNAVAILABLE
    assert ("kill_command", None) in events


async def test_a_chmod_that_fails_names_why_the_credential_files_could_not_be_made_private(
    monkeypatch: pytest.MonkeyPatch, events: list[tuple[str, Any]]
) -> None:
    _patch(monkeypatch, events, _Script(exit_codes=[0, 0, 1], stderr_chunks=["chmod: denied"]))

    result = await E2BConnectorRunner().run(_request())

    assert result.outcome is RunOutcome.RUNNER_UNAVAILABLE
    assert "could not make the call's credential files private: chmod: denied" in result.stderr


async def test_a_call_with_no_files_runs_no_chmod(
    monkeypatch: pytest.MonkeyPatch, events: list[tuple[str, Any]]
) -> None:
    _patch(monkeypatch, events, _Script(exit_codes=[0, 0, 0]))

    await E2BConnectorRunner().run(_request(files=()))

    assert _commands(events) == [
        _LIST,
        f"bash {CONNECTOR_INSTALL_SCRIPT_PATH}",
        "gh api user < /dev/null",
    ]


async def test_a_failed_install_never_writes_the_secret_or_runs_the_call(
    monkeypatch: pytest.MonkeyPatch, events: list[tuple[str, Any]]
) -> None:
    _patch(monkeypatch, events, _Script(exit_codes=[0, 1]))

    result = await E2BConnectorRunner().run(_request())

    assert (result.outcome, result.exit_code) == (RunOutcome.INSTALL_FAILED, 1)
    assert _names(events) == ["create", "make_dir", "run", "write", "run", "kill"]
    assert _SECRET not in repr(events)


async def test_a_sandbox_whose_processes_cannot_be_listed_never_installs(
    monkeypatch: pytest.MonkeyPatch, events: list[tuple[str, Any]]
) -> None:
    _patch(monkeypatch, events, _Script(exit_codes=[1], stderr_chunks=["no /proc"]))

    result = await E2BConnectorRunner().run(_request())

    assert result.outcome is RunOutcome.RUNNER_UNAVAILABLE
    assert "could not list the sandbox's processes: no /proc" in result.stderr
    assert _commands(events) == [_LIST]
    assert events[-1] == ("kill", None)


async def test_the_sandboxes_are_created_against_the_resolved_e2b_domain(
    monkeypatch: pytest.MonkeyPatch, events: list[tuple[str, Any]]
) -> None:
    _patch(monkeypatch, events, _Script(exit_codes=[0, 0, 0, 0]))

    await E2BConnectorRunner().run(_request())

    assert [(c["api_key"], c["domain"]) for c in _creates(events)] == [("e2b_test", _DOMAIN)] * 2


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
    assert result.stderr == "E2B sandbox setup failed: quota"


async def test_a_call_with_no_install_runs_in_one_sandbox_narrowed_from_creation(
    monkeypatch: pytest.MonkeyPatch, events: list[tuple[str, Any]]
) -> None:
    _patch(monkeypatch, events, _Script(exit_codes=[0, 0]))

    result = await E2BConnectorRunner().run(_request(install=()))

    assert result.outcome is RunOutcome.OK
    assert _names(events) == ["create", "make_dir", "write_files", "run", "run", "kill"]
    assert _creates(events)[0]["network"] == _NARROWED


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
    assert _names(events)[-2:] == ["kill_command", "kill"]


async def test_a_sandbox_that_fails_mid_call_is_runner_unavailable_and_still_killed(
    monkeypatch: pytest.MonkeyPatch, events: list[tuple[str, Any]]
) -> None:
    _patch(monkeypatch, events, _Script(exit_codes=[0]))

    async def broken(*_: Any, **__: Any) -> None:
        raise SandboxException("envd went away")

    monkeypatch.setattr(_Sandbox, "write_files", broken)

    result = await E2BConnectorRunner().run(_request(install=()))

    assert result.outcome is RunOutcome.RUNNER_UNAVAILABLE
    assert result.stderr == "E2B sandbox failed mid-run: envd went away"
    assert events[-1] == ("kill", None)


async def test_e2b_receives_exactly_the_sandbox_commands_and_files_of_a_call(
    monkeypatch: pytest.MonkeyPatch, events: list[tuple[str, Any]]
) -> None:
    _patch(monkeypatch, events, _Script(exit_codes=[0, 0, 0, 0], stderr_chunks=["warn"]))

    result = await E2BConnectorRunner().run(_request())

    lifetime = CONNECTOR_INSTALL_TIMEOUT_SECONDS + 30 + CONNECTOR_RUNNER_SLACK_SECONDS
    base = {
        "template": settings.E2B_CONNECTOR_TEMPLATE,
        "timeout": lifetime,
        "api_key": "e2b_test",  # pragma: allowlist secret
        "domain": _DOMAIN,
        "metadata": {"purpose": "connector"},
    }
    assert _creates(events) == [
        {
            **base,
            "network": {"allow_out": ["api.github.com", "pypi.org"], "deny_out": ["0.0.0.0/0"]},
        },
        {**base, "network": _NARROWED},
    ]
    listing, install, call = events[2][1], events[4][1], events[10][1]
    assert listing == {
        "cmd": _LIST,
        "envs": {},
        "user": "root",
        "background": True,
        "cwd": CONNECTOR_CALL_WORKDIR,
        "timeout": 0,
    }
    assert install == {**listing, "cmd": f"bash {CONNECTOR_INSTALL_SCRIPT_PATH}"}
    assert (call["background"], call["timeout"], call["cwd"]) == (True, 0, CONNECTOR_CALL_WORKDIR)
    workdir = ("make_dir", {"path": CONNECTOR_CALL_WORKDIR, "user": "user"})
    assert (events[1], events[7]) == (workdir, workdir)
    assert events[3] == (
        "write",
        {
            "path": CONNECTOR_INSTALL_SCRIPT_PATH,
            "data": install_script((_PIP,)),
            "user": "root",
        },
    )
    assert events[8][1] == {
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
    _patch(monkeypatch, events, _Script(exit_codes=[0, 0], hang=True))

    result = await E2BConnectorRunner().run(_request())

    assert (result.outcome, result.exit_code) == (RunOutcome.INSTALL_FAILED, None)
    assert result.stderr == "install did not finish within 0s"
    assert _names(events) == ["create", "make_dir", "run", "write", "run", "kill_command", "kill"]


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
    _patch(monkeypatch, events, _Script(exit_codes=[0, 0, 0, 0]))
    read_back: list[tuple[object, tuple[str, ...]]] = []

    async def capture(sandbox: object, paths: tuple[str, ...]) -> dict[str, bytes]:
        read_back.append((sandbox, paths))
        return _LOGIN_FILES

    monkeypatch.setattr(e2b_runner, "capture", capture)

    result = await E2BConnectorRunner().run(_request(capture_paths=capture_paths))

    assert result.captured == captured
    assert [paths for _, paths in read_back] == ([capture_paths] if capture_paths else [])
    assert all(isinstance(sandbox, _Sandbox) for sandbox, _ in read_back)


async def test_a_timed_out_call_reads_nothing_back(
    monkeypatch: pytest.MonkeyPatch, events: list[tuple[str, Any]]
) -> None:
    _patch(monkeypatch, events, _Script(exit_codes=[0, 0], hang=True))
    read_back: list[tuple[str, ...]] = []

    async def capture(sandbox: object, paths: tuple[str, ...]) -> dict[str, bytes]:
        read_back.append(paths)
        return _LOGIN_FILES

    monkeypatch.setattr(e2b_runner, "capture", capture)

    result = await E2BConnectorRunner().run(
        _request(install=(), timeout_seconds=0, capture_paths=("~/.config/gh",))
    )

    assert (result.outcome, result.captured, read_back) == (RunOutcome.TIMEOUT, None, [])


@pytest.mark.parametrize(
    "refusal", [SandboxException("sandbox went away"), AuthenticationException("key")]
)
async def test_a_capture_the_sandbox_refuses_leaves_the_completed_call_result_standing(
    monkeypatch: pytest.MonkeyPatch, events: list[tuple[str, Any]], refusal: Exception
) -> None:
    _patch(monkeypatch, events, _Script(exit_codes=[0, 0, 0, 0]))
    errors: list[str] = []
    monkeypatch.setattr(log, "error", lambda msg, **kw: errors.append(kw["error"]))

    async def capture(sandbox: object, paths: tuple[str, ...]) -> dict[str, bytes]:
        raise refusal

    monkeypatch.setattr(e2b_runner, "capture", capture)

    result = await E2BConnectorRunner().run(_request(capture_paths=("~/.config/gh",)))

    assert (result.outcome, result.captured) == (RunOutcome.OK, None)
    assert errors == [str(refusal)]


_RAN = "gaia-connector-install: ran\n"
_GLAB = InstallPackage(
    manager=PackageManager.SCRIPT, name="glab", version="1.46.1", commands=["bash get-glab.sh"]
)


@dataclass
class _Snapshot:
    snapshot_id: str


@pytest.fixture
def snapshots(monkeypatch: pytest.MonkeyPatch, events: list[tuple[str, Any]]) -> list[str]:
    """Let the fake sandbox snapshot itself, and record every snapshot E2B is asked to delete."""
    deleted: list[str] = []

    async def create_snapshot(self: _Sandbox) -> _Snapshot:
        events.append(("create_snapshot", None))
        return _Snapshot("snap-1")

    async def delete_snapshot(snapshot_id: str, **_: Any) -> bool:
        deleted.append(snapshot_id)
        return True

    monkeypatch.setattr(_Sandbox, "create_snapshot", create_snapshot, raising=False)
    monkeypatch.setattr(AsyncSandbox, "delete_snapshot", delete_snapshot)
    return deleted


async def test_the_sandbox_lives_as_long_as_the_install_and_the_call_it_was_asked_for(
    monkeypatch: pytest.MonkeyPatch, events: list[tuple[str, Any]]
) -> None:
    _patch(monkeypatch, events, _Script(exit_codes=[0, 0, 0, 0]))

    await E2BConnectorRunner().run(_request(timeout_seconds=900))

    assert (CONNECTOR_INSTALL_TIMEOUT_SECONDS, CONNECTOR_RUNNER_SLACK_SECONDS) == (240, 60)
    assert [c["timeout"] for c in _creates(events)] == [240 + 900 + 60] * 2


async def test_a_script_install_has_the_open_network_and_the_call_a_fresh_narrowed_sandbox(
    monkeypatch: pytest.MonkeyPatch, events: list[tuple[str, Any]], snapshots: list[str]
) -> None:
    _patch(monkeypatch, events, _Script(exit_codes=[0, 0, 0, 0, 0], stdout_chunks=[_RAN]))

    result = await E2BConnectorRunner().run(
        _request(install=(_GLAB,), install_hosts=(), install_open=True)
    )

    assert result.outcome is RunOutcome.OK
    install_sandbox, call_sandbox = _creates(events)
    assert install_sandbox["network"] is None
    assert (call_sandbox["template"], call_sandbox["network"]) == ("snap-1", _NARROWED)
    names = _names(events)
    install_killed = names.index("kill")
    assert install_killed < names.index("create", 1) < names.index("write_files")
    assert _SECRET not in repr(events[: install_killed + 1])


async def test_a_fresh_install_is_snapshotted_with_its_strays_killed_then_left_for_a_fresh_sandbox(
    monkeypatch: pytest.MonkeyPatch, events: list[tuple[str, Any]], snapshots: list[str]
) -> None:
    _patch(monkeypatch, events, _Script(exit_codes=[0, 0, 0, 0, 0], stdout_chunks=[_RAN]))

    result = await E2BConnectorRunner().run(_request())

    assert result.outcome is RunOutcome.OK
    assert _names(events) == [
        "create",
        "make_dir",
        "run",
        "write",
        "run",
        "run",
        "create_snapshot",
        "kill",
        "create",
        "make_dir",
        "write_files",
        "run",
        "run",
        "kill",
    ]
    reaper = events[5][1]
    assert (reaper["cmd"], reaper["user"], reaper["envs"]) == (stray_reaper(_BASELINE), "root", {})
    assert _creates(events)[1]["template"] == "snap-1"
    assert _SECRET not in repr(events[:9])


async def test_an_install_that_leaves_a_process_it_cannot_kill_is_never_snapshotted_or_called(
    monkeypatch: pytest.MonkeyPatch, events: list[tuple[str, Any]], snapshots: list[str]
) -> None:
    _patch(monkeypatch, events, _Script(exit_codes=[0, 0, 1], stdout_chunks=[_RAN]))

    result = await E2BConnectorRunner().run(_request())

    assert result.outcome is RunOutcome.INSTALL_FAILED
    assert result.stderr == "the install left processes running that could not be stopped"
    assert "create_snapshot" not in _names(events)
    assert len(_creates(events)) == 1
    assert events[-1] == ("kill", None)
    assert _SECRET not in repr(events)


def test_the_reaper_keeps_the_baseline_and_itself_and_skips_kernel_threads() -> None:
    script = stray_reaper("1 2 323")

    assert script.startswith('keep=" 1 2 323 $$ "\n')
    assert "for _ in {1..5}; do" in script
    assert "[[ ${fields[1]} == 2 ]] && continue" in script
    assert script.rstrip().endswith("exit 1")


async def test_the_next_call_starts_from_the_snapshot_already_narrowed_and_installs_nothing(
    monkeypatch: pytest.MonkeyPatch, events: list[tuple[str, Any]], snapshots: list[str]
) -> None:
    _patch(monkeypatch, events, _Script(exit_codes=[0] * 7, stdout_chunks=[_RAN]))
    await E2BConnectorRunner().run(_request())
    events.clear()

    result = await E2BConnectorRunner().run(_request())

    assert result.outcome is RunOutcome.OK
    assert _names(events) == ["create", "make_dir", "write_files", "run", "run", "kill"]
    assert (events[0][1]["template"], events[0][1]["network"]) == ("snap-1", _NARROWED)
    assert snapshots == []


async def test_a_changed_install_misses_the_cache_and_installs_again(
    monkeypatch: pytest.MonkeyPatch, events: list[tuple[str, Any]], snapshots: list[str]
) -> None:
    _patch(monkeypatch, events, _Script(exit_codes=[0] * 10, stdout_chunks=[_RAN]))
    await E2BConnectorRunner().run(_request())
    events.clear()
    bumped = InstallPackage(manager=PackageManager.PIP, name="httpie", version="3.2.5")

    await E2BConnectorRunner().run(_request(install=(bumped,)))

    assert events[0][1]["template"] == settings.E2B_CONNECTOR_TEMPLATE
    assert "create_snapshot" in _names(events)


async def test_an_install_that_ran_no_step_takes_no_snapshot_and_calls_from_the_template(
    monkeypatch: pytest.MonkeyPatch, events: list[tuple[str, Any]], snapshots: list[str]
) -> None:
    _patch(monkeypatch, events, _Script(exit_codes=[0, 0, 0, 0], stdout_chunks=["already there\n"]))

    await E2BConnectorRunner().run(_request())

    assert _names(events) == _INSTALL_THAT_RAN_NOTHING
    assert [c["template"] for c in _creates(events)] == [settings.E2B_CONNECTOR_TEMPLATE] * 2


async def test_a_snapshot_e2b_no_longer_has_is_dropped_loudly_and_the_install_runs_afresh(
    monkeypatch: pytest.MonkeyPatch, events: list[tuple[str, Any]], snapshots: list[str]
) -> None:
    _patch(monkeypatch, events, _Script(exit_codes=[0] * 12, stdout_chunks=[_RAN]))
    await E2BConnectorRunner().run(_request())
    events.clear()
    create = AsyncSandbox.create

    async def gone_then_fresh(**kwargs: Any) -> Any:
        if kwargs["template"] == "snap-1":
            events.append(("create", kwargs))
            raise SandboxException("404: template 'snap-1' not found")
        return await create(**kwargs)

    async def second_snapshot(self: _Sandbox) -> _Snapshot:
        events.append(("create_snapshot", None))
        return _Snapshot("snap-2")

    monkeypatch.setattr(AsyncSandbox, "create", gone_then_fresh)
    monkeypatch.setattr(_Sandbox, "create_snapshot", second_snapshot, raising=False)
    errors: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(log, "error", lambda msg, **kw: errors.append((msg, kw)))

    result = await E2BConnectorRunner().run(_request())

    assert result.outcome is RunOutcome.OK
    assert [c["template"] for c in _creates(events)] == [
        "snap-1",
        settings.E2B_CONNECTOR_TEMPLATE,
        "snap-2",
    ]
    assert snapshots == ["snap-1"]
    assert [(msg.split("] ")[-1], kw["snapshot"]) for msg, kw in errors] == [
        ("connector install snapshot unusable; installing afresh", "snap-1")
    ]


async def test_a_snapshot_e2b_refuses_fails_the_run_instead_of_calling_in_the_install_sandbox(
    monkeypatch: pytest.MonkeyPatch, events: list[tuple[str, Any]], snapshots: list[str]
) -> None:
    _patch(monkeypatch, events, _Script(exit_codes=[0] * 6, stdout_chunks=[_RAN]))

    async def refused(self: _Sandbox) -> _Snapshot:
        raise SandboxException("snapshots are disabled on this cluster")

    monkeypatch.setattr(_Sandbox, "create_snapshot", refused, raising=False)

    result = await E2BConnectorRunner().run(_request())

    assert result.outcome is RunOutcome.RUNNER_UNAVAILABLE
    assert result.stderr == "E2B sandbox setup failed: snapshots are disabled on this cluster"
    assert len(_creates(events)) == 1
    assert events[-1] == ("kill", None)
    assert _SECRET not in repr(events)


async def test_a_failed_install_is_never_snapshotted(
    monkeypatch: pytest.MonkeyPatch, events: list[tuple[str, Any]], snapshots: list[str]
) -> None:
    _patch(monkeypatch, events, _Script(exit_codes=[0, 1], stdout_chunks=[_RAN]))

    result = await E2BConnectorRunner().run(_request())

    assert result.outcome is RunOutcome.INSTALL_FAILED
    assert "create_snapshot" not in _names(events)
    assert events[-1] == ("kill", None)


async def _cache_index() -> dict[str, dict[str, Any]]:
    raw = await redis_cache.client.hgetall(CONNECTOR_INSTALL_CACHE_KEY)
    return {key: json.loads(value) for key, value in raw.items()}


async def test_the_snapshot_is_indexed_under_the_cluster_template_and_script_and_stays_after_use(
    monkeypatch: pytest.MonkeyPatch, events: list[tuple[str, Any]], snapshots: list[str]
) -> None:
    _patch(monkeypatch, events, _Script(exit_codes=[0] * 9, stdout_chunks=[_RAN]))
    key = install_cache.snapshot_key(
        _DOMAIN, settings.E2B_CONNECTOR_TEMPLATE, install_script((_PIP,))
    )

    await E2BConnectorRunner().run(_request())
    assert {k: v["snapshot_id"] for k, v in (await _cache_index()).items()} == {key: "snap-1"}

    await E2BConnectorRunner().run(_request())
    assert {k: v["snapshot_id"] for k, v in (await _cache_index()).items()} == {key: "snap-1"}
    events.clear()
    await E2BConnectorRunner().run(_request())
    assert events[0][1]["template"] == "snap-1"


async def test_the_loser_of_two_concurrent_first_calls_deletes_its_snapshot_and_calls_from_the_winner(
    monkeypatch: pytest.MonkeyPatch, events: list[tuple[str, Any]], snapshots: list[str]
) -> None:
    _patch(monkeypatch, events, _Script(exit_codes=[0] * 5, stdout_chunks=[_RAN]))
    key = install_cache.snapshot_key(
        _DOMAIN, settings.E2B_CONNECTOR_TEMPLATE, install_script((_PIP,))
    )
    deleted: list[dict[str, Any]] = []

    async def other_call_wins(self: _Sandbox) -> _Snapshot:
        await install_cache.store(key, "snap-winner", E2BAccess("e2b_test", _DOMAIN))
        return _Snapshot("snap-loser")

    async def delete_snapshot(snapshot_id: str, **opts: Any) -> bool:
        deleted.append({"snapshot_id": snapshot_id, **opts})
        return True

    monkeypatch.setattr(_Sandbox, "create_snapshot", other_call_wins, raising=False)
    monkeypatch.setattr(AsyncSandbox, "delete_snapshot", delete_snapshot)

    result = await E2BConnectorRunner().run(_request())

    assert result.outcome is RunOutcome.OK
    assert deleted == [{"snapshot_id": "snap-loser", "api_key": "e2b_test", "domain": _DOMAIN}]
    assert (await _cache_index())[key]["snapshot_id"] == "snap-winner"
    assert _creates(events)[1]["template"] == "snap-winner"


@pytest.mark.parametrize("stalls", [_LIST, "keep="])
async def test_a_process_listing_or_reaper_that_hangs_is_killed_at_its_deadline(
    monkeypatch: pytest.MonkeyPatch,
    events: list[tuple[str, Any]],
    snapshots: list[str],
    stalls: str,
) -> None:
    monkeypatch.setattr(e2b_runner, "_PROCESS_COMMAND_TIMEOUT_SECONDS", 0.05)
    _patch(monkeypatch, events, _Script(exit_codes=[0, 0, 0], stdout_chunks=[_RAN], hang_on=stalls))

    result = await asyncio.wait_for(E2BConnectorRunner().run(_request()), timeout=5)

    assert result.outcome in {RunOutcome.RUNNER_UNAVAILABLE, RunOutcome.INSTALL_FAILED}
    assert ("kill_command", None) in events
    assert "create_snapshot" not in _names(events)
