"""Run a connector's CLI login for the user: show its link and code, keep what it writes.

The login runs in a fresh runner held by a task on the replica that started it, and records
each step through cli_login_state, where any replica reads it.
"""

import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
import shlex
import time
from typing import Literal
import uuid

from redis.exceptions import RedisError

from app.constants.connectors import (
    CLI_LOGIN_HEARTBEAT_SECONDS,
    LOGIN_CODE_PLACEHOLDER,
    LOGIN_TERMINAL_MAX_CHARS,
    LOGIN_TTY_COLUMNS,
)
from app.constants.log_tags import LogTag
from app.models.connector_auth import AuthKind, CliLoginAuth, CodeViaArgs
from app.models.connector_credentials import CliLoginCredential
from app.models.connector_login import (
    CliLoginCancelled,
    CliLoginCompleting,
    CliLoginConnected,
    CliLoginEnded,
    CliLoginFailed,
    CliLoginFailure,
    CliLoginStarting,
    CliLoginState,
    CliLoginTimedOut,
    CliLoginWaiting,
    login_is_live,
)
from app.models.connector_models import CliConnectorSpec
from app.models.connector_terminal import ConnectorTerminal
from app.services.analytics_service import capture
from app.services.connectors.binding import Binding, secrets_in_file
from app.services.connectors.cli_login_prompt import LoginPrompt, last_line, plain_text, read_prompt
from app.services.connectors.cli_login_state import (
    LOGIN_INTERRUPTED,
    LoginUnavailableError,
    beat,
    load_login,
    login_status,
    save_login,
    take_code,
)
from app.services.connectors.connect import failure_copy, verify_and_store
from app.services.connectors.limits import ConnectorLimitError, metered_login
from app.services.connectors.runner import (
    CaptureLimitError,
    LoginSession,
    RunnerNotReadyError,
    RunOutcome,
    run_lifetime_seconds,
)
from app.services.connectors.scrub import redact_key_shaped, scrub, secret_pattern
from app.services.connectors.selection import (
    ConnectorRunnerUnavailableError,
    get_connector_runner,
)
from app.services.connectors.service import CallFailure, build_run_request, load_connector
from app.services.integrations.integration_resolver import ResolvedIntegration
from shared.py.analytics import UserId
from shared.py.analytics.catalog.integrations import (
    IntegrationConnectorLoginEnded,
    IntegrationConnectorLoginStarted,
)
from shared.py.wide_events import log, spawn_logged_task

# How often the driver looks for a typed-back code or a cancel while the CLI is quiet.
_POLL_SECONDS = 1.0
_TRANSCRIPT_MAX_CHARS = 64 * 1024
# A CLI that took a code, said something and then stays quiet this long is waiting for another.
_REASK_QUIET_SECONDS = 15.0
_CODE_REFUSED = "the code wasn't accepted"
_TTY_ROWS = 50


def login_argv(spec: CliConnectorSpec, method: CliLoginAuth, args: list[str]) -> tuple[str, ...]:
    """Return one run of the login: the command and its args, on a terminal when the CLI needs one."""
    argv = (spec.command, *args)
    if not method.tty:
        return argv
    # script(1) gives the CLI a pseudo-terminal; a wide one keeps its link on one line.
    shell = f"stty cols {LOGIN_TTY_COLUMNS} rows {_TTY_ROWS}; exec {shlex.join(argv)}"
    return ("script", "-qfec", shell, "/dev/null")


async def start_login(user_id: str, connector_id: str) -> CliLoginState:
    """Start the connector's CLI login, or return the one already under way."""
    doc, spec = await load_connector(user_id, connector_id)
    method = spec.cli_login
    if method is None or not isinstance(spec, CliConnectorSpec):
        raise LoginUnavailableError(f"{doc.name} doesn't sign in from its CLI")
    current = await login_status(user_id, connector_id)
    if current is not None and login_is_live(current):
        return current
    started = CliLoginStarting(
        session_id=uuid.uuid4().hex,
        expires_at=datetime.now(UTC)
        + timedelta(seconds=run_lifetime_seconds(method.timeout_seconds)),
    )
    await beat(started.session_id)
    await save_login(user_id, connector_id, started)
    driver = _LoginDriver(user_id, doc, spec, method, started)
    spawn_logged_task("connector_cli_login", driver.drive(), connector={"id": connector_id})
    return started


