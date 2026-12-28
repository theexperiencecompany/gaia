"""GAIA Cloud's connector runner: one fresh E2B sandbox per call or login, killed when it ends.

The install runs in a sandbox of its own that reaches only the registries and download
hosts (any host for a script install), with no secret present. It is kept as a snapshot
(install_cache) once every process it started is killed, since a snapshot keeps running
processes, and is then killed itself. The call always starts in a fresh sandbox, from that
snapshot, its egress narrowed to the call's hosts from creation. E2B matches "*.domain" in
allow_out against subdomains only, so the apex needs its own entry.
"""

import asyncio
from collections.abc import AsyncGenerator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
import posixpath
import shlex
import time

from e2b import AsyncSandbox, AuthenticationException, CommandExitException, SandboxException
from e2b.sandbox.filesystem.filesystem import EntryInfo, FileType, WriteEntry
from e2b.sandbox.network import ALL_TRAFFIC
from e2b.sandbox.sandbox_api import SandboxNetworkOpts
from e2b.sandbox_async.commands.command_handle import AsyncCommandHandle

from app.constants.connectors import (
    CLI_LOGIN_ASIDE_TIMEOUT_SECONDS,
    CONNECTOR_E2B_PURPOSE,
    CONNECTOR_E2B_TEMPLATE,
    CONNECTOR_INSTALL_SCRIPT_PATH,
    CONNECTOR_INSTALL_TIMEOUT_SECONDS,
)
from app.constants.log_tags import LogTag
from app.constants.sandbox import SANDBOX_USER_HOME
from app.services.connectors import install_cache
from app.services.connectors.install import install_script
from app.services.connectors.runner import (
    CONNECTOR_CALL_WORKDIR,
    CappedOutput,
    CapturedFiles,
    LoginOutput,
    RunnerFile,
    RunnerKind,
    RunnerNotReadyError,
    RunOutcome,
    RunRequest,
    RunResult,
    call_finished,
    capture_or_log,
    check_capture_sizes,
    failed_before_call,
    install_timed_out,
    run_result,
    runner_path,
)
from app.services.sandbox.lifecycle import E2BAccess, resolved_e2b_access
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
_LIST_PROCESSES = "cd /proc && echo [0-9]*"
_PROCESS_COMMAND_TIMEOUT_SECONDS = 30
# Kernel threads are kthreadd's children: a kill never reaches them, so the reaper skips them.
_KTHREADD_PID = 2
# A process forking as fast as it is killed outlives this many passes, and fails the install.
_REAP_PASSES = 5
_REAP_PAUSE_SECONDS = 0.2


class E2BConnectorRunner:
    """Run each connector call, or one login, in its own throwaway E2B sandbox."""

    kind = RunnerKind.E2B

    async def run(self, request: RunRequest) -> RunResult:
        started = time.monotonic()
        try:
            async with _prepared(request, started) as sandbox:
                return await _call(sandbox, request, started)
        except RunnerNotReadyError as error:
            return error.result

    @asynccontextmanager
    async def login(self, request: RunRequest) -> AsyncGenerator["_E2BLogin"]:
        started = time.monotonic()
        async with _prepared(request, started) as sandbox:
            session = _E2BLogin(
                sandbox, request.env, await _start(sandbox, request.env, request.argv)
            )
            try:
                yield session
            finally:
                session.stop()


async def _create(
    access: E2BAccess, template: str, request: RunRequest, reach: tuple[str, ...] | None
) -> AsyncSandbox:
    """Create a sandbox that reaches only these hosts, with the call's workdir; None leaves its network open."""
    network: SandboxNetworkOpts | None = (
        None if reach is None else {"allow_out": sorted(reach), "deny_out": [ALL_TRAFFIC]}
    )
    sandbox = await AsyncSandbox.create(
        template=template,
        timeout=request.lifetime_seconds,
        api_key=access.api_key,
        domain=access.domain,
        metadata={"purpose": CONNECTOR_E2B_PURPOSE},
        network=network,
    )
    await sandbox.files.make_dir(CONNECTOR_CALL_WORKDIR, user=_CALL_USER)
    return sandbox


async def _from_snapshot(
    access: E2BAccess, cache_key: str, request: RunRequest
) -> AsyncSandbox | None:
    """Start from the cached install, egress already narrowed; None when there is none to use."""
    snapshot = await install_cache.lookup(cache_key)
    if snapshot is None:
        return None
    try:
        sandbox = await _create(access, snapshot, request, request.call_hosts)
    except SandboxException as error:
        log.error(
            f"{LogTag.SANDBOX} connector install snapshot unusable; installing afresh",
            snapshot=snapshot,
            error=str(error),
        )
        await install_cache.drop(cache_key, snapshot, access)
        return None
    await install_cache.touch(cache_key, snapshot)
    return sandbox


@dataclass(frozen=True)
class _Install:
    """One request's install: its script and the key its snapshot is cached under."""

    script: str
    cache_key: str


