"""A CLI login run for the user: its link reaches the card, the user's code reaches the CLI, and it ends cleanly."""

import asyncio
from collections.abc import AsyncIterator, Callable, Coroutine
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import fakeredis.aioredis
import pytest

from app.constants.connectors import CONNECTOR_NO_SANDBOX_MESSAGE
from app.models.connector_auth import CliLoginCredential
from app.models.connector_login import (
    CliLoginCancelled,
    CliLoginCompleting,
    CliLoginConnected,
    CliLoginFailed,
    CliLoginStarting,
    CliLoginState,
    CliLoginTimedOut,
    CliLoginWaiting,
)
from app.models.connector_models import CliConnectorSpec, ConnectorSpec
from app.models.integration_models import Integration
from app.schemas.integrations.responses import ConnectIntegrationResponse
from app.services.connectors import cli_login
from app.services.connectors.cli_login import (
    LoginUnavailableError,
    cancel_login,
    login_argv,
    login_status,
    plain_text,
    read_prompt,
    start_login,
    submit_code,
)
from app.services.connectors.runner import (
    CapturedFiles,
    CaptureLimitError,
    RunnerNotReadyError,
    RunOutcome,
    RunRequest,
    failed_before_call,
)
from app.services.connectors.selection import ConnectorRunnerUnavailableError
from app.services.connectors.service import load_connector
from shared.py.analytics import UserId
from shared.py.analytics.catalog.integrations import (
    IntegrationConnectorLoginEnded,
    IntegrationConnectorLoginStarted,
)
from tests.connector_factories import make_connector_doc, make_connector_spec, stored_connectors

MODULE = "app.services.connectors.cli_login"
USER_ID = "507f1f77bcf86cd799439011"
CONNECTOR_ID = "c0ffee00-0000-4000-8000-000000000003"
_GH_OUTPUT = (
    "! First copy your one-time code: 8B52-A51F\n"
    "Open this URL to continue in your web browser: https://github.com/login/device\n"
)
_HOSTS = {"~/.config/gh/hosts.yml": b"github.com:\n  oauth_token: gho_x\n"}


def _gh() -> CliConnectorSpec:
    spec = make_connector_spec("cli_login")
    assert isinstance(spec, CliConnectorSpec)
    return spec


def _with_login(**login: Any) -> CliConnectorSpec:
    base = {
        "kind": "cli_login",
        "args": ["auth", "login"],
        "url_pattern": r"(https://\S+)",
        "captures": ["~/.config/tool"],
    }
    spec = make_connector_spec("cli", auth=[{**base, **login}])
    assert isinstance(spec, CliConnectorSpec)
    return spec


@dataclass
class _Command:
    output: list[str]
    exit_code: int = 0
    # Runs on after its output until the user approves (or the test ends it).
    waits: bool = False


@dataclass
class _Session:
    commands: list[_Command]
    captured: CapturedFiles = field(default_factory=lambda: dict(_HOSTS))
    aside: list[tuple[int, str]] = field(default_factory=list)
    approved: asyncio.Event = field(default_factory=asyncio.Event)
    writes: list[str] = field(default_factory=list)
    started: list[tuple[str, ...]] = field(default_factory=list)
    asides: list[tuple[str, ...]] = field(default_factory=list)
    closed: bool = False
    exit_code: int | None = None
    capture_error: CaptureLimitError | None = None

    def __post_init__(self) -> None:
        self._current = self.commands.pop(0)
        self._pending = list(self._current.output)

    async def read(self, timeout: float) -> str | None:
        if self._pending:
            return self._pending.pop(0)
        if self._current.waits and not self.approved.is_set():
            try:
                await asyncio.wait_for(self.approved.wait(), timeout)
            except TimeoutError:
                return ""
        self.exit_code = self._current.exit_code
        return None

    async def write(self, text: str) -> None:
        self.writes.append(text)

    async def start(self, argv: tuple[str, ...]) -> None:
        self.started.append(argv)
        self.__post_init__()
        self.exit_code = None

    async def run_aside(self, argv: tuple[str, ...]) -> tuple[int, str]:
        self.asides.append(argv)
        return self.aside.pop(0)

    async def capture(self, paths: tuple[str, ...]) -> CapturedFiles:
        del paths
        if self.capture_error is not None:
            raise self.capture_error
        return self.captured