class _SupersededError(Exception):
    """The user cancelled this sign-in or started another: the driver stops writing."""


@asynccontextmanager
async def _heartbeat(session_id: str) -> AsyncGenerator[None]:
    """Say the driver is alive while the block runs, whatever it waits on."""

    async def keep_beating() -> None:
        while True:
            await asyncio.sleep(CLI_LOGIN_HEARTBEAT_SECONDS)
            try:
                await beat(session_id)
            except RedisError as error:
                log.warning(f"{LogTag.INTEGRATION} CLI login heartbeat missed", error=str(error))

    beating = asyncio.create_task(keep_beating())
    try:
        yield
    finally:
        beating.cancel()


@dataclass
class _SentCode:
    """A code typed into the CLI, and what the CLI said since."""

    code: str
    # What the CLI's last line asked when it was typed; the same line again asks for another.
    question: str | None
    output: str = ""
    heard_at: float = field(default_factory=time.monotonic)

    def hear(self, chunk: str) -> None:
        self.output += chunk
        self.heard_at = time.monotonic()

    def was_refused(self) -> bool:
        """Say whether the CLI, still running, is asking for a code again."""
        if self.question is not None and last_line(self.output) == self.question:
            return True
        # A terminal echoes the code; that alone is no answer.
        answered = self.output.replace(self.code, "").strip()
        return bool(answered) and time.monotonic() - self.heard_at > _REASK_QUIET_SECONDS

    def reason(self) -> str:
        """Return what the CLI said about the code, without its question."""
        said = [line for line in self.output.splitlines() if line.strip() != self.question]
        return "\n".join(said)


def _outcome(state: CliLoginEnded) -> Literal["connected", "failed", "timed_out", "cancelled"]:
    match state:
        case CliLoginConnected():
            return "connected"
        case CliLoginFailed():
            return "failed"
        case CliLoginTimedOut():
            return "timed_out"
        case CliLoginCancelled():
            return "cancelled"