async def _installed(
    access: E2BAccess, install: _Install, request: RunRequest, started: float
) -> str:
    """Install in a sandbox of its own, never the call's, and return the snapshot the call starts from."""
    # A script's downloads are its own: its install phase has no allowlist.
    reach = None if request.install_open else (*request.install_hosts, *request.call_hosts)
    sandbox = await _create(access, CONNECTOR_E2B_TEMPLATE, request, reach)
    try:
        baseline = await _process_ids(sandbox)
        await _run_install(sandbox, install.script, started)
        await _stop_strays(sandbox, baseline, started)
        snapshot = await sandbox.create_snapshot()
    finally:
        await _kill_or_log(sandbox)
    return await install_cache.store(install.cache_key, snapshot.snapshot_id, access)


async def _call_sandbox(access: E2BAccess, request: RunRequest, started: float) -> AsyncSandbox:
    """Create the sandbox a call or login runs in, egress narrowed to call_hosts from creation."""
    template = CONNECTOR_E2B_TEMPLATE
    if request.install:
        script = install_script(request.install)
        install = _Install(script, install_cache.snapshot_key(access.domain, template, script))
        cached = await _from_snapshot(access, install.cache_key, request)
        log.set_ns("connector", install_cached=cached is not None)
        if cached is not None:
            return cached
        template = await _installed(access, install, request, started)
    return await _create(access, template, request, request.call_hosts)


