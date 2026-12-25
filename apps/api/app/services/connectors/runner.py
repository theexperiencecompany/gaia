"""One throwaway runner per connector call, behind one interface.

GAIA Cloud runs each call in a fresh E2B sandbox; self-host runs it in a fresh
local docker container. The runner holds the real credential for that one call
and is destroyed afterwards. It returns raw output: scrubbing is the caller's.
A runner also hosts a CLI's own login, live, so the user can approve it.
"""

import asyncio
from collections.abc import Awaitable, Collection, Mapping
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from enum import StrEnum
import time
from typing import Final, Protocol

from app.constants.connectors import (
    CONNECTOR_INSTALL_TIMEOUT_SECONDS,
    CONNECTOR_RAW_OUTPUT_MAX_BYTES,
    CONNECTOR_RUNNER_SLACK_SECONDS,
    LOGIN_UNREAD_MAX_CHARS,
    MAX_CAPTURE_BYTES,
    MAX_CAPTURE_FILES,
)
from app.constants.log_tags import LogTag
from app.constants.sandbox import SANDBOX_USER_HOME
from app.models.connector_packages import InstallPackage
from shared.py.wide_events import log

# A call runs in an empty directory, never in the home that holds its login: wrangler's account
# calls fail with a connection error when its working directory is its home.
CONNECTOR_CALL_WORKDIR: Final = f"{SANDBOX_USER_HOME}/work"

# Files read back from a runner, by the ~/ path the spec names them with.
CapturedFiles = dict[str, bytes]


def run_lifetime_seconds(timeout_seconds: int) -> int:
    """Return how long a run holds its runner and slot: the install, the call or login, and slack."""
    return CONNECTOR_INSTALL_TIMEOUT_SECONDS + timeout_seconds + CONNECTOR_RUNNER_SLACK_SECONDS


@dataclass(frozen=True)
class RunnerFile:
    """A file written into the runner before the call; a ~/ path is under the runner's home."""

    path: str
    content: bytes = field(repr=False)


@dataclass(frozen=True)
class RunRequest:
    """Everything one call needs; argv is never a shell string."""

    install: tuple[InstallPackage, ...]
    # Hosts the install phase may reach (registries, binary download hosts).
    install_hosts: tuple[str, ...]
    # Hosts the call phase may reach: the spec's allowed_hosts, and the user's own host.
    call_hosts: tuple[str, ...]
    argv: tuple[str, ...]
    timeout_seconds: int
    # A script install downloads from wherever it names: its phase reaches any public host.
    install_open: bool = False
    # Present only during the call phase, never during install.
    env: Mapping[str, str] = field(default_factory=dict, repr=False)
    files: tuple[RunnerFile, ...] = field(default=(), repr=False)
    # ~/ files or dirs read back after the call: a CLI keeps its login current in them.
    capture_paths: tuple[str, ...] = ()

    @property
    def lifetime_seconds(self) -> int:
        return run_lifetime_seconds(self.timeout_seconds)


class RunnerKind(StrEnum):
    """Which backend ran a call: what its runner time is charged and charted by."""

    E2B = "e2b"
    DOCKER = "docker"
    # GAIA's own process: a REST call to a host GAIA ships starts no runner and is charged no time.
    SERVER = "server"


class RunOutcome(StrEnum):
    OK = "ok"
    EXIT_NONZERO = "exit_nonzero"
    TIMEOUT = "timeout"
    INSTALL_FAILED = "install_failed"
    RUNNER_UNAVAILABLE = "runner_unavailable"


@dataclass(frozen=True)
class RunResult:
    outcome: RunOutcome
    exit_code: int | None
    stdout: str
    stderr: str
    # True when a stream passed CONNECTOR_RAW_OUTPUT_MAX_BYTES and was cut.
    output_capped: bool = False
    duration_ms: int = 0
    # The capture paths' contents after the call; None when none were asked or the call never ran.
    captured: CapturedFiles | None = None


class RunnerNotReadyError(RuntimeError):
    """Raised when a runner never reached the command: the install failed or no runner was available."""

    def __init__(self, result: RunResult) -> None:
        super().__init__(result.stderr)
        self.result = result


class LoginSession(Protocol):
    """A CLI's login running live in one runner: its current command's output read as it arrives."""

    async def read(self, timeout: float) -> str | None:
        """Return the output that arrives within timeout, "" if none; None once it exited and all is read."""
        ...

    async def write(self, text: str) -> None:
        """Type text into the current command's stdin."""
        ...

    @property
    def exit_code(self) -> int | None:
        """The current command's exit code once read() has returned None."""
        ...

    async def start(self, argv: tuple[str, ...]) -> None:
        """Start the login's next command, with stdin open, once the current one has exited."""
        ...

    async def run_aside(self, argv: tuple[str, ...]) -> tuple[int | None, str]:
        """Run a command to its end beside the current one; return its exit code and output.

        The exit code is None when it was killed at CLI_LOGIN_ASIDE_TIMEOUT_SECONDS.
        """
        ...

    async def capture(self, paths: tuple[str, ...]) -> CapturedFiles:
        """Read back the files the login wrote; a path that does not exist is skipped."""
        ...


class ConnectorRunner(Protocol):
    kind: RunnerKind

    async def run(self, request: RunRequest) -> RunResult: ...

    def login(self, request: RunRequest) -> AbstractAsyncContextManager[LoginSession]:
        """Install, then start argv with stdin open; the runner is destroyed when the context exits.

        request.env reaches every command of the login. Raises RunnerNotReadyError when it never started.
        """
        ...


class CaptureLimitError(ValueError):
    """Raised when a CLI wrote more than GAIA keeps of a login."""

    @classmethod
    def too_large(cls) -> "CaptureLimitError":
        return cls(f"the login wrote more than {MAX_CAPTURE_BYTES // 1024} KB")