@dataclass
class _Runner:
    session: _Session | None = None
    not_ready: RunnerNotReadyError | None = None
    requests: list[RunRequest] = field(default_factory=list)

    @asynccontextmanager
    async def login(self, request: RunRequest) -> AsyncIterator[_Session]:
        self.requests.append(request)
        if self.not_ready is not None:
            raise self.not_ready
        assert self.session is not None
        try:
            yield self.session
        finally:
            self.session.closed = True


@dataclass
class _Harness:
    runner: _Runner
    verify: AsyncMock
    tasks: list[asyncio.Task[None]]
    capture: MagicMock

    async def finished(self) -> None:
        await asyncio.wait_for(asyncio.gather(*self.tasks), 5)

    def events(self) -> list[object]:
        return [call.args[1] for call in self.capture.call_args_list]

    def ended(self) -> IntegrationConnectorLoginEnded:
        [ended] = [e for e in self.events() if isinstance(e, IntegrationConnectorLoginEnded)]
        return ended


def _connected(label: str = "octocat") -> ConnectIntegrationResponse:
    return ConnectIntegrationResponse(
        status="connected", integration_id=CONNECTOR_ID, name="GitHub CLI", account_label=label
    )


@asynccontextmanager
async def _harness(
    spec: ConnectorSpec, runner: _Runner, verify: ConnectIntegrationResponse | None = None
) -> AsyncIterator[_Harness]:
    doc: Integration = make_connector_doc(CONNECTOR_ID, USER_ID, spec, name="GitHub CLI")
    tasks: list[asyncio.Task[None]] = []

    def spawn(_name: str, coro: Coroutine[Any, Any, None], **_: object) -> asyncio.Task[None]:
        task = asyncio.ensure_future(coro)
        tasks.append(task)
        return task

    verify_mock = AsyncMock(return_value=verify or _connected())
    with (
        stored_connectors(doc),
        patch(f"{MODULE}.get_connector_runner", AsyncMock(return_value=runner)),
        patch(f"{MODULE}.verify_and_store", verify_mock),
        patch(f"{MODULE}.capture") as capture,
        patch(f"{MODULE}.spawn_logged_task", spawn),
        patch(f"{MODULE}._POLL_SECONDS", 0.01),
    ):
        yield _Harness(runner, verify_mock, tasks, capture)


async def _until(check: Callable[[CliLoginState | None], bool]) -> CliLoginState | None:
    for _ in range(500):
        state = await login_status(USER_ID, CONNECTOR_ID)
        if check(state):
            return state
        await asyncio.sleep(0.01)
    raise AssertionError(f"never reached; last {await login_status(USER_ID, CONNECTOR_ID)}")


def _waiting(state: CliLoginState | None) -> bool:
    return isinstance(state, CliLoginWaiting)


def test_the_link_and_code_are_read_only_once_both_are_printed() -> None:
    method = _gh().cli_login
    assert method is not None

    assert read_prompt(method, _GH_OUTPUT.splitlines()[0]) is None
    prompt = read_prompt(method, _GH_OUTPUT)
    assert prompt is not None
    assert (prompt.verification_url, prompt.user_code) == (
        "https://github.com/login/device",
        "8B52-A51F",
    )
    assert prompt.needs_code is False


def test_a_link_that_is_not_https_is_never_shown() -> None:
    method = _with_login(url_pattern=r"Visit (\S+)").cli_login
    assert method is not None

    assert read_prompt(method, "Visit http://evil.example.com/x\n") is None


def test_a_code_on_the_line_after_its_label_is_read() -> None:
    method = _with_login(code_pattern=r"Your auth code is:\s*\n\s*([a-z]+(?:_[a-z]+)+)").cli_login
    assert method is not None
    output = "Complete authorization at https://dashboard.doppler.com/x\nYour auth code is:\ncar_fuchsia_grill\n"

    prompt = read_prompt(method, output)

    assert prompt is not None and prompt.user_code == "car_fuchsia_grill"


def test_terminal_colour_codes_and_carriage_returns_are_dropped() -> None:
    assert plain_text("\x1b[1;32mhttps://x.io/a\x1b[0m\r\n") == "https://x.io/a\n"