@asynccontextmanager
async def _prepared(request: RunRequest, started: float) -> AsyncGenerator[AsyncSandbox]:
    """Yield a fresh call sandbox: the install done, egress narrowed to call_hosts and the files written."""
    access = await resolved_e2b_access()
    if access is None:
        raise RunnerNotReadyError(
            failed_before_call(
                RunOutcome.RUNNER_UNAVAILABLE, "no E2B API key is configured", started
            )
        )
    try:
        sandbox = await _call_sandbox(access, request, started)
    except (SandboxException, AuthenticationException) as error:
        log.warning(f"{LogTag.SANDBOX} connector sandbox setup failed", error=str(error))
        raise RunnerNotReadyError(
            failed_before_call(
                RunOutcome.RUNNER_UNAVAILABLE, f"E2B sandbox setup failed: {error}", started
            )
        ) from error
    try:
        if request.files:
            await sandbox.files.write_files(
                [WriteEntry(path=runner_path(f.path), data=f.content) for f in request.files],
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
        await _kill_or_log(sandbox)


async def _kill_or_log(sandbox: AsyncSandbox) -> None:
    """Kill a sandbox on the way out, without masking the call's own result; its timeout ends a missed one."""
    try:
        await sandbox.kill()
    except (SandboxException, AuthenticationException) as error:
        log.error(f"{LogTag.SANDBOX} connector sandbox not killed", error=str(error))


async def _process_ids(sandbox: AsyncSandbox) -> str:
    """Return the ids of the processes the sandbox runs before the install, space-separated."""
    listed = await _run_command(
        sandbox,
        _LIST_PROCESSES,
        user=_ROOT_USER,
        envs={},
        deadline_seconds=_PROCESS_COMMAND_TIMEOUT_SECONDS,
    )
    if listed.exit_code != 0:
        raise SandboxException(f"could not list the sandbox's processes: {listed.stderr.text}")
    return listed.stdout.text.strip()


async def _stop_strays(sandbox: AsyncSandbox, baseline: str, started: float) -> None:
    """Kill every process the install left running, so its snapshot resumes none of them."""
    stopped = await _run_command(
        sandbox,
        stray_reaper(baseline),
        user=_ROOT_USER,
        envs={},
        deadline_seconds=_PROCESS_COMMAND_TIMEOUT_SECONDS,
    )
    if stopped.exit_code != 0:
        raise RunnerNotReadyError(
            failed_before_call(
                RunOutcome.INSTALL_FAILED,
                "the install left processes running that could not be stopped",
                started,
            )
        )


def stray_reaper(baseline: str) -> str:
    """Return the bash that kills every process but baseline's, kernel threads' and its own.

    Its scan uses builtins only, so it never meets a child of its own; it exits 1 when strays outlive every pass.
    """
    return f"""keep=" {baseline} $$ "
for _ in {{1..{_REAP_PASSES}}}; do
  strays=()
  for dir in /proc/[0-9]*; do
    pid=${{dir#/proc/}}
    [[ $keep == *" $pid "* ]] && continue
    read -r stat 2>/dev/null < "$dir/stat" || continue
    read -ra fields <<< "${{stat##*) }}"
    [[ ${{fields[1]}} == {_KTHREADD_PID} ]] && continue
    strays+=("$pid")
  done
  (( ${{#strays[@]}} == 0 )) && exit 0
  kill -KILL "${{strays[@]}}" 2>/dev/null
  sleep {_REAP_PAUSE_SECONDS}
done
exit 1
"""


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


async def _run_install(sandbox: AsyncSandbox, script: str, started: float) -> None:
    """Run the install script as root."""
    await sandbox.files.write(CONNECTOR_INSTALL_SCRIPT_PATH, script, user=_ROOT_USER)
    install = await _run_command(
        sandbox,
        f"bash {CONNECTOR_INSTALL_SCRIPT_PATH}",
        user=_ROOT_USER,
        envs={},
        deadline_seconds=CONNECTOR_INSTALL_TIMEOUT_SECONDS,
    )
    if install.timed_out:
        raise RunnerNotReadyError(install_timed_out(CONNECTOR_INSTALL_TIMEOUT_SECONDS, started))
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
    captured = None
    # A call killed at its deadline may already have rotated its login: keep the new one.
    if request.capture_paths:
        captured = await capture_or_log(
            capture(sandbox, request.capture_paths), (SandboxException, AuthenticationException)
        )
    return call_finished(call.exit_code, call.stdout, call.stderr, request, started, captured)


async def capture(sandbox: AsyncSandbox, paths: tuple[str, ...]) -> CapturedFiles:
    """Read each ~/ file, or every file under each ~/ dir, the CLI wrote; a symlink is never followed."""
    # By path: two capture paths may overlap.
    entries: dict[str, EntryInfo] = {}
    for path in paths:
        absolute = runner_path(path)
        if not await sandbox.files.exists(absolute, user=_CALL_USER):
            continue
        info = await sandbox.files.get_info(absolute, user=_CALL_USER)
        if info.symlink_target is not None:
            continue
        if info.type is FileType.FILE:
            entries[absolute] = info
        elif info.type is FileType.DIR:
            listed = await sandbox.files.list(absolute, depth=_CAPTURE_DEPTH, user=_CALL_USER)
            # E2B reports a link by its target's type: only its symlink_target tells it apart.
            entries.update(
                {e.path: e for e in listed if e.type is FileType.FILE and e.symlink_target is None}
            )
    check_capture_sizes([entry.size for entry in entries.values()])
    captured: CapturedFiles = {}
    for absolute in entries:
        content = await sandbox.files.read(absolute, format="bytes", user=_CALL_USER)
        captured[f"~/{posixpath.relpath(absolute, SANDBOX_USER_HOME)}"] = bytes(content)
    return captured


class _LoginCommand:
    """One of a login's commands: its handle, its output as it arrives, and its exit code once it ends."""

    def __init__(self, handle: AsyncCommandHandle, output: LoginOutput) -> None:
        self.handle = handle
        self.output = output
        self.exit_code: int | None = None
        self._waiter = asyncio.ensure_future(self._wait())

    async def _wait(self) -> None:
        try:
            self.exit_code = (await self.handle.wait()).exit_code
        except CommandExitException as error:
            self.exit_code = error.exit_code
        finally:
            self.output.close()

    def stop(self) -> None:
        self._waiter.cancel()


async def _start(
    sandbox: AsyncSandbox, env: Mapping[str, str], argv: tuple[str, ...]
) -> _LoginCommand:
    """Start one login command with stdin open."""
    output = LoginOutput()
    handle = await sandbox.commands.run(
        shlex.join(argv),
        background=True,
        envs=dict(env),
        user=_CALL_USER,
        cwd=CONNECTOR_CALL_WORKDIR,
        stdin=True,
        timeout=_NO_SDK_TIMEOUT,
        on_stdout=output.add,
        on_stderr=output.add,
    )
    return _LoginCommand(handle, output)


class _E2BLogin:
    """A login's commands in one E2B sandbox, one current command at a time."""

    def __init__(self, sandbox: AsyncSandbox, env: Mapping[str, str], first: _LoginCommand) -> None:
        self._sandbox = sandbox
        self._env = dict(env)
        self._current = first

    async def start(self, argv: tuple[str, ...]) -> None:
        self._current = await _start(self._sandbox, self._env, argv)

    async def read(self, timeout: float) -> str | None:
        return await self._current.output.read(timeout)

    async def write(self, text: str) -> None:
        await self._current.handle.send_stdin(text)

    @property
    def exit_code(self) -> int | None:
        return self._current.exit_code

    async def run_aside(self, argv: tuple[str, ...]) -> tuple[int | None, str]:
        done = await _run_command(
            self._sandbox,
            shlex.join(argv),
            user=_CALL_USER,
            envs=self._env,
            deadline_seconds=CLI_LOGIN_ASIDE_TIMEOUT_SECONDS,
        )
        return done.exit_code, done.stdout.text + done.stderr.text

    async def capture(self, paths: tuple[str, ...]) -> CapturedFiles:
        return await capture(self._sandbox, paths)

    def stop(self) -> None:
        self._current.stop()


@dataclass(frozen=True)
class _Finished:
    """How one sandbox command ended; exit_code is None when it was killed at its deadline."""

    exit_code: int | None
    timed_out: bool
    stdout: CappedOutput
    stderr: CappedOutput

    def result(self, outcome: RunOutcome, started: float) -> RunResult:
        return run_result(outcome, self.exit_code, self.stdout, self.stderr, started)


async def _run_command(
    sandbox: AsyncSandbox,
    command: str,
    *,
    user: str,
    envs: Mapping[str, str],
    deadline_seconds: float,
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
