"""GAIA Cloud's connector runner: one fresh E2B sandbox per call or login, killed when it ends.

The install phase reaches only the registries and download hosts, with no
secret present. Egress is then narrowed to the spec's hosts before the
credential files are written and the command runs. E2B matches "*.domain" in
allow_out against subdomains only, so the apex needs its own entry.
"""

import asyncio
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
import posixpath
import shlex
import time

from e2b import AsyncSandbox, AuthenticationException, CommandExitException, SandboxException
from e2b.sandbox.filesystem.filesystem import FileType, WriteEntry
from e2b.sandbox.network import ALL_TRAFFIC
from e2b.sandbox_async.commands.command_handle import AsyncCommandHandle

from app.config.settings import settings
from app.constants.connectors import (
    CLI_LOGIN_ASIDE_TIMEOUT_SECONDS,
    CLI_LOGIN_RUNNER_SLACK_SECONDS,
    CONNECTOR_E2B_PURPOSE,
    CONNECTOR_INSTALL_SCRIPT_PATH,
    CONNECTOR_INSTALL_TIMEOUT_SECONDS,
    CONNECTOR_REST_HELPER,
    CONNECTOR_SANDBOX_LIFETIME_SECONDS,
)
from app.constants.log_tags import LogTag
from app.constants.sandbox import SANDBOX_USER_HOME
from app.services.connectors.install import install_script
from app.services.connectors.rest_helper import REST_HELPER_SOURCE
from app.services.connectors.runner import (
    CONNECTOR_CALL_WORKDIR,
    CappedOutput,
    CapturedFiles,
    CaptureLimitError,
    LoginOutput,
    RunnerFile,
    RunnerNotReadyError,
    RunOutcome,
    RunRequest,
    RunResult,
    failed_before_call,
    kept_capture,
    run_result,
    runner_path,
)
from app.services.sandbox.lifecycle import resolved_e2b_access
from shared.py.wide_events import log

_ROOT_USER = "root"
# The sandbox's unprivileged user, who owns its home and runs the call.
_CALL_USER = "user"
_PRIVATE_FILE_MODE = "600"
_CHMOD_TIMEOUT_SECONDS = 10
# E2B's own command timeout is off: the runner kills at its deadline itself.
_NO_SDK_TIMEOUT = 0
# How deep a captured dir is read: a CLI's config dir is shallow.
_CAPTURE_DEPTH = 8


class E2BConnectorRunner:
    """Run each connector call, or one login, in its own throwaway E2B sandbox."""

    async def run(self, request: RunRequest) -> RunResult:
        started = time.monotonic()
        try:
            async with _prepared(request, CONNECTOR_SANDBOX_LIFETIME_SECONDS, started) as sandbox:
                return await _call(sandbox, request, started)
        except RunnerNotReadyError as error:
            return error.result

    @asynccontextmanager
    async def login(self, request: RunRequest) -> AsyncIterator["_E2BLogin"]:
        started = time.monotonic()
        lifetime = (
            CONNECTOR_INSTALL_TIMEOUT_SECONDS
            + request.timeout_seconds
            + CLI_LOGIN_RUNNER_SLACK_SECONDS
        )
        async with _prepared(request, lifetime, started) as sandbox:
            session = _E2BLogin(sandbox, request.env)
            try:
                await session.start(request.argv)
                yield session
            finally:
                session.stop()


@asynccontextmanager
async def _prepared(
    request: RunRequest, lifetime_seconds: int, started: float
) -> AsyncIterator[AsyncSandbox]:
    """Yield a sandbox with the install done, egress narrowed to call_hosts and the files written."""
    access = await resolved_e2b_access()
    if access is None:
        raise RunnerNotReadyError(
            failed_before_call(
                RunOutcome.RUNNER_UNAVAILABLE, "no E2B API key is configured", started
            )
        )
    try:
        sandbox = await AsyncSandbox.create(
            template=settings.E2B_CONNECTOR_TEMPLATE,
            timeout=lifetime_seconds,
            api_key=access.api_key,
            domain=access.domain,
            metadata={"purpose": CONNECTOR_E2B_PURPOSE},
            network={
                "allow_out": sorted({*request.install_hosts, *request.call_hosts}),
                "deny_out": [ALL_TRAFFIC],
            },
        )
    except (SandboxException, AuthenticationException) as error:
        log.warning(f"{LogTag.SANDBOX} connector sandbox create failed", error=str(error))
        raise RunnerNotReadyError(
            failed_before_call(
                RunOutcome.RUNNER_UNAVAILABLE, f"E2B sandbox create failed: {error}", started
            )
        ) from error
    try:
        await sandbox.files.make_dir(CONNECTOR_CALL_WORKDIR, user=_CALL_USER)
        await _install(sandbox, request, started)
        await sandbox.update_network(
            {"allow_out": list(request.call_hosts), "deny_out": [ALL_TRAFFIC]}
        )
        files = [*request.files, RunnerFile(CONNECTOR_REST_HELPER, REST_HELPER_SOURCE.encode())]
        await sandbox.files.write_files(
            [WriteEntry(path=runner_path(f.path), data=f.content) for f in files],
            user=_CALL_USER,
        )
        await _make_private(sandbox, request.files)
        yield sandbox
    except (SandboxException, AuthenticationException) as error:
        # The sandbox died or refused mid-run: the command never finished, so it is the runner's failure.
        log.warning(f"{LogTag.SANDBOX} connector sandbox failed mid-run", error=str(error))
        raise RunnerNotReadyError(
            failed_before_call(
                RunOutcome.RUNNER_UNAVAILABLE, f"E2B sandbox failed mid-run: {error}", started
            )
        ) from error
    finally:
        await sandbox.kill()