def check_capture_sizes(sizes: Collection[int]) -> None:
    """Refuse a login of more than MAX_CAPTURE_FILES files or MAX_CAPTURE_BYTES, before reading any of it."""
    if len(sizes) > MAX_CAPTURE_FILES:
        raise CaptureLimitError(f"the login wrote more than {MAX_CAPTURE_FILES} files")
    if sum(sizes) > MAX_CAPTURE_BYTES:
        raise CaptureLimitError.too_large()


def home_relative(path: str) -> str:
    """Return a ~/ path as the runner home's relative path."""
    if not path.startswith("~/"):
        raise ValueError(f"a capture path starts with ~/, got {path!r}")
    return path.removeprefix("~/")


def runner_path(path: str) -> str:
    """Resolve a ~/ path under the runner user's home, which both backends share."""
    if path.startswith("~/"):
        return f"{SANDBOX_USER_HOME}/{path.removeprefix('~/')}"
    if not path.startswith("/"):
        raise ValueError(f"a runner path is absolute or starts with ~/, got {path!r}")
    return path


class LoginOutput:
    """A login's output as it arrives, queued for LoginProcess.read; None marks the exit.

    What a flooding CLI prints past LOGIN_UNREAD_MAX_CHARS before the next read is dropped.
    """

    def __init__(self) -> None:
        self._queue: asyncio.Queue[str | None] = asyncio.Queue()
        self._unread_chars = 0

    def add(self, text: str) -> None:
        if text and self._unread_chars < LOGIN_UNREAD_MAX_CHARS:
            self._unread_chars += len(text)
            self._queue.put_nowait(text)

    def close(self) -> None:
        self._queue.put_nowait(None)

    async def read(self, timeout: float) -> str | None:
        try:
            item = await asyncio.wait_for(self._queue.get(), timeout)
        except TimeoutError:
            return ""
        parts: list[str] = []
        while item is not None:
            parts.append(item)
            self._unread_chars -= len(item)
            if self._queue.empty():
                return "".join(parts)
            item = self._queue.get_nowait()
        # The exit stays queued, so every later read returns None at once.
        self._queue.put_nowait(None)
        return "".join(parts) if parts else None


class CappedOutput:
    """One stream's raw output, kept up to CONNECTOR_RAW_OUTPUT_MAX_BYTES and cut there."""

    def __init__(self, max_bytes: int = CONNECTOR_RAW_OUTPUT_MAX_BYTES) -> None:
        self._max_bytes = max_bytes
        self._parts: list[str] = []
        self._size = 0
        self.capped = False

    def add(self, text: str) -> None:
        if self.capped:
            return
        encoded = text.encode()
        room = self._max_bytes - self._size
        if len(encoded) > room:
            # A cut mid-character drops the partial character rather than inventing one.
            self._parts.append(encoded[:room].decode(errors="ignore"))
            self.capped = True
            return
        self._parts.append(text)
        self._size += len(encoded)

    @property
    def text(self) -> str:
        return "".join(self._parts)


def capped(text: str) -> CappedOutput:
    """Return a stream already holding text, cut at the cap."""
    output = CappedOutput()
    output.add(text)
    return output


def run_result(
    outcome: RunOutcome,
    exit_code: int | None,
    stdout: CappedOutput,
    stderr: CappedOutput,
    started: float,
    captured: CapturedFiles | None = None,
) -> RunResult:
    """Build a call's result from its two streams; started is the run's time.monotonic()."""
    return RunResult(
        outcome=outcome,
        exit_code=exit_code,
        stdout=stdout.text,
        stderr=stderr.text,
        output_capped=stdout.capped or stderr.capped,
        duration_ms=int((time.monotonic() - started) * 1000),
        captured=captured,
    )


def failed_before_call(outcome: RunOutcome, reason: str, started: float) -> RunResult:
    """Build the result of a run that never reached the call, with the reason on stderr."""
    return run_result(outcome, None, CappedOutput(), capped(reason), started)


def install_timed_out(deadline_seconds: int, started: float) -> RunResult:
    """Build the result of an install killed at its deadline."""
    return failed_before_call(
        RunOutcome.INSTALL_FAILED, f"install did not finish within {deadline_seconds}s", started
    )


def call_timed_out(
    stdout: CappedOutput,
    stderr: CappedOutput,
    timeout_seconds: int,
    started: float,
    captured: CapturedFiles | None = None,
) -> RunResult:
    """Build the result of a call stopped at its deadline, which stderr says."""
    stderr.add(f"\nthe call did not finish within {timeout_seconds}s")
    return run_result(RunOutcome.TIMEOUT, None, stdout, stderr, started, captured)


def call_finished(
    exit_code: int | None,
    stdout: CappedOutput,
    stderr: CappedOutput,
    request: RunRequest,
    started: float,
    captured: CapturedFiles | None = None,
) -> RunResult:
    """Build a call's result; a None exit_code is a call killed at its deadline."""
    if exit_code is None:
        return call_timed_out(stdout, stderr, request.timeout_seconds, started, captured)
    outcome = RunOutcome.OK if exit_code == 0 else RunOutcome.EXIT_NONZERO
    return run_result(outcome, exit_code, stdout, stderr, started, captured)


async def capture_or_log(
    reading: Awaitable[CapturedFiles], backend_errors: tuple[type[Exception], ...]
) -> CapturedFiles | None:
    """Read back what a finished call wrote; None when that fails, since the call's result stands."""
    errors: tuple[type[Exception], ...] = (CaptureLimitError, *backend_errors)
    try:
        return await reading
    except errors as error:
        log.error(f"{LogTag.SANDBOX} connector capture failed", error=str(error))
        return None