class _LoginDriver:
    """One sign-in from start to end, writing each step where the card reads it."""

    def __init__(
        self,
        user_id: str,
        doc: ResolvedIntegration,
        spec: CliConnectorSpec,
        method: CliLoginAuth,
        started: CliLoginStarting,
    ) -> None:
        self._user_id = user_id
        self._doc = doc
        self._spec = spec
        self._method = method
        self._session_id = started.session_id
        self._deadline = started.expires_at
        self._transcript = ""
        self._state: CliLoginState = started
        self._command = " && ".join(
            shlex.join((spec.command, *args))
            for args in (method.args, method.then_args)
            if args is not None
        )
        self._exit_code: int | None = None
        # What the terminal view must never show: the code the user typed, the sign-in the CLI kept.
        self._secrets: list[str] = []
        # The link the card shows; it stays put while the CLI keeps printing.
        self._shown: LoginPrompt | None = None
        # The code the CLI is checking, when it reads one from its stdin.
        self._sent: _SentCode | None = None

    @property
    def _connector_id(self) -> str:
        return self._doc.integration_id

    async def drive(self) -> None:
        clock = time.monotonic()
        log.set_ns("connector", id=self._connector_id, action="cli_login")
        final: CliLoginEnded
        try:
            async with _heartbeat(self._session_id):
                final = await self._run()
                await self._write(final)
        except _SupersededError:
            final = CliLoginCancelled(session_id=self._session_id, expires_at=self._deadline)
        except asyncio.CancelledError:
            # This process is shutting down: say so now, so the user can start again at once.
            await self._break_off(LOGIN_INTERRUPTED, CliLoginFailure.INTERRUPTED, clock)
            raise
        except Exception:
            # The card must not wait out the deadline on a crash; the task still reports it.
            await self._break_off(
                f"Signing in to {self._doc.name} broke on GAIA's side. Try again.",
                CliLoginFailure.CRASHED,
                clock,
            )
            raise
        self._report(final, clock)

    async def _break_off(self, error: str, failure: CliLoginFailure, clock: float) -> None:
        """End the sign-in where it stands, unless the user already cancelled it or began another."""
        broken = self._failed(error, failure)
        with suppress(_SupersededError):
            await self._write(broken)
        self._report(broken, clock)

    def _report(self, final: CliLoginEnded, clock: float) -> None:
        log.set_ns("connector", login_outcome=final.phase)
        capture(
            UserId(self._user_id),
            IntegrationConnectorLoginEnded(
                integration_id=self._connector_id,
                outcome=_outcome(final),
                duration_ms=int((time.monotonic() - clock) * 1000),
                failure=final.failure.value if isinstance(final, CliLoginFailed) else None,
            ),
        )

    def _failed(self, error: str, failure: CliLoginFailure) -> CliLoginFailed:
        return CliLoginFailed(
            session_id=self._session_id, expires_at=self._deadline, error=error, failure=failure
        )

    def _not_started(
        self, error: ConnectorRunnerUnavailableError | ConnectorLimitError | RunnerNotReadyError
    ) -> CliLoginFailed:
        """Say on the card why no runner came up: a plan limit, no sandbox, or a runner that never started."""
        if isinstance(error, ConnectorLimitError):
            return self._failed(str(error), CliLoginFailure.LIMIT)
        if isinstance(error, ConnectorRunnerUnavailableError):
            return self._failed(str(error), CliLoginFailure.RUNNER)
        installing = error.result.outcome is RunOutcome.INSTALL_FAILED
        return self._failed(
            failure_copy(
                self._doc.name,
                CallFailure.INSTALL if installing else CallFailure.RUNNER,
                AuthKind.CLI_LOGIN,
            ),
            CliLoginFailure.INSTALL if installing else CliLoginFailure.RUNNER,
        )

    async def _run(self) -> CliLoginEnded:
        command, method = self._spec.command, self._method
        # build_run_request never reads a binding's secrets, so secrets=None is an equivalent mutant.
        binding = Binding(  # pragma: no mutate
            env=dict(method.env), files=(), capture_paths=tuple(method.captures), secrets=()
        )
        request = build_run_request(
            self._spec,
            login_argv(self._spec, method, method.args),
            binding,
            method.timeout_seconds,
        )
        try:
            runner = await get_connector_runner()
            async with metered_login(self._user_id, runner, self._spec.kind, request) as session:
                if method.start_input is not None:
                    await session.write(method.start_input)
                then_args = method.then_args
                while True:
                    if (ended := await self._converse(session)) is not None:
                        return ended
                    self._exit_code = session.exit_code
                    if session.exit_code != 0:
                        why = last_line(self._transcript)
                        return self._failed(
                            f"{command} stopped before the sign-in finished"
                            + (f": {why}" if why else ""),
                            CliLoginFailure.EXITED,
                        )
                    if then_args is None:
                        break
                    await session.start(login_argv(self._spec, method, then_args))
                    self._exit_code = None
                    self._sent = None
                    then_args = None
                await self._write(
                    CliLoginCompleting(session_id=self._session_id, expires_at=self._deadline)
                )
                files = await session.capture(tuple(method.captures))
                self._secrets.extend(
                    secret for content in files.values() for secret in secrets_in_file(content)
                )
        except (ConnectorRunnerUnavailableError, ConnectorLimitError, RunnerNotReadyError) as error:
            return self._not_started(error)
        except CaptureLimitError as error:
            return self._failed(
                f"GAIA can't keep this sign-in: {error}", CliLoginFailure.CAPTURE_LIMIT
            )
        if not files:
            return self._failed(
                f"{command} finished but saved no sign-in GAIA could keep",
                CliLoginFailure.NOTHING_CAPTURED,
            )
        response = await verify_and_store(
            self._user_id,
            self._doc,
            self._spec,
            CliLoginCredential(files=files),
            before_storing=self._check_current,
        )
        if response.status != "connected" or response.account_label is None:
            return self._failed(
                response.error or f"{self._doc.name} didn't accept the sign-in",
                CliLoginFailure.REFUSED,
            )
        return CliLoginConnected(
            session_id=self._session_id,
            expires_at=self._deadline,
            account_label=response.account_label,
        )

    async def _converse(self, session: LoginSession) -> CliLoginTimedOut | None:
        """Relay the CLI's link and code to the card and the user's code back, until the command exits.

        Returns the end state when the sign-in ended before the command did, else None.
        """
        while True:
            remaining = (self._deadline - datetime.now(UTC)).total_seconds()
            if remaining <= 0:
                return CliLoginTimedOut(session_id=self._session_id, expires_at=self._deadline)
            chunk = await session.read(min(_POLL_SECONDS, remaining))
            if chunk is None:
                return None
            chunk = plain_text(chunk)
            self._transcript = (self._transcript + chunk)[-_TRANSCRIPT_MAX_CHARS:]
            if self._sent is not None and chunk:
                self._sent.hear(chunk)
            # The link is read before any write, so no state shows it redacted as key-shaped.
            prompt = read_prompt(self._method, self._transcript)
            if prompt is not None and self._shown is None:
                self._shown = prompt
                await self._write(self._waiting(prompt, code_error=None))
                capture(
                    UserId(self._user_id),
                    IntegrationConnectorLoginStarted(
                        integration_id=self._connector_id, needs_code=prompt.needs_code
                    ),
                )
            # A quiet poll only checks for a cancel; only new output is worth a write.
            elif chunk:
                await self._write(self._state)
            else:
                await self._check_current()
            if self._shown is not None and self._shown.needs_code:
                if self._sent is not None and self._sent.was_refused():
                    why = self._code_error(self._sent.reason())
                    self._sent = None
                    await self._write(self._waiting(self._shown, code_error=why))
                await self._take_code(session, self._shown)

    def _waiting(self, prompt: LoginPrompt, code_error: str | None) -> CliLoginWaiting:
        return CliLoginWaiting(
            session_id=self._session_id,
            expires_at=self._deadline,
            verification_url=prompt.verification_url,
            user_code=prompt.user_code,
            needs_code=prompt.needs_code,
            code_error=code_error,
        )

    async def _take_code(self, session: LoginSession, prompt: LoginPrompt) -> None:
        """Hand a code the user typed back to the CLI, the way the spec says it takes one."""
        code = await take_code(self._session_id)
        if code is None:
            return
        self._secrets.append(code)
        entry = self._method.code_from_browser
        if isinstance(entry, CodeViaArgs):
            # The CLI takes its code only as an argument (a spec's CodeViaArgs), so the code is in
            # the aside's argv for its up-to-60s life, inside a container only this login reaches.
            args = [arg.replace(LOGIN_CODE_PLACEHOLDER, code) for arg in entry.args]
            rc, output = await session.run_aside((self._spec.command, *args))
            if rc != 0:
                why = self._code_error(output)
                await self._write(self._waiting(prompt, code_error=why))
                return
        else:
            self._sent = _SentCode(code=code, question=last_line(self._transcript))
            # A terminal's Enter is a carriage return; a pipe's is a newline.
            await session.write(code + ("\r" if self._method.tty else "\n"))
        await self._write(
            CliLoginCompleting(session_id=self._session_id, expires_at=self._deadline)
        )

    def _code_error(self, output: str) -> str:
        """Return the CLI's last line on a refused code, scrubbed like the terminal: it may echo the code."""
        line = last_line(plain_text(output))
        if not line:
            return _CODE_REFUSED
        return redact_key_shaped(scrub(line, secret_pattern(self._secrets)))

    async def _check_current(self) -> None:
        """Raise _SupersededError once the user cancelled this sign-in or started another."""
        try:
            current = await load_login(self._user_id, self._connector_id)
        except RedisError as error:
            # Unknown is not cancelled: the next poll asks again.
            log.warning(f"{LogTag.INTEGRATION} CLI login state unread", error=str(error))
            return
        if (
            current is None
            or current.session_id != self._session_id
            or isinstance(current, CliLoginCancelled)
        ):
            raise _SupersededError

    def _terminal(self) -> ConnectorTerminal:
        shown = self._shown
        keep = (shown.verification_url, shown.user_code or "") if shown else ()
        output = redact_key_shaped(
            scrub(self._transcript[-LOGIN_TERMINAL_MAX_CHARS:], secret_pattern(self._secrets)),
            keep,
        )
        return ConnectorTerminal(
            command=self._command, stdout=output, stderr="", exit_code=self._exit_code
        )

    async def _write(self, state: CliLoginState) -> None:
        """Record a step of this sign-in with the terminal so far, unless the user cancelled it or began another."""
        await self._check_current()
        self._state = state.model_copy(update={"terminal": self._terminal()})
        await save_login(self._user_id, self._connector_id, self._state)
