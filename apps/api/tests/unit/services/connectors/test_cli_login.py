"""A CLI login run for the user: its link reaches the card, the user's code reaches the CLI, and it ends cleanly."""

import asyncio
from collections.abc import AsyncGenerator, Awaitable, Callable, Coroutine
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
import time
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import fakeredis.aioredis
import pytest
from redis.exceptions import RedisError
import time_machine

from app.api.v1.middleware.tiered_rate_limiter import RateLimitExceededException
from app.constants.connectors import (
    CLI_LOGIN_RESULT_TTL_SECONDS,
    CONNECTOR_NO_SANDBOX_MESSAGE,
    CONNECTOR_RUNNING_KEY_PREFIX,
)
from app.db.redis import redis_cache
from app.models.connector_credentials import (
    CliLoginCredential,
)
from app.models.connector_login import (
    CliLoginCancelled,
    CliLoginCompleting,
    CliLoginConnected,
    CliLoginFailed,
    CliLoginFailure,
    CliLoginStarting,
    CliLoginState,
    CliLoginTimedOut,
    CliLoginWaiting,
)
from app.models.connector_models import CliConnectorSpec, ConnectorSpec
from app.models.connector_terminal import ConnectorTerminal
from app.models.integration_models import Integration
from app.models.payment_models import PlanType
from app.schemas.integrations.responses import ConnectIntegrationResponse
from app.services.connectors import cli_login, cli_login_state
from app.services.connectors.cli_login import (
    login_argv,
    start_login,
)
from app.services.connectors.cli_login_prompt import (
    LoginPrompt,
    plain_text,
    read_prompt,
)
from app.services.connectors.cli_login_state import (
    LoginUnavailableError,
    cancel_login,
    login_status,
    submit_code,
)
from app.services.connectors.runner import (
    CapturedFiles,
    CaptureLimitError,
    RunnerKind,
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
from tests.helpers import last_await

MODULE = "app.services.connectors.cli_login"
STATE_MODULE = "app.services.connectors.cli_login_state"
LIMITS = "app.services.connectors.limits"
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
    captured_paths: list[tuple[str, ...]] = field(default_factory=list)
    capture_error: Exception | None = None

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

    def output_more(self, chunk: str) -> None:
        self._pending.append(chunk)

    def drained(self) -> bool:
        return not self._pending

    async def start(self, argv: tuple[str, ...]) -> None:
        self.started.append(argv)
        self.__post_init__()
        self.exit_code = None

    async def run_aside(self, argv: tuple[str, ...]) -> tuple[int, str]:
        self.asides.append(argv)
        return self.aside.pop(0)

    async def capture(self, paths: tuple[str, ...]) -> CapturedFiles:
        self.captured_paths.append(paths)
        if self.capture_error is not None:
            raise self.capture_error
        return self.captured


@dataclass
class _Runner:
    kind = RunnerKind.DOCKER
    session: _Session | None = None
    not_ready: RunnerNotReadyError | None = None
    requests: list[RunRequest] = field(default_factory=list)

    @asynccontextmanager
    async def login(self, request: RunRequest) -> AsyncGenerator[_Session]:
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
    spawned: list[tuple[str, dict[str, object]]]
    capture: MagicMock
    get_runner: AsyncMock
    record_usage: AsyncMock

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
    spec: ConnectorSpec,
    runner: _Runner,
    verify: ConnectIntegrationResponse | None = None,
    plan: PlanType = PlanType.PRO,
) -> AsyncGenerator[_Harness]:
    doc: Integration = make_connector_doc(CONNECTOR_ID, USER_ID, spec, name="GitHub CLI")
    tasks: list[asyncio.Task[None]] = []
    spawned: list[tuple[str, dict[str, object]]] = []

    def spawn(name: str, coro: Coroutine[Any, Any, None], **fields: object) -> asyncio.Task[None]:
        spawned.append((name, fields))
        task = asyncio.ensure_future(coro)
        tasks.append(task)
        return task

    verify_mock = AsyncMock(return_value=verify or _connected())
    get_runner = AsyncMock(return_value=runner)
    record_usage = AsyncMock()
    with (
        stored_connectors(doc),
        patch(f"{MODULE}.get_connector_runner", get_runner),
        patch(f"{LIMITS}.payment_service.get_cached_plan_type", AsyncMock(return_value=plan)),
        patch(f"{LIMITS}.tiered_limiter.record_usage", record_usage),
        patch(f"{LIMITS}.capture_limit_hit"),
        patch(f"{MODULE}.verify_and_store", verify_mock),
        patch(f"{MODULE}.capture") as capture,
        patch(f"{MODULE}.spawn_logged_task", spawn),
        patch(f"{MODULE}._POLL_SECONDS", 0.01),
    ):
        yield _Harness(runner, verify_mock, tasks, spawned, capture, get_runner, record_usage)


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
    ended = await login_status(USER_ID, CONNECTOR_ID)
    assert isinstance(ended, CliLoginConnected) and ended.terminal is not None
    assert ended.terminal.command == "gh login && gh login --complete-device"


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
    assert state.terminal is not None and state.terminal.stdout == _GH_OUTPUT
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
        await cli_login_state.save_login(USER_ID, CONNECTOR_ID, started)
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
    await cli_login_state.save_login(USER_ID, CONNECTOR_ID, past)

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