async def _make_private(sandbox: AsyncSandbox, files: tuple[RunnerFile, ...]) -> None:
    """Leave the call's credential files owner-only, the way the CLI wrote them."""
    if not files:
        return
    # E2B writes 0644; a CLI that checks its store's mode (kapso wants 0600) refuses the file.
    paths = shlex.join(runner_path(f.path) for f in files)
    done = await _run_command(
        sandbox,
        f"chmod {_PRIVATE_FILE_MODE} {paths}",
        user=_CALL_USER,
        envs={},
        deadline_seconds=_CHMOD_TIMEOUT_SECONDS,
    )
    if done.exit_code != 0:
        raise SandboxException(
            f"could not make the call's credential files private: {done.stderr.text}"
        )


async def _install(sandbox: AsyncSandbox, request: RunRequest, started: float) -> None:
    if not request.install:
        return
    await sandbox.files.write(
        CONNECTOR_INSTALL_SCRIPT_PATH, install_script(request.install), user=_ROOT_USER
    )
    install = await _run_command(
        sandbox,
        f"bash {CONNECTOR_INSTALL_SCRIPT_PATH}",
        user=_ROOT_USER,
        envs={},
        deadline_seconds=CONNECTOR_INSTALL_TIMEOUT_SECONDS,
    )
    if install.timed_out:
        raise RunnerNotReadyError(
            failed_before_call(
                RunOutcome.INSTALL_FAILED,
                f"install did not finish within {CONNECTOR_INSTALL_TIMEOUT_SECONDS}s",
                started,
            )
        )
    if install.exit_code != 0:
        raise RunnerNotReadyError(install.result(RunOutcome.INSTALL_FAILED, started))


async def _call(sandbox: AsyncSandbox, request: RunRequest, started: float) -> RunResult:
    call = await _run_command(
        sandbox,
        shlex.join(request.argv) + " < /dev/null",
        user=_CALL_USER,
        envs=request.env,
        deadline_seconds=request.timeout_seconds,
    )
    if call.timed_out:
        call.stderr.add(f"\nthe call did not finish within {request.timeout_seconds}s")
        return call.result(RunOutcome.TIMEOUT, started)
    outcome = RunOutcome.OK if call.exit_code == 0 else RunOutcome.EXIT_NONZERO
    captured = None
    if request.capture_paths:
        try:
            captured = await capture(sandbox, request.capture_paths)
        except (CaptureLimitError, SandboxException, AuthenticationException) as error:
            # The call already ran: its result stands even when the stored login can't be refreshed from it.
            log.error(f"{LogTag.SANDBOX} connector capture failed", error=str(error))
    return call.result(outcome, started, captured)


async def capture(sandbox: AsyncSandbox, paths: tuple[str, ...]) -> CapturedFiles:
    """Read each ~/ file, or every file under each ~/ dir, the CLI wrote; a symlink is never followed."""
    found: list[tuple[str, bytes]] = []
    for path in paths:
        absolute = runner_path(path)
        if not await sandbox.files.exists(absolute, user=_CALL_USER):
            continue
        info = await sandbox.files.get_info(absolute, user=_CALL_USER)
        if info.symlink_target is not None:
            continue
        if info.type is FileType.FILE:
            entries = [absolute]
        elif info.type is FileType.DIR:
            listed = await sandbox.files.list(absolute, depth=_CAPTURE_DEPTH, user=_CALL_USER)
            # E2B reports a link by its target's type: only its symlink_target tells it apart.
            entries = [
                e.path for e in listed if e.type is FileType.FILE and e.symlink_target is None
            ]
        else:
            continue
        for entry in entries:
            content = await sandbox.files.read(entry, format="bytes", user=_CALL_USER)
            found.append((f"~/{posixpath.relpath(entry, SANDBOX_USER_HOME)}", bytes(content)))
    return kept_capture(found)