def test_a_login_that_needs_a_terminal_runs_under_script_on_a_wide_one() -> None:
    spec = _with_login(tty=True)
    assert spec.cli_login is not None

    argv = login_argv(spec, spec.cli_login, ["login", "--no-browser"])

    assert argv[:2] == ("script", "-qfec")
    assert argv[2].startswith("stty cols 500 rows 50; exec gh login --no-browser")
    plain = _gh()
    assert plain.cli_login is not None
    assert login_argv(plain, plain.cli_login, ["auth"]) == ("gh", "auth")


async def test_a_device_login_shows_its_link_then_keeps_what_the_cli_wrote(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    session = _Session([_Command([_GH_OUTPUT], waits=True)])
    async with _harness(_gh(), _Runner(session)) as h:
        started = await start_login(USER_ID, CONNECTOR_ID)
        assert isinstance(started, CliLoginStarting)

        waiting = await _until(_waiting)
        assert isinstance(waiting, CliLoginWaiting)
        assert (waiting.verification_url, waiting.user_code) == (
            "https://github.com/login/device",
            "8B52-A51F",
        )
        session.approved.set()
        await h.finished()

    state = await login_status(USER_ID, CONNECTOR_ID)
    assert isinstance(state, CliLoginConnected) and state.account_label == "octocat"
    (call,) = h.verify.await_args_list
    assert call.args[3] == CliLoginCredential(files=_HOSTS)
    assert h.runner.requests[0].argv[:3] == ("gh", "auth", "login")
    assert h.runner.requests[0].capture_paths == ("~/.config/gh",)
    assert session.closed
    assert h.capture.call_args_list[0].args == (
        UserId(USER_ID),
        IntegrationConnectorLoginStarted(integration_id=CONNECTOR_ID, needs_code=False),
    )
    assert (h.ended().outcome, h.ended().failure) == ("connected", None)


async def test_a_second_start_returns_the_login_under_way(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    session = _Session([_Command([_GH_OUTPUT], waits=True)])
    async with _harness(_gh(), _Runner(session)) as h:
        first = await start_login(USER_ID, CONNECTOR_ID)
        again = await start_login(USER_ID, CONNECTOR_ID)
        session.approved.set()
        await h.finished()

    assert again.session_id == first.session_id
    assert len(h.tasks) == 1


async def test_a_follow_up_run_starts_once_the_first_exits_and_waits_for_approval(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    spec = _with_login(
        args=["login"],
        then_args=["login", "--complete-device"],
        url_pattern=r'"browser_url": "(https://[^"]+)"',
    )
    session = _Session(
        [
            _Command(['{"browser_url": "https://access.stripe.com/d?user_code=AB"}\n']),
            _Command(["Waiting for confirmation...\n"], waits=True),
        ]
    )
    async with _harness(spec, _Runner(session)) as h:
        await start_login(USER_ID, CONNECTOR_ID)
        await _until(_waiting)
        await _until(lambda _: bool(session.started))
        session.approved.set()
        await h.finished()

    assert session.started == [("gh", "login", "--complete-device")]
    assert isinstance(await login_status(USER_ID, CONNECTOR_ID), CliLoginConnected)


async def test_a_refused_code_is_shown_and_the_next_one_finishes_the_login(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    spec = _with_login(
        code_from_browser={"via": "args", "args": ["auth", "login", "--code", "{code}"]}
    )
    session = _Session(
        [_Command(["Open https://fly.io/app/auth/cli/abc123\n"], waits=True)],
        aside=[(1, "Error: this login hasn't been approved yet\n"), (0, "ok\n")],
    )
    async with _harness(spec, _Runner(session)) as h:
        await start_login(USER_ID, CONNECTOR_ID)
        waiting = await _until(_waiting)
        assert isinstance(waiting, CliLoginWaiting) and waiting.needs_code

        await submit_code(USER_ID, CONNECTOR_ID, waiting.session_id, "WRONG")
        refused = await _until(lambda s: isinstance(s, CliLoginWaiting) and bool(s.code_error))
        assert isinstance(refused, CliLoginWaiting)
        assert refused.code_error == "Error: this login hasn't been approved yet"

        await submit_code(USER_ID, CONNECTOR_ID, waiting.session_id, " RIGHT ")
        await _until(lambda s: isinstance(s, CliLoginCompleting))
        session.approved.set()
        await h.finished()

    assert session.asides == [
        ("gh", "auth", "login", "--code", "WRONG"),
        ("gh", "auth", "login", "--code", "RIGHT"),
    ]
    assert isinstance(await login_status(USER_ID, CONNECTOR_ID), CliLoginConnected)


@pytest.mark.parametrize(("tty", "enter"), [(False, "\n"), (True, "\r")])
async def test_a_code_typed_back_goes_to_the_clis_stdin_with_its_enter_key(
    fake_redis: fakeredis.aioredis.FakeRedis, tty: bool, enter: str
) -> None:
    spec = _with_login(tty=tty, code_from_browser={"via": "stdin"})
    session = _Session([_Command(["Go to https://accounts.google.com/o/x\n"], waits=True)])
    async with _harness(spec, _Runner(session)) as h:
        await start_login(USER_ID, CONNECTOR_ID)
        waiting = await _until(_waiting)
        assert waiting is not None
        await submit_code(USER_ID, CONNECTOR_ID, waiting.session_id, "4/0AbC")
        await _until(lambda s: isinstance(s, CliLoginCompleting))
        session.approved.set()
        await h.finished()

    assert session.writes == [f"4/0AbC{enter}"]


async def test_a_key_the_cli_waits_for_is_pressed_as_it_starts(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    session = _Session([_Command(["https://cli-auth.heroku.com/x\n"], waits=True)])
    async with _harness(_with_login(tty=True, start_input="x"), _Runner(session)) as h:
        await start_login(USER_ID, CONNECTOR_ID)
        await _until(_waiting)
        session.approved.set()
        await h.finished()

    assert session.writes[0] == "x"


async def test_a_cli_that_stops_before_approval_fails_with_its_last_words(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    session = _Session([_Command(["starting\nError: device code expired\n"], exit_code=1)])
    async with _harness(_gh(), _Runner(session)) as h:
        await start_login(USER_ID, CONNECTOR_ID)
        await h.finished()

    state = await login_status(USER_ID, CONNECTOR_ID)
    assert isinstance(state, CliLoginFailed)
    assert state.error == "gh stopped before the sign-in finished: Error: device code expired"
    h.verify.assert_not_awaited()
    assert (h.ended().outcome, h.ended().failure) == ("failed", "exited")


async def test_a_login_that_saved_nothing_fails_instead_of_connecting(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    session = _Session([_Command([_GH_OUTPUT])], captured={})
    async with _harness(_gh(), _Runner(session)) as h:
        await start_login(USER_ID, CONNECTOR_ID)
        await h.finished()

    state = await login_status(USER_ID, CONNECTOR_ID)
    assert isinstance(state, CliLoginFailed) and "saved no sign-in" in state.error
    h.verify.assert_not_awaited()
    assert h.ended().failure == "nothing_captured"


async def test_a_sign_in_the_provider_refuses_fails_with_the_verify_copy(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    refused = ConnectIntegrationResponse(
        status="error", integration_id=CONNECTOR_ID, name="GitHub CLI", error="refused"
    )
    session = _Session([_Command([_GH_OUTPUT])])
    async with _harness(_gh(), _Runner(session), verify=refused) as h:
        await start_login(USER_ID, CONNECTOR_ID)
        await h.finished()

    state = await login_status(USER_ID, CONNECTOR_ID)
    assert isinstance(state, CliLoginFailed) and state.error == "refused"
    assert h.ended().failure == "refused"


async def test_an_install_that_fails_says_so_on_the_card(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    broken = RunnerNotReadyError(failed_before_call(RunOutcome.INSTALL_FAILED, "sha256", 0.0))
    async with _harness(_gh(), _Runner(not_ready=broken)) as h:
        await start_login(USER_ID, CONNECTOR_ID)
        await h.finished()

    state = await login_status(USER_ID, CONNECTOR_ID)
    assert isinstance(state, CliLoginFailed)
    assert state.error == (
        "GAIA couldn't install GitHub CLI's tools, so it couldn't check the sign-in."
        " Try again shortly."
    )
    assert h.ended().failure == "install"


async def test_a_cli_that_exits_silently_fails_without_last_words(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    session = _Session([_Command([], exit_code=1)])
    async with _harness(_gh(), _Runner(session)) as h:
        await start_login(USER_ID, CONNECTOR_ID)
        await h.finished()

    state = await login_status(USER_ID, CONNECTOR_ID)
    assert isinstance(state, CliLoginFailed)
    assert state.error == "gh stopped before the sign-in finished"


async def test_an_instance_without_a_sandbox_fails_the_login_on_the_card(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    no_sandbox = AsyncMock(side_effect=ConnectorRunnerUnavailableError())
    async with _harness(_gh(), _Runner()) as h:
        with patch(f"{MODULE}.get_connector_runner", no_sandbox):
            await start_login(USER_ID, CONNECTOR_ID)
            await h.finished()

    state = await login_status(USER_ID, CONNECTOR_ID)
    assert isinstance(state, CliLoginFailed)
    assert (state.error, state.failure) == (CONNECTOR_NO_SANDBOX_MESSAGE, "runner")
    assert (h.ended().outcome, h.ended().failure) == ("failed", "runner")


async def test_a_sign_in_too_large_to_keep_fails_and_says_why(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    session = _Session([_Command([_GH_OUTPUT])], capture_error=CaptureLimitError("over 4 files"))
    async with _harness(_gh(), _Runner(session)) as h:
        await start_login(USER_ID, CONNECTOR_ID)
        await h.finished()

    state = await login_status(USER_ID, CONNECTOR_ID)
    assert isinstance(state, CliLoginFailed)
    assert (state.error, state.failure) == (
        "GAIA can't keep this sign-in: over 4 files",
        "capture_limit",
    )
    h.verify.assert_not_awaited()
    assert h.ended().failure == "capture_limit"


async def test_a_login_that_crashes_fails_on_the_card_and_still_reports_why(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    session = _Session([_Command([_GH_OUTPUT])])
    async with _harness(_gh(), _Runner(session)) as h:
        h.verify.side_effect = RuntimeError("store unreachable")
        await start_login(USER_ID, CONNECTOR_ID)
        with pytest.raises(RuntimeError, match="store unreachable"):
            await h.finished()

    state = await login_status(USER_ID, CONNECTOR_ID)
    assert isinstance(state, CliLoginFailed) and "broke on GAIA's side" in state.error
    assert (h.ended().outcome, h.ended().failure) == ("failed", "crashed")


async def test_a_cancelled_login_closes_its_runner_and_never_connects(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    session = _Session([_Command([_GH_OUTPUT], waits=True)])
    async with _harness(_gh(), _Runner(session)) as h:
        await start_login(USER_ID, CONNECTOR_ID)
        await _until(_waiting)
        await cancel_login(USER_ID, CONNECTOR_ID)
        await h.finished()

    assert isinstance(await login_status(USER_ID, CONNECTOR_ID), CliLoginCancelled)
    assert session.closed
    h.verify.assert_not_awaited()


async def test_a_login_never_approved_times_out_and_closes_its_runner(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    spec = _gh()
    assert spec.cli_login is not None
    session = _Session([_Command([_GH_OUTPUT], waits=True)])
    started = CliLoginStarting(
        session_id="s-1", expires_at=datetime.now(UTC) + timedelta(milliseconds=300)
    )
    async with _harness(spec, _Runner(session)):
        doc, _ = await load_connector(USER_ID, CONNECTOR_ID)
        await cli_login._save(USER_ID, CONNECTOR_ID, started)
        await cli_login._LoginDriver(USER_ID, doc, spec, spec.cli_login, started).drive()

    assert isinstance(await login_status(USER_ID, CONNECTOR_ID), CliLoginTimedOut)
    assert session.closed


async def test_a_login_whose_driver_died_reads_as_timed_out_past_its_deadline(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    past = CliLoginWaiting(
        session_id="s-2",
        expires_at=datetime.now(UTC) - timedelta(seconds=1),
        verification_url="https://github.com/login/device",
    )
    await cli_login._save(USER_ID, CONNECTOR_ID, past)

    assert isinstance(await login_status(USER_ID, CONNECTOR_ID), CliLoginTimedOut)


async def test_a_connector_without_a_cli_login_cannot_start_one(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    async with _harness(make_connector_spec("cli"), _Runner()):
        with pytest.raises(LoginUnavailableError, match="doesn't sign in from its CLI"):
            await start_login(USER_ID, CONNECTOR_ID)


async def test_a_code_for_a_login_that_is_not_waiting_is_refused(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    with pytest.raises(LoginUnavailableError):
        await submit_code(USER_ID, CONNECTOR_ID, "nope", "CODE")