def _waiting_for_code(session_id: str, expires_in: timedelta) -> CliLoginWaiting:
    return CliLoginWaiting(
        session_id=session_id,
        expires_at=datetime.now(UTC) + expires_in,
        verification_url="https://fly.io/x",
    )


def test_a_link_with_no_code_pattern_carries_no_code() -> None:
    method = _with_login().cli_login
    assert method is not None

    assert read_prompt(method, "Open https://fly.io/app/auth/cli/abc\n") == LoginPrompt(
        verification_url="https://fly.io/app/auth/cli/abc", user_code=None, needs_code=False
    )


def test_a_backtracking_link_pattern_gives_up_instead_of_freezing_the_worker() -> None:
    method = _with_login(url_pattern=r"^(?:(?:a|a)+!|(https://x))").cli_login
    assert method is not None

    with patch(f"{MODULE}.log"):
        assert read_prompt(method, "a" * 34) is None


def test_a_terminal_login_runs_its_command_exactly_under_script() -> None:
    spec = _with_login(tty=True)
    assert spec.cli_login is not None

    assert login_argv(spec, spec.cli_login, ["login", "--no-browser"]) == (
        "script",
        "-qfec",
        "stty cols 500 rows 50; exec gh login --no-browser",
        "/dev/null",
    )