class _E2BLogin:
    """A login's commands in one E2B sandbox: each one's output arrives through its handle's callbacks."""

    def __init__(self, sandbox: AsyncSandbox, env: Mapping[str, str]) -> None:
        self._sandbox = sandbox
        self._env = dict(env)
        self._handle: AsyncCommandHandle | None = None
        self._output = LoginOutput()
        self._exit_code: int | None = None
        self._waiter: asyncio.Future[None] | None = None

    async def start(self, argv: tuple[str, ...]) -> None:
        output = LoginOutput()
        handle = await self._sandbox.commands.run(
            shlex.join(argv),
            background=True,
            envs=self._env,
            user=_CALL_USER,
            cwd=CONNECTOR_CALL_WORKDIR,
            stdin=True,
            timeout=_NO_SDK_TIMEOUT,
            on_stdout=output.add,
            on_stderr=output.add,
        )
        self._handle, self._output, self._exit_code = handle, output, None
        self._waiter = asyncio.ensure_future(self._wait(handle, output))

    async def _wait(self, handle: AsyncCommandHandle, output: LoginOutput) -> None:
        try:
            self._exit_code = (await handle.wait()).exit_code
        except CommandExitException as error:
            self._exit_code = error.exit_code
        finally:
            output.close()

    async def read(self, timeout: float) -> str | None:
        return await self._output.read(timeout)

    async def write(self, text: str) -> None:
        assert self._handle is not None  # pragma: no mutate
        await self._handle.send_stdin(text)

    @property
    def exit_code(self) -> int | None:
        return self._exit_code

    async def run_aside(self, argv: tuple[str, ...]) -> tuple[int, str]:
        try:
            done = await self._sandbox.commands.run(
                shlex.join(argv),
                envs=self._env,
                user=_CALL_USER,
                cwd=CONNECTOR_CALL_WORKDIR,
                timeout=CLI_LOGIN_ASIDE_TIMEOUT_SECONDS,
            )
        except CommandExitException as error:
            return error.exit_code, error.stdout + error.stderr
        return done.exit_code, done.stdout + done.stderr

    async def capture(self, paths: tuple[str, ...]) -> CapturedFiles:
        return await capture(self._sandbox, paths)

    def stop(self) -> None:
        if self._waiter is not None:
            self._waiter.cancel()


@dataclass(frozen=True)
class _Finished:
    """How one sandbox command ended; exit_code is None when it was killed at its deadline."""

    exit_code: int | None
    timed_out: bool
    stdout: CappedOutput
    stderr: CappedOutput

    def result(
        self, outcome: RunOutcome, started: float, captured: CapturedFiles | None = None
    ) -> RunResult:
        return run_result(outcome, self.exit_code, self.stdout, self.stderr, started, captured)


async def _run_command(
    sandbox: AsyncSandbox,
    command: str,
    *,
    user: str,
    envs: Mapping[str, str],
    deadline_seconds: int,
) -> _Finished:
    """Run a command to its end, killing it at the deadline or once its output passes the cap."""
    stdout, stderr = CappedOutput(), CappedOutput()
    cap_reached = asyncio.Event()
    handle = await sandbox.commands.run(
        command,
        background=True,
        envs=dict(envs),
        user=user,
        cwd=CONNECTOR_CALL_WORKDIR,
        timeout=_NO_SDK_TIMEOUT,
        on_stdout=_Collector(stdout, cap_reached),
        on_stderr=_Collector(stderr, cap_reached),
    )
    finished = asyncio.ensure_future(handle.wait())
    cap_hit = asyncio.ensure_future(cap_reached.wait())
    try:
        done, _ = await asyncio.wait(
            {finished, cap_hit}, timeout=deadline_seconds, return_when=asyncio.FIRST_COMPLETED
        )
        if not finished.done():
            await handle.kill()
            await asyncio.wait({finished})
    finally:
        cap_hit.cancel()
    timed_out = not done
    try:
        exit_code = finished.result().exit_code
    except CommandExitException as error:
        exit_code = error.exit_code
    return _Finished(None if timed_out else exit_code, timed_out, stdout, stderr)


class _Collector:
    """An output callback that keeps its stream and signals once the stream passes the cap."""

    def __init__(self, stream: CappedOutput, cap_reached: asyncio.Event) -> None:
        self._stream = stream
        self._cap_reached = cap_reached

    def __call__(self, text: str) -> None:
        self._stream.add(text)
        if self._stream.capped:
            self._cap_reached.set()