async def test_a_live_state_is_kept_until_its_deadline_and_an_ended_one_briefly(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    key = cli_login_state._state_key(USER_ID, CONNECTOR_ID)
    live = CliLoginStarting(session_id="s-1", expires_at=datetime.now(UTC) + timedelta(seconds=600))
    await cli_login_state.save_login(USER_ID, CONNECTOR_ID, live)
    live_ttl = await fake_redis.ttl(key)

    await cli_login_state.save_login(
        USER_ID, CONNECTOR_ID, CliLoginCancelled(session_id="s-1", expires_at=live.expires_at)
    )

    assert CLI_LOGIN_RESULT_TTL_SECONDS + 597 <= live_ttl <= CLI_LOGIN_RESULT_TTL_SECONDS + 600
    assert (
        (CLI_LOGIN_RESULT_TTL_SECONDS - 3) * 1000
        < await fake_redis.pttl(key)
        <= CLI_LOGIN_RESULT_TTL_SECONDS * 1000
    )


async def test_a_state_redis_refuses_to_keep_fails_loud() -> None:
    state = CliLoginStarting(session_id="s-1", expires_at=datetime.now(UTC))
    with (
        patch(f"{STATE_MODULE}.redis_cache.set", AsyncMock(return_value=False)),
        pytest.raises(RuntimeError) as refused,
    ):
        await cli_login_state.save_login(USER_ID, CONNECTOR_ID, state)

    assert str(refused.value) == "Redis refused the CLI login state"


async def test_a_code_is_kept_only_as_long_as_its_sign_in_and_never_less_than_a_second(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    await cli_login_state.save_login(
        USER_ID, CONNECTOR_ID, _waiting_for_code("s-1", timedelta(seconds=120))
    )
    await submit_code(USER_ID, CONNECTOR_ID, "s-1", " CODE ")
    kept = await fake_redis.ttl(cli_login_state._code_key("s-1"))
    await cli_login_state.save_login(
        USER_ID, CONNECTOR_ID, _waiting_for_code("s-2", timedelta(seconds=-30))
    )
    await submit_code(USER_ID, CONNECTOR_ID, "s-2", "LATE")

    assert await redis_cache.get(cli_login_state._code_key("s-1")) == "CODE"
    assert 117 <= kept <= 120
    assert 0 < await fake_redis.pttl(cli_login_state._code_key("s-2")) <= 1000


async def test_a_code_redis_refuses_to_keep_fails_loud(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    await cli_login_state.save_login(
        USER_ID, CONNECTOR_ID, _waiting_for_code("s-1", timedelta(seconds=120))
    )
    with (
        patch(f"{STATE_MODULE}.redis_cache.set", AsyncMock(return_value=False)),
        pytest.raises(RuntimeError) as refused,
    ):
        await submit_code(USER_ID, CONNECTOR_ID, "s-1", "CODE")

    assert str(refused.value) == "Redis refused the CLI login code"


async def test_a_code_for_another_session_is_refused_in_the_users_words(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    await cli_login_state.save_login(
        USER_ID, CONNECTOR_ID, _waiting_for_code("s-1", timedelta(seconds=120))
    )

    with pytest.raises(LoginUnavailableError) as refused:
        await submit_code(USER_ID, CONNECTOR_ID, "s-other", "CODE")

    assert str(refused.value) == "That sign-in isn't waiting for a code any more"


async def test_cancelling_leaves_an_ended_sign_in_and_no_sign_in_as_they_are(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    await cancel_login(USER_ID, CONNECTOR_ID)
    assert await login_status(USER_ID, CONNECTOR_ID) is None

    connected = CliLoginConnected(
        session_id="s-1", expires_at=datetime.now(UTC) + timedelta(seconds=60), account_label="x"
    )
    await cli_login_state.save_login(USER_ID, CONNECTOR_ID, connected)
    await cancel_login(USER_ID, CONNECTOR_ID)

    assert await login_status(USER_ID, CONNECTOR_ID) == connected


async def test_a_login_runs_in_the_background_named_for_its_connector(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    session = _Session([_Command([_GH_OUTPUT])])
    async with _harness(_gh(), _Runner(session)) as h:
        await start_login(USER_ID, CONNECTOR_ID)
        await h.finished()

    assert h.spawned == [("connector_cli_login", {"connector": {"id": CONNECTOR_ID}})]


async def test_the_login_runs_with_its_own_env_timeout_and_captures(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    spec = _with_login(env={"NO_BROWSER": "1"}, timeout_seconds=120)
    session = _Session([_Command(["https://tool.dev/device\n"])])
    async with _harness(spec, _Runner(session)) as h:
        await start_login(USER_ID, CONNECTOR_ID)
        await h.finished()

    [request] = h.runner.requests
    assert (request.env, request.files, request.timeout_seconds) == ({"NO_BROWSER": "1"}, (), 120)
    assert request.capture_paths == ("~/.config/tool",)
    assert session.captured_paths == [("~/.config/tool",)]
    user_id, doc, verified_spec, credential = last_await(h.verify).args
    assert (user_id, doc.integration_id, verified_spec, credential) == (
        USER_ID,
        CONNECTOR_ID,
        spec,
        CliLoginCredential(files=_HOSTS),
    )


async def test_a_login_reports_how_it_ended_and_how_long_it_took(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    clock = iter([10.0, 12.5])
    session = _Session([_Command([_GH_OUTPUT])])
    async with _harness(_gh(), _Runner(session)) as h:
        with patch(f"{MODULE}.time", SimpleNamespace(monotonic=lambda: next(clock))):
            await start_login(USER_ID, CONNECTOR_ID)
            await h.finished()

    h.capture.assert_called_with(
        UserId(USER_ID),
        IntegrationConnectorLoginEnded(
            integration_id=CONNECTOR_ID, outcome="connected", duration_ms=2500
        ),
    )
    assert h.capture.call_count == 2


async def test_a_cli_that_stops_silently_fails_without_inventing_last_words(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    session = _Session([_Command([], exit_code=1)])
    async with _harness(_gh(), _Runner(session)) as h:
        await start_login(USER_ID, CONNECTOR_ID)
        await h.finished()

    state = await login_status(USER_ID, CONNECTOR_ID)
    assert isinstance(state, CliLoginFailed)
    assert state.error == "gh stopped before the sign-in finished"


async def test_a_crash_on_gaias_side_says_so_on_the_card(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    session = _Session([_Command([_GH_OUTPUT])])
    async with _harness(_gh(), _Runner(session)) as h:
        h.verify.side_effect = RuntimeError("mongo went away")
        await start_login(USER_ID, CONNECTOR_ID)
        with pytest.raises(RuntimeError):
            await h.finished()

    state = await login_status(USER_ID, CONNECTOR_ID)
    assert isinstance(state, CliLoginFailed)
    assert state.error == "Signing in to GitHub CLI broke on GAIA's side. Try again."


async def test_no_sandbox_for_the_login_says_so_on_the_card(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    async with _harness(_gh(), _Runner()) as h:
        h.get_runner.side_effect = ConnectorRunnerUnavailableError()
        await start_login(USER_ID, CONNECTOR_ID)
        await h.finished()

    state = await login_status(USER_ID, CONNECTOR_ID)
    assert isinstance(state, CliLoginFailed) and state.error == CONNECTOR_NO_SANDBOX_MESSAGE


@pytest.mark.parametrize(
    ("outcome", "error"),
    [
        (
            RunOutcome.INSTALL_FAILED,
            "GAIA couldn't install GitHub CLI's tools, so it couldn't check the sign-in. "
            "Try again shortly.",
        ),
        (
            RunOutcome.RUNNER_UNAVAILABLE,
            "GAIA has no sandbox to run this connector in right now. Try again shortly.",
        ),
    ],
)
async def test_a_runner_that_never_started_the_login_says_why_on_the_card(
    fake_redis: fakeredis.aioredis.FakeRedis, outcome: RunOutcome, error: str
) -> None:
    broken = RunnerNotReadyError(failed_before_call(outcome, "x", 0.0))
    async with _harness(_gh(), _Runner(not_ready=broken)) as h:
        await start_login(USER_ID, CONNECTOR_ID)
        await h.finished()

    state = await login_status(USER_ID, CONNECTOR_ID)
    assert isinstance(state, CliLoginFailed) and state.error == error


async def test_a_login_that_wrote_too_much_is_not_kept(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    session = _Session([_Command([_GH_OUTPUT])])
    session.capture_error = CaptureLimitError("the login wrote more than 64 files")
    async with _harness(_gh(), _Runner(session)) as h:
        await start_login(USER_ID, CONNECTOR_ID)
        await h.finished()

    state = await login_status(USER_ID, CONNECTOR_ID)
    assert isinstance(state, CliLoginFailed)
    assert state.error == "GAIA can't keep this sign-in: the login wrote more than 64 files"
    h.verify.assert_not_awaited()


@pytest.mark.parametrize(
    ("response", "error"),
    [
        (
            ConnectIntegrationResponse(
                status="error", integration_id=CONNECTOR_ID, name="GitHub CLI"
            ),
            "GitHub CLI didn't accept the sign-in",
        ),
        (
            ConnectIntegrationResponse(
                status="error",
                integration_id=CONNECTOR_ID,
                name="GitHub CLI",
                account_label="octocat",
                error="refused",
            ),
            "refused",
        ),
        (
            ConnectIntegrationResponse(
                status="connected", integration_id=CONNECTOR_ID, name="GitHub CLI"
            ),
            "GitHub CLI didn't accept the sign-in",
        ),
    ],
    ids=["no_copy", "error_with_an_account", "connected_with_no_account"],
)
async def test_a_sign_in_that_did_not_connect_with_an_account_fails(
    fake_redis: fakeredis.aioredis.FakeRedis, response: ConnectIntegrationResponse, error: str
) -> None:
    session = _Session([_Command([_GH_OUTPUT])])
    async with _harness(_gh(), _Runner(session), verify=response) as h:
        await start_login(USER_ID, CONNECTOR_ID)
        await h.finished()

    state = await login_status(USER_ID, CONNECTOR_ID)
    assert isinstance(state, CliLoginFailed) and state.error == error


async def test_a_login_whose_state_vanished_stops_without_writing(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    session = _Session([_Command([_GH_OUTPUT], waits=True)])
    async with _harness(_gh(), _Runner(session)) as h:
        await start_login(USER_ID, CONNECTOR_ID)
        await _until(_waiting)
        await fake_redis.delete(cli_login_state._state_key(USER_ID, CONNECTOR_ID))
        await h.finished()

    assert await login_status(USER_ID, CONNECTOR_ID) is None
    assert session.closed
    h.verify.assert_not_awaited()


async def test_a_refused_code_with_no_words_says_it_was_not_accepted(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    spec = _with_login(
        code_from_browser={"via": "args", "args": ["auth", "login", "--code", "{code}"]}
    )
    session = _Session(
        [_Command(["Open https://fly.io/app/auth/cli/abc123\n"], waits=True)], aside=[(1, "")]
    )
    async with _harness(spec, _Runner(session)) as h:
        await start_login(USER_ID, CONNECTOR_ID)
        waiting = await _until(_waiting)
        assert waiting is not None
        await submit_code(USER_ID, CONNECTOR_ID, waiting.session_id, "WRONG")
        refused = await _until(lambda s: isinstance(s, CliLoginWaiting) and bool(s.code_error))
        await cancel_login(USER_ID, CONNECTOR_ID)
        await h.finished()

    assert isinstance(refused, CliLoginWaiting)
    assert refused.code_error == "the code wasn't accepted"


async def test_a_refusal_that_echoes_the_code_never_shows_it(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    spec = _with_login(
        code_from_browser={"via": "args", "args": ["auth", "login", "--code", "{code}"]}
    )
    session = _Session(
        [_Command(["Open https://fly.io/app/auth/cli/abc123\n"], waits=True)],
        aside=[(1, "invalid code ZXCV-9876-qwer")],
    )
    async with _harness(spec, _Runner(session)) as h:
        await start_login(USER_ID, CONNECTOR_ID)
        waiting = await _until(_waiting)
        assert waiting is not None
        await submit_code(USER_ID, CONNECTOR_ID, waiting.session_id, "ZXCV-9876-qwer")
        refused = await _until(lambda s: isinstance(s, CliLoginWaiting) and bool(s.code_error))
        await cancel_login(USER_ID, CONNECTOR_ID)
        await h.finished()

    assert isinstance(refused, CliLoginWaiting)
    assert "ZXCV-9876-qwer" not in (refused.code_error or "")


async def test_a_blank_code_is_never_typed_into_the_cli(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    spec = _with_login(code_from_browser={"via": "stdin"})
    session = _Session([_Command(["Go to https://accounts.google.com/o/x\n"], waits=True)])
    async with _harness(spec, _Runner(session)) as h:
        await start_login(USER_ID, CONNECTOR_ID)
        waiting = await _until(_waiting)
        assert waiting is not None
        await submit_code(USER_ID, CONNECTOR_ID, waiting.session_id, "   ")
        for _ in range(500):
            if not await fake_redis.exists(cli_login_state._code_key(waiting.session_id)):
                break
            await asyncio.sleep(0.01)
        await submit_code(USER_ID, CONNECTOR_ID, waiting.session_id, "4/0AbC")
        await _until(lambda s: isinstance(s, CliLoginCompleting))
        session.approved.set()
        await h.finished()

    assert session.writes == ["4/0AbC\n"]


async def test_once_a_code_is_taken_more_output_never_shows_the_link_again(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    spec = _with_login(code_from_browser={"via": "stdin"})
    session = _Session([_Command(["Go to https://accounts.google.com/o/x\n"], waits=True)])
    async with _harness(spec, _Runner(session)) as h:
        await start_login(USER_ID, CONNECTOR_ID)
        waiting = await _until(_waiting)
        assert waiting is not None
        await submit_code(USER_ID, CONNECTOR_ID, waiting.session_id, "4/0AbC")
        await _until(lambda s: isinstance(s, CliLoginCompleting))
        session.output_more("Go to https://accounts.google.com/o/x again\n")
        await _until(lambda _: session.drained())
        state = await login_status(USER_ID, CONNECTOR_ID)
        session.approved.set()
        await h.finished()

    assert isinstance(state, CliLoginCompleting)


@pytest.mark.parametrize(
    ("left", "ends_as"),
    [(timedelta(0), CliLoginTimedOut), (timedelta(milliseconds=500), CliLoginConnected)],
    ids=["at_the_deadline", "just_before_it"],
)
async def test_a_login_times_out_exactly_at_its_deadline(
    fake_redis: fakeredis.aioredis.FakeRedis, left: timedelta, ends_as: type[CliLoginState]
) -> None:
    spec = _gh()
    assert spec.cli_login is not None
    session = _Session([_Command([_GH_OUTPUT])])
    now = datetime(2030, 1, 1, 12, 0, tzinfo=UTC)
    started = CliLoginStarting(session_id="s-1", expires_at=now + left)
    with time_machine.travel(now, tick=False):
        async with _harness(spec, _Runner(session)):
            doc, _ = await load_connector(USER_ID, CONNECTOR_ID)
            await cli_login_state.save_login(USER_ID, CONNECTOR_ID, started)
            await cli_login._LoginDriver(USER_ID, doc, spec, spec.cli_login, started).drive()
            state = await cli_login_state.load_login(USER_ID, CONNECTOR_ID)

    assert isinstance(state, ends_as)


_TOKEN = "gho_16C7e42F292c6912E7710c838347Ae178B4a"  # pragma: allowlist secret


async def test_the_terminal_shows_the_command_and_its_output_while_the_user_approves(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    session = _Session([_Command([_GH_OUTPUT], waits=True)])
    async with _harness(_gh(), _Runner(session)) as h:
        await start_login(USER_ID, CONNECTOR_ID)
        waiting = await _until(_waiting)
        session.approved.set()
        await h.finished()

    assert isinstance(waiting, CliLoginWaiting)
    assert waiting.terminal is not None
    assert waiting.terminal.command == "gh auth login --web --hostname github.com"
    assert waiting.terminal.stdout == _GH_OUTPUT
    assert waiting.terminal.exit_code is None
    assert waiting.terminal.stderr == ""
    ended = await login_status(USER_ID, CONNECTOR_ID)
    assert ended is not None and ended.terminal is not None
    assert (ended.terminal.stdout, ended.terminal.exit_code) == (_GH_OUTPUT, 0)


async def test_a_failed_sign_in_keeps_what_the_cli_printed_and_its_exit_code(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    session = _Session([_Command(["Error: device code expired\n"], exit_code=1)])
    async with _harness(_gh(), _Runner(session)) as h:
        await start_login(USER_ID, CONNECTOR_ID)
        await h.finished()

    state = await login_status(USER_ID, CONNECTOR_ID)
    assert isinstance(state, CliLoginFailed) and state.terminal is not None
    assert (state.terminal.stdout, state.terminal.exit_code) == ("Error: device code expired\n", 1)


async def test_a_token_the_cli_printed_and_kept_never_stays_in_the_terminal(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    kept = {"~/.config/gh/hosts.yml": f"github.com:\n  oauth_token: {_TOKEN}\n".encode()}
    session = _Session([_Command([_GH_OUTPUT, f"Logged in with {_TOKEN}\n"], waits=True)], kept)
    async with _harness(_gh(), _Runner(session)) as h:
        await start_login(USER_ID, CONNECTOR_ID)
        await _until(_waiting)
        session.approved.set()
        await h.finished()

    state = await login_status(USER_ID, CONNECTOR_ID)
    assert isinstance(state, CliLoginConnected) and state.terminal is not None
    assert _TOKEN not in state.model_dump_json()
    assert "Logged in with [REDACTED]" in state.terminal.stdout


async def test_a_code_the_user_typed_back_is_not_echoed_in_the_terminal(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    spec = _with_login(code_from_browser={"via": "stdin"})
    session = _Session([_Command(["Open https://fly.io/app/auth/cli/abc123\n"], waits=True)])
    async with _harness(spec, _Runner(session)) as h:
        await start_login(USER_ID, CONNECTOR_ID)
        waiting = await _until(_waiting)
        assert isinstance(waiting, CliLoginWaiting)
        await submit_code(USER_ID, CONNECTOR_ID, waiting.session_id, "TYPED-1234")
        await _until(lambda s: isinstance(s, CliLoginCompleting))
        session.output_more("code> TYPED-1234\n")
        state = await _until(lambda s: s is not None and "code>" in _stdout(s))
        session.approved.set()
        await h.finished()

    assert "TYPED-1234" not in _stdout(state)
    assert "code> [REDACTED]" in _stdout(state)


def _stdout(state: CliLoginState | None) -> str:
    return state.terminal.stdout if state is not None and state.terminal is not None else ""


async def test_a_token_printed_before_the_cli_saves_it_is_never_in_a_polled_state(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    kept = {"~/.config/gh/hosts.yml": f"github.com:\n  oauth_token: {_TOKEN}\n".encode()}
    session = _Session([_Command([_GH_OUTPUT, f"Token: {_TOKEN}\n"], waits=True)], kept)
    saved: list[str] = []
    real_save = cli_login_state.save_login

    async def recording_save(user_id: str, connector_id: str, state: CliLoginState) -> None:
        saved.append(state.model_dump_json())
        await real_save(user_id, connector_id, state)

    async with _harness(_gh(), _Runner(session)) as h:
        with patch(f"{MODULE}.save_login", recording_save):
            await start_login(USER_ID, CONNECTOR_ID)
            await _until(lambda s: "Token:" in _stdout(s))
            session.approved.set()
            await h.finished()

    assert saved
    assert all(_TOKEN not in state for state in saved)
    assert "https://github.com/login/device" in saved[-1]


_KEY_SHAPED_LINK = "https://login.example.com/device/Abc123Def456Ghi789Jkl012Mno"
_KEY_SHAPED_CODE = "Zx9Zx9Zx9Zx9Zx9Zx9Zx9Zx9Zx9"


async def test_the_link_and_code_the_card_shows_stay_readable_in_the_terminal(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    spec = _with_login(code_pattern=r"code: (\S+)")
    output = f"Open {_KEY_SHAPED_LINK}\ncode: {_KEY_SHAPED_CODE}\n"
    session = _Session([_Command([output], waits=True)])
    async with _harness(spec, _Runner(session)) as h:
        await start_login(USER_ID, CONNECTOR_ID)
        waiting = await _until(_waiting)
        session.approved.set()
        await h.finished()

    assert _stdout(waiting) == output


async def test_a_token_the_cli_prints_beside_a_code_less_link_is_still_redacted(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    printed = "ghp1abcdefghijklmnXXXXopqrstuvwx"
    session = _Session([_Command([f"Open {_KEY_SHAPED_LINK}\ntoken: {printed}\n"], waits=True)])
    async with _harness(_with_login(), _Runner(session)) as h:
        await start_login(USER_ID, CONNECTOR_ID)
        state = await _until(lambda s: "token:" in _stdout(s))
        session.approved.set()
        await h.finished()

    assert printed not in _stdout(state)
    assert f"Open {_KEY_SHAPED_LINK}\ntoken: [REDACTED]\n" == _stdout(state)


async def test_the_link_is_readable_in_the_first_state_that_shows_it(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    session = _Session([_Command([f"Open {_KEY_SHAPED_LINK}\n"], waits=True)])
    shown: list[str] = []
    real_save = cli_login_state.save_login

    async def recording_save(user_id: str, connector_id: str, state: CliLoginState) -> None:
        if "Open" in _stdout(state):
            shown.append(_stdout(state))
        await real_save(user_id, connector_id, state)

    async with _harness(_with_login(), _Runner(session)) as h:
        with patch(f"{MODULE}.save_login", recording_save):
            await start_login(USER_ID, CONNECTOR_ID)
            await _until(_waiting)
            session.approved.set()
            await h.finished()

    assert shown
    assert all(stdout == f"Open {_KEY_SHAPED_LINK}\n" for stdout in shown)


async def test_a_sign_in_that_lost_its_driver_keeps_what_the_terminal_showed(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    shown = ConnectorTerminal(
        command="gh auth login", stdout="Open the link\n", stderr="", exit_code=None
    )
    past = CliLoginWaiting(
        session_id="s-3",
        expires_at=datetime.now(UTC) - timedelta(seconds=1),
        verification_url="https://github.com/login/device",
        terminal=shown,
    )
    await cli_login_state.save_login(USER_ID, CONNECTOR_ID, past)

    state = await login_status(USER_ID, CONNECTOR_ID)

    assert isinstance(state, CliLoginTimedOut) and state.terminal == shown


async def test_a_cancelled_sign_in_keeps_what_the_terminal_showed(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    shown = ConnectorTerminal(
        command="gh auth login", stdout="Open the link\n", stderr="", exit_code=None
    )
    live = CliLoginWaiting(
        session_id="s-4",
        expires_at=datetime.now(UTC) + timedelta(minutes=5),
        verification_url="https://github.com/login/device",
        terminal=shown,
    )
    await cli_login_state.save_login(USER_ID, CONNECTOR_ID, live)

    await cancel_login(USER_ID, CONNECTOR_ID)

    state = await login_status(USER_ID, CONNECTOR_ID)
    assert isinstance(state, CliLoginCancelled) and state.terminal == shown


async def test_a_login_holds_a_runner_slot_while_it_runs_and_is_charged_the_seconds_it_took(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    session = _Session([_Command([_GH_OUTPUT], waits=True)])
    async with _harness(_gh(), _Runner(session)) as h:
        await start_login(USER_ID, CONNECTOR_ID)
        await _until(_waiting)
        held = await redis_cache.client.hgetall(f"{CONNECTOR_RUNNING_KEY_PREFIX}:{USER_ID}")
        h.record_usage.assert_not_awaited()
        session.approved.set()
        await h.finished()

    assert len(held) == 1
    assert await redis_cache.client.hgetall(f"{CONNECTOR_RUNNING_KEY_PREFIX}:{USER_ID}") == {}
    h.record_usage.assert_awaited_once()
    user, feature, plan, seconds = last_await(h.record_usage).args
    assert (user, feature, plan) == (USER_ID, "connector_runner_seconds", PlanType.PRO)
    assert seconds >= 1


async def test_a_login_started_while_the_plans_runners_are_all_busy_fails_on_the_card(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    session = _Session([_Command([_GH_OUTPUT])])
    runner = _Runner(session)
    async with _harness(_gh(), runner, plan=PlanType.FREE) as h:
        await redis_cache.client.hset(
            f"{CONNECTOR_RUNNING_KEY_PREFIX}:{USER_ID}", mapping={"0": str(time.time() + 300)}
        )
        await start_login(USER_ID, CONNECTOR_ID)
        await h.finished()

    state = await login_status(USER_ID, CONNECTOR_ID)
    assert isinstance(state, CliLoginFailed)
    assert state.error.startswith("1 connector call already running")
    assert state.failure is CliLoginFailure.LIMIT
    assert runner.requests == []
    h.record_usage.assert_not_awaited()


async def test_a_login_started_after_the_runner_time_is_spent_fails_on_the_card_with_the_limit(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    runner = _Runner(_Session([_Command([_GH_OUTPUT])]))
    async with _harness(_gh(), runner) as h:
        spent = RateLimitExceededException("connector_runner_seconds")
        with patch(f"{LIMITS}.tiered_limiter.check_and_increment", AsyncMock(side_effect=spent)):
            await start_login(USER_ID, CONNECTOR_ID)
            await h.finished()

    state = await login_status(USER_ID, CONNECTOR_ID)
    assert isinstance(state, CliLoginFailed)
    assert state.failure is CliLoginFailure.LIMIT
    assert state.error == "This plan's connector sandbox time is used up for now."
    assert runner.requests == []
    assert h.ended().failure == "limit"


_SUPABASE_PROMPT = "Go to https://supabase.com/dashboard/cli/login\nEnter your verification code: "


async def _supabase_waiting(session: _Session) -> CliLoginWaiting:
    await start_login(USER_ID, CONNECTOR_ID)
    waiting = await _until(_waiting)
    assert isinstance(waiting, CliLoginWaiting)
    await submit_code(USER_ID, CONNECTOR_ID, waiting.session_id, "WRONG")
    await _until(lambda s: isinstance(s, CliLoginCompleting))
    assert session.writes == ["WRONG\n"]
    return waiting


async def test_a_cli_that_asks_for_the_code_again_puts_the_card_back_to_waiting(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    session = _Session([_Command([_SUPABASE_PROMPT], waits=True)])
    spec = _with_login(code_from_browser={"via": "stdin"})
    async with _harness(spec, _Runner(session)) as h:
        waiting = await _supabase_waiting(session)
        session.output_more("cannot verify that code\nEnter your verification code: ")
        refused = await _until(lambda s: isinstance(s, CliLoginWaiting) and bool(s.code_error))
        assert isinstance(refused, CliLoginWaiting)
        assert refused.code_error == "cannot verify that code"

        await submit_code(USER_ID, CONNECTOR_ID, waiting.session_id, "RIGHT")
        await _until(lambda s: isinstance(s, CliLoginCompleting))
        session.approved.set()
        await h.finished()

    assert session.writes == ["WRONG\n", "RIGHT\n"]
    assert isinstance(await login_status(USER_ID, CONNECTOR_ID), CliLoginConnected)


async def test_a_cli_that_answers_a_code_then_goes_quiet_is_waiting_for_another(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    session = _Session([_Command([_SUPABASE_PROMPT], waits=True)])
    spec = _with_login(code_from_browser={"via": "stdin"})
    async with _harness(spec, _Runner(session)) as h:
        await _supabase_waiting(session)
        # The terminal's echo of the code alone is no answer.
        session.output_more("WRONG\n")
        with patch(f"{MODULE}._REASK_QUIET_SECONDS", 0.0):
            await _until(lambda _: session.drained())
            await asyncio.sleep(0.05)
            assert isinstance(await login_status(USER_ID, CONNECTOR_ID), CliLoginCompleting)
            session.output_more("Retry (1/2)\n")
            await _until(lambda s: isinstance(s, CliLoginWaiting) and s.code_error == "Retry (1/2)")
        session.approved.set()
        await h.finished()


async def test_a_shutdown_ends_the_sign_in_at_once_so_the_user_can_start_again(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    session = _Session([_Command([_GH_OUTPUT], waits=True)])
    async with _harness(_gh(), _Runner(session)) as h:
        first = await start_login(USER_ID, CONNECTOR_ID)
        await _until(_waiting)
        h.tasks[0].cancel()
        with pytest.raises(asyncio.CancelledError):
            await h.tasks[0]
        ended = await login_status(USER_ID, CONNECTOR_ID)
        assert isinstance(ended, CliLoginFailed)
        assert (ended.error, ended.failure) == (
            "GAIA restarted during the sign-in. Try again.",
            CliLoginFailure.INTERRUPTED,
        )
        assert (h.ended().outcome, h.ended().failure) == ("failed", "interrupted")

        again = await start_login(USER_ID, CONNECTOR_ID)
        assert again.session_id != first.session_id
        h.tasks.pop(0)
        session.approved.set()
        await h.finished()


async def test_a_sign_in_whose_process_was_killed_reads_as_ended_and_blocks_no_new_one(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    dead = CliLoginStarting(session_id="dead", expires_at=datetime.now(UTC) + timedelta(minutes=9))
    await cli_login_state.save_login(USER_ID, CONNECTOR_ID, dead)

    ended = await login_status(USER_ID, CONNECTOR_ID)
    assert isinstance(ended, CliLoginFailed) and ended.failure is CliLoginFailure.INTERRUPTED
    session = _Session([_Command([_GH_OUTPUT])])
    async with _harness(_gh(), _Runner(session)) as h:
        assert (await start_login(USER_ID, CONNECTOR_ID)).session_id != "dead"
        await h.finished()


async def test_a_failed_read_of_the_state_does_not_end_the_sign_in(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    session = _Session([_Command([_GH_OUTPUT], waits=True)])
    async with _harness(_gh(), _Runner(session)) as h:
        await start_login(USER_ID, CONNECTOR_ID)
        await _until(_waiting)
        with patch(f"{MODULE}.load_login", AsyncMock(side_effect=RedisError("blip"))) as load:
            await asyncio.sleep(0.05)
            assert load.await_count > 0
        session.approved.set()
        await h.finished()

    assert isinstance(await login_status(USER_ID, CONNECTOR_ID), CliLoginConnected)


async def test_a_cancel_during_the_final_check_keeps_nothing(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    session = _Session([_Command([_GH_OUTPUT])])
    async with _harness(_gh(), _Runner(session)) as h:

        async def verify(*_: object, before_storing: Callable[[], Awaitable[None]]) -> None:
            await cancel_login(USER_ID, CONNECTOR_ID)
            await before_storing()
            pytest.fail("a cancelled sign-in is never stored")

        h.verify.side_effect = verify
        await start_login(USER_ID, CONNECTOR_ID)
        await h.finished()

    assert isinstance(await login_status(USER_ID, CONNECTOR_ID), CliLoginCancelled)
    assert h.ended().outcome == "cancelled"


async def test_only_an_ended_sign_in_is_forgotten(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    expires = datetime.now(UTC) + timedelta(minutes=9)
    live = CliLoginStarting(session_id="s", expires_at=expires)
    await cli_login_state.save_login(USER_ID, CONNECTOR_ID, live)
    await cli_login_state.forget_login(USER_ID, CONNECTOR_ID)
    assert await cli_login_state.load_login(USER_ID, CONNECTOR_ID) == live

    ended = CliLoginConnected(session_id="s", expires_at=expires, account_label="octocat")
    await cli_login_state.save_login(USER_ID, CONNECTOR_ID, ended)
    await cli_login_state.forget_login(USER_ID, CONNECTOR_ID)
    assert await cli_login_state.load_login(USER_ID, CONNECTOR_ID) is None


async def test_a_driver_keeps_saying_it_is_alive_through_a_redis_blip(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    beats: list[str] = []

    async def beat(session_id: str) -> None:
        beats.append(session_id)
        if len(beats) == 2:
            raise RedisError("blip")

    session = _Session([_Command([_GH_OUTPUT], waits=True)])
    async with _harness(_gh(), _Runner(session)) as h:
        with (
            patch(f"{MODULE}.beat", beat),
            patch(f"{MODULE}.CLI_LOGIN_HEARTBEAT_SECONDS", 0.01),
            patch(f"{MODULE}.login_status", AsyncMock(return_value=None)),
        ):
            started = await start_login(USER_ID, CONNECTOR_ID)
            for _ in range(200):
                if len(beats) >= 4:
                    break
                await asyncio.sleep(0.01)
            session.approved.set()
            await h.finished()

    assert len(beats) >= 4
    assert set(beats) == {started.session_id}


async def test_a_shutdown_after_a_cancel_leaves_the_cancel_standing(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    session = _Session([_Command([_GH_OUTPUT], waits=True)])
    async with _harness(_gh(), _Runner(session)) as h:
        with patch(f"{MODULE}._POLL_SECONDS", 30):
            await start_login(USER_ID, CONNECTOR_ID)
            await _until(_waiting)
            await cancel_login(USER_ID, CONNECTOR_ID)
            h.tasks[0].cancel()
            with pytest.raises(asyncio.CancelledError):
                await h.tasks[0]

    assert isinstance(await login_status(USER_ID, CONNECTOR_ID), CliLoginCancelled)


async def test_a_killed_sign_in_still_shows_what_its_cli_had_printed(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    printed = ConnectorTerminal(command="gh auth login", stdout="hello", stderr="", exit_code=None)
    dead = CliLoginStarting(
        session_id="dead", expires_at=datetime.now(UTC) + timedelta(minutes=9), terminal=printed
    )
    await cli_login_state.save_login(USER_ID, CONNECTOR_ID, dead)

    ended = await login_status(USER_ID, CONNECTOR_ID)

    assert ended is not None and ended.terminal == printed
