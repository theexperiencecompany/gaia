"""Self-host's connector runner: one fresh local docker container per call, removed when it ends.

The install phase happens once per package set: an install container from the local
sandbox image runs the install script behind its own egress proxy, which reaches only
the registries and download hosts, and is committed as the call image. The image is
tagged by the hash of everything baked into it, so a call reuses it and an edit to any
input builds a new one.
"""

import asyncio
from collections import defaultdict
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager
import hashlib
import io
from pathlib import Path
import posixpath
import shlex
import tarfile
import time
import uuid

from app.config.settings import settings
from app.constants.connectors import (
    CONNECTOR_DOCKER_CONTAINER_PREFIX,
    CONNECTOR_DOCKER_CPUS,
    CONNECTOR_DOCKER_EXPIRES_LABEL,
    CONNECTOR_DOCKER_IMAGE_REPOSITORY,
    CONNECTOR_DOCKER_LABEL,
    CONNECTOR_DOCKER_MEMORY_LIMIT,
    CONNECTOR_DOCKER_PIDS_LIMIT,
    CONNECTOR_DOCKER_USED_REPOSITORY,
    CONNECTOR_DOCKER_USER,
    CONNECTOR_INSTALL_CACHE_RETENTION_DAYS,
    CONNECTOR_INSTALL_TIMEOUT_SECONDS,
    CONNECTOR_RUNNER_SLACK_SECONDS,
    CONNECTOR_SIM_CA_ENV,
    CONNECTOR_SIM_CA_MOUNT,
)
from app.constants.log_tags import LogTag
from app.constants.sandbox import SANDBOX_USER_HOME
from app.models.connector_packages import (
    InstallPackage,
)
from app.services.connectors import scripts
from app.services.connectors.docker_egress import (
    EgressProxy,
    EgressRules,
    egress_proxy,
    expiry_labels,
    sweep_expired,
)
from app.services.connectors.install import install_is_open, install_script
from app.services.connectors.rest_helper import REST_HELPER_PATH, REST_HELPER_SOURCE
from app.services.connectors.runner import (
    CONNECTOR_CALL_WORKDIR,
    CappedOutput,
    CapturedFiles,
    CaptureLimitError,
    LoginOutput,
    RunnerKind,
    RunnerNotReadyError,
    RunOutcome,
    RunRequest,
    RunResult,
    capped,
    failed_before_call,
    home_relative,
    kept_capture,
    run_result,
    runner_path,
)
from app.services.connectors.scripts import docker_entrypoint
from app.services.connectors.scripts.docker_entrypoint import encode_payload, payload_file
from app.services.sandbox.local_sandbox import (
    LOCAL_SANDBOX_IMAGE,
    LocalSandboxError,
    ensure_sandbox_image,
    ensure_sandbox_network,
    pump_stream,
    run_docker,
    spawn_process,
)
from shared.py.wide_events import log

_IMAGE_LIB_DIR = "/usr/local/lib/gaia-connector"
_ENTRYPOINT_PATH = f"{_IMAGE_LIB_DIR}/entrypoint.py"
_ENTRYPOINT_SOURCE = Path(docker_entrypoint.__file__).read_text(encoding="utf-8")
_NODE_PROXY_FILE = Path(scripts.__file__).with_name("node_proxy.cjs")
_NODE_PROXY_PATH = f"{_IMAGE_LIB_DIR}/{_NODE_PROXY_FILE.name}"
_NODE_PROXY_SOURCE = _NODE_PROXY_FILE.read_text(encoding="utf-8")
# Calls and logins run the preload; the install container that builds the image does not have it yet.
_NODE_OPTIONS_ENV = f"NODE_OPTIONS=--require {_NODE_PROXY_PATH}"
_ENTRYPOINT_ARGV = ("python3", _ENTRYPOINT_PATH)
# The install container ran `bash -s`; the committed image keeps its base's command instead.
_IMAGE_CMD = 'CMD ["python3"]'
_UID, _GID = CONNECTOR_DOCKER_USER.split(":")
_RUN_AS = "user"
# Node CLIs (heroku) read the user's passwd entry; the call's uid needs one. The workdir is
# the call's own, since docker would create it root-owned.
_CALL_USER_SETUP = (
    f"groupadd --gid {_GID} {_RUN_AS} && useradd --uid {_UID} --gid {_GID} "
    f"--home-dir {SANDBOX_USER_HOME} --no-create-home --shell /bin/sh {_RUN_AS} && "
    f"install -d --owner {_UID} --group {_GID} {CONNECTOR_CALL_WORKDIR}\n"
)

# Any bytes, not None, make spawn_process pipe stdin; none of them are written.
_OPEN_STDIN = b""  # pragma: no mutate
# What docker cp prints for a path the container never wrote.
_NO_SUCH_PATH = "Could not find the file"
_SECONDS_PER_DAY = 86_400

_build_locks: dict[str, asyncio.Lock] = {}
_sweep_lock = asyncio.Lock()
_swept = asyncio.Event()


class DockerConnectorRunner:
    """Run each connector call in its own throwaway local container, reaching only call_hosts.

    The container's only way out is its own egress proxy (see docker_egress).
    """

    kind = RunnerKind.DOCKER

    async def run(self, request: RunRequest) -> RunResult:
        started = time.monotonic()
        try:
            image = await _ready_image(request, started)
        except RunnerNotReadyError as error:
            return error.result
        return await _call(image, request, started)

    @asynccontextmanager
    async def login(self, request: RunRequest) -> AsyncIterator["_DockerLogin"]:
        started = time.monotonic()
        image = await _ready_image(request, started)
        name = f"{CONNECTOR_DOCKER_CONTAINER_PREFIX}login-{uuid.uuid4().hex[:12]}"
        # The container only holds the login's home; each of its commands is a docker exec.
        keep_alive = ("sleep", str(request.timeout_seconds + CONNECTOR_RUNNER_SLACK_SECONDS))
        lifetime = CONNECTOR_INSTALL_TIMEOUT_SECONDS + request.timeout_seconds
        try:
            async with egress_proxy(
                name, _call_rules(request), lifetime_seconds=lifetime
            ) as egress:
                try:
                    await _start_detached(
                        _run_argv(name, image, keep_alive, egress, lifetime, detach=True)
                    )
                    # Writes the login's files into the home its commands share, once egress is up.
                    await _docker_or_raise(
                        "exec",
                        "--interactive",
                        name,
                        *_ENTRYPOINT_ARGV,
                        "true",
                        stdin=_payload(request),
                    )
                    session = _DockerLogin(name, request.env)
                    await session.start(request.argv)
                    try:
                        yield session
                    finally:
                        await session.stop()
                finally:
                    await _remove_or_log(name)
        except LocalSandboxError as error:
            raise RunnerNotReadyError(
                failed_before_call(
                    RunOutcome.RUNNER_UNAVAILABLE,
                    f"connector egress proxy failed: {error}",
                    started,
                )
            ) from error


async def _ready_image(request: RunRequest, started: float) -> str:
    """Return the call image with the install baked in, building it on first use."""
    try:
        await ensure_sandbox_image()
        await ensure_sandbox_network()
        await _sweep_once()
    except (LocalSandboxError, FileNotFoundError) as error:
        raise RunnerNotReadyError(
            failed_before_call(
                RunOutcome.RUNNER_UNAVAILABLE, f"local docker is unavailable: {error}", started
            )
        ) from error
    image = connector_image(request.install)
    build_failed = await _ensure_image(image, request, started)
    if build_failed is not None:
        raise RunnerNotReadyError(build_failed)
    await _mark_used(image)
    return image


async def _sweep_once() -> None:
    """Sweep what an earlier, crashed process left behind, once per process."""
    async with _sweep_lock:
        if _swept.is_set():
            return
        await sweep_expired()
        await _remove_unused_images()
        _swept.set()


def _digest_of(image: str) -> str:
    return image.removeprefix(f"{CONNECTOR_DOCKER_IMAGE_REPOSITORY}:")


def _used_tag(image: str, day: int) -> str:
    return f"{CONNECTOR_DOCKER_USED_REPOSITORY}:{_digest_of(image)}-{day}"


async def _mark_used(image: str) -> None:
    """Tag the image with today's date, the last-use record the sweep prunes by."""
    await _docker_or_raise("tag", image, _used_tag(image, _today()))


def _today() -> int:
    return int(time.time() // _SECONDS_PER_DAY)  # pragma: no mutate — int floors / too


async def _image_refs(*filters: str, repository: str | None = None) -> list[str]:
    rc, stdout, stderr = await run_docker(
        "image",
        "ls",
        *([repository] if repository else []),
        *filters,
        "--format",
        "{{.Repository}}:{{.Tag}}",
    )
    if rc != 0:
        raise LocalSandboxError(f"docker image ls failed: {stderr.strip()}")
    return stdout.decode().split()


def _split_use_tag(ref: str) -> tuple[str, int]:
    """Return the image digest and the day a use tag records."""
    tag = ref.removeprefix(f"{CONNECTOR_DOCKER_USED_REPOSITORY}:")
    digest, _, day = tag.rpartition("-")
    return digest, int(day)


async def _remove_unused_images() -> None:
    """Remove the call images no call has used within the retention window.

    docker's own prune filters by build time, which would drop an image in daily use.
    An image with no use tag predates this record and is removed too; the next call rebuilds it.
    """
    # The label filter matches every tag of an image, the use tags among them.
    images = [
        ref
        for ref in await _image_refs("--filter", f"label={CONNECTOR_DOCKER_LABEL}=image")
        if ref.startswith(f"{CONNECTOR_DOCKER_IMAGE_REPOSITORY}:")
    ]
    use_tags = await _image_refs(repository=CONNECTOR_DOCKER_USED_REPOSITORY)
    last_used: defaultdict[str, int] = defaultdict(int)
    for ref in use_tags:
        digest, day = _split_use_tag(ref)
        last_used[digest] = max(last_used[digest], day)
    cutoff = _today() - CONNECTOR_INSTALL_CACHE_RETENTION_DAYS
    for image in images:
        digest = _digest_of(image)
        if last_used[digest] >= cutoff:
            continue
        # An image carrying a tag is only untagged, so its use tags go first.
        for ref in use_tags:
            if _split_use_tag(ref)[0] == digest:
                await _docker_or_raise("image", "rm", ref)
        # No -f: an image a running call holds stays, and goes at a later sweep.
        rc, _, stderr = await run_docker("image", "rm", image)
        if rc != 0:
            log.warning(
                f"{LogTag.SANDBOX} connector image not removed", image=image, error=stderr.strip()
            )


def connector_image(packages: tuple[InstallPackage, ...]) -> str:
    """Return the image tag a package set's calls run in."""
    digest = hashlib.sha256(_image_inputs(packages)).hexdigest()
    return f"{CONNECTOR_DOCKER_IMAGE_REPOSITORY}:{digest[:12]}"


def _image_script(packages: tuple[InstallPackage, ...]) -> str:
    """Return what the install container runs as root: the call user's passwd entry, then the install."""
    return _CALL_USER_SETUP + install_script(packages)


def _image_inputs(packages: tuple[InstallPackage, ...]) -> bytes:
    """Return everything baked into a call image, so its hash names the image."""
    return "\0".join(  # pragma: no mutate — any separator names the same inputs
        (
            LOCAL_SANDBOX_IMAGE,
            _image_script(packages),
            _ENTRYPOINT_SOURCE,
            _NODE_PROXY_SOURCE,
            REST_HELPER_SOURCE,
        )
    ).encode()


def _helpers_tar() -> bytes:
    """Return the tar docker cp unpacks at /: the call entrypoint, the Node preload and the REST helper."""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as tar:
        for path, text in (
            (_ENTRYPOINT_PATH, _ENTRYPOINT_SOURCE),
            (_NODE_PROXY_PATH, _NODE_PROXY_SOURCE),
            (REST_HELPER_PATH, REST_HELPER_SOURCE),
        ):
            data = text.encode()
            # Strips the same leading /.
            info = tarfile.TarInfo(name=path.lstrip("/"))  # pragma: no mutate
            info.size = len(data)
            info.mode = 0o644
            tar.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


async def _ensure_image(image: str, request: RunRequest, started: float) -> RunResult | None:
    """Build the call image unless it exists; None when it is ready, else the install failure."""
    # A shared key only serializes builds.
    async with _build_locks.setdefault(image, asyncio.Lock()):  # pragma: no mutate
        rc, _, _ = await run_docker("image", "inspect", "--format", "{{.Id}}", image)
        if rc == 0:
            return None
        name = f"{CONNECTOR_DOCKER_CONTAINER_PREFIX}install-{uuid.uuid4().hex[:12]}"
        try:
            async with egress_proxy(
                name,
                EgressRules(
                    request.install_hosts,
                    plain_http=True,
                    any_public_host=install_is_open(request.install),
                ),
                lifetime_seconds=CONNECTOR_INSTALL_TIMEOUT_SECONDS,
            ) as egress:
                failed = await _install(name, request.install, egress, started)
            if failed is not None:
                return failed
            await _docker_or_raise("cp", "-", f"{name}:/", stdin=_helpers_tar())
            await _docker_or_raise(
                "commit",
                "--change",
                f"LABEL {CONNECTOR_DOCKER_LABEL}=image",
                "--change",
                f"LABEL {CONNECTOR_DOCKER_EXPIRES_LABEL}=",
                "--change",
                _IMAGE_CMD,
                name,
                image,
            )
        except LocalSandboxError as error:
            return failed_before_call(
                RunOutcome.RUNNER_UNAVAILABLE, f"connector image build failed: {error}", started
            )
        finally:
            await run_docker("rm", "--force", name)
        log.info(f"{LogTag.SANDBOX} built a connector image", image=image)
        return None


async def _install(
    name: str, packages: tuple[InstallPackage, ...], egress: EgressProxy, started: float
) -> RunResult | None:
    """Run the install script as root in a container whose only way out is the install proxy.

    The proxy env is exported by the script itself, so the committed image never carries it.
    """
    exports = "".join(f"export {key}={shlex.quote(value)}\n" for key, value in egress.env.items())
    script = (exports + _image_script(packages)).encode()
    proc = await spawn_process(
        [
            "docker",
            "run",
            "--interactive",
            "--name",
            name,
            *expiry_labels("install", CONNECTOR_INSTALL_TIMEOUT_SECONDS),
            "--network",
            egress.network,
            LOCAL_SANDBOX_IMAGE,
            "bash",
            "-s",
        ],
        stdin=script,
    )
    try:
        async with asyncio.timeout(CONNECTOR_INSTALL_TIMEOUT_SECONDS):
            stdout, stderr = await proc.communicate(script)
    except TimeoutError:
        proc.kill()
        await proc.wait()
        return failed_before_call(
            RunOutcome.INSTALL_FAILED,
            f"install did not finish within {CONNECTOR_INSTALL_TIMEOUT_SECONDS}s",
            started,
        )
    if proc.returncode != 0:
        return run_result(
            RunOutcome.INSTALL_FAILED,
            proc.returncode,
            capped(stdout.decode(errors="replace")),
            capped(stderr.decode(errors="replace")),
            started,
        )
    return None


async def _docker_or_raise(*args: str, stdin: bytes | None = None) -> None:
    rc, _, stderr = await run_docker(*args, stdin=stdin)
    if rc != 0:
        raise LocalSandboxError(f"docker {args[0]} failed: {stderr.strip()}")


def _run_argv(
    name: str,
    image: str,
    command: tuple[str, ...],
    egress: EgressProxy,
    lifetime_seconds: int,
    *,
    detach: bool = False,
) -> list[str]:
    """Return the docker run for one call or login; the container stays after it exits, for its capture."""
    egress_env = [arg for key, value in egress.env.items() for arg in ("--env", f"{key}={value}")]
    return [
        "docker",
        "run",
        # A call reads its payload on stdin; a login's keep-alive reads nothing.
        "--detach" if detach else "--interactive",
        "--name",
        name,
        *expiry_labels("call", lifetime_seconds),
        "--network",
        egress.network,
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges",
        "--pids-limit",
        str(CONNECTOR_DOCKER_PIDS_LIMIT),
        "--memory",
        CONNECTOR_DOCKER_MEMORY_LIMIT,
        "--memory-swap",
        CONNECTOR_DOCKER_MEMORY_LIMIT,
        "--cpus",
        CONNECTOR_DOCKER_CPUS,
        "--user",
        CONNECTOR_DOCKER_USER,
        "--workdir",
        CONNECTOR_CALL_WORKDIR,
        "--env",
        f"HOME={SANDBOX_USER_HOME}",
        *egress_env,
        "--env",
        _NODE_OPTIONS_ENV,
        *_sim_ca_args(),
        "--init",
        image,
        *command,
    ]


def _call_rules(request: RunRequest) -> EgressRules:
    """Return what a call or login may reach: its hosts, the user's own only at public addresses.

    The provider simulator (dev or test only) answers at a private address, so its runs skip that guard.
    """
    guarded = () if settings.CONNECTOR_SIM_CA_PATH else request.user_hosts
    return EgressRules(request.call_hosts, public_only=guarded)


def _sim_ca_args() -> list[str]:
    """Mount the provider simulator's CA and point every TLS client at it; nothing outside a dev or test run."""
    if not settings.CONNECTOR_SIM_CA_PATH:
        return []
    trust = [
        arg
        for name in CONNECTOR_SIM_CA_ENV
        for arg in ("--env", f"{name}={CONNECTOR_SIM_CA_MOUNT}")
    ]
    return ["--volume", f"{settings.CONNECTOR_SIM_CA_PATH}:{CONNECTOR_SIM_CA_MOUNT}:ro", *trust]


async def _call(image: str, request: RunRequest, started: float) -> RunResult:
    """Run argv in a fresh container behind its own egress proxy, both removed when it ends."""
    name = f"{CONNECTOR_DOCKER_CONTAINER_PREFIX}{uuid.uuid4().hex[:12]}"
    try:
        async with egress_proxy(
            name, _call_rules(request), lifetime_seconds=request.timeout_seconds
        ) as egress:
            return await _run_container(name, image, request, egress, started)
    except LocalSandboxError as error:
        return failed_before_call(
            RunOutcome.RUNNER_UNAVAILABLE, f"connector egress proxy failed: {error}", started
        )


async def _run_container(
    name: str, image: str, request: RunRequest, egress: EgressProxy, started: float
) -> RunResult:
    """Run argv in a fresh container, read back its capture paths, and remove it."""
    payload = _payload(request)
    proc = await spawn_process(
        _run_argv(
            name,
            image,
            (*_ENTRYPOINT_ARGV, *request.argv),
            egress,
            request.timeout_seconds,
        ),
        stdin=payload,
    )
    # spawn_process pipes stdin when given bytes, and always pipes both output streams.
    assert proc.stdin and proc.stdout and proc.stderr  # pragma: no mutate
    stdout, stderr = CappedOutput(), CappedOutput()
    cap_reached = asyncio.Event()
    pumps = [
        asyncio.create_task(pump_stream(proc.stdout, _keep_until_cap(stdout, cap_reached))),
        asyncio.create_task(pump_stream(proc.stderr, _keep_until_cap(stderr, cap_reached))),
    ]
    exited = asyncio.create_task(proc.wait())
    cap_hit = asyncio.create_task(cap_reached.wait())
    try:
        await _feed(proc.stdin, payload)
        done, _ = await asyncio.wait(
            {exited, cap_hit}, timeout=request.timeout_seconds, return_when=asyncio.FIRST_COMPLETED
        )
        timed_out = not done
        if not exited.done():
            await _remove(name)
        exit_code = await exited
        await asyncio.gather(*pumps)
        captured = None
        if not timed_out and request.capture_paths:
            captured = await _capture_or_log(name, request.capture_paths)
    finally:
        cap_hit.cancel()
        if proc.returncode is None:
            proc.kill()
        await _remove_or_log(name)
    if timed_out:
        stderr.add(f"\nthe call did not finish within {request.timeout_seconds}s")
        return run_result(RunOutcome.TIMEOUT, None, stdout, stderr, started)
    outcome = RunOutcome.OK if exit_code == 0 else RunOutcome.EXIT_NONZERO
    return run_result(outcome, exit_code, stdout, stderr, started, captured)


async def _feed(stdin: asyncio.StreamWriter, payload: bytes) -> None:
    """Hand the entrypoint its payload, then EOF."""
    try:
        stdin.write(payload)
        await stdin.drain()
    except (BrokenPipeError, ConnectionResetError):
        # docker run exited before reading it; its exit code and stderr say why.
        return
    finally:
        stdin.close()


def _payload(request: RunRequest) -> bytes:
    return encode_payload(
        request.env, (payload_file(runner_path(f.path), f.content) for f in request.files)
    ).encode()


async def _start_detached(argv: list[str]) -> None:
    """Start a container in the background."""
    proc = await spawn_process(argv)
    _, stderr = await proc.communicate()
    if proc.returncode != 0:
        raise LocalSandboxError(f"docker run failed: {stderr.decode(errors='replace').strip()}")


async def _capture_or_log(name: str, paths: tuple[str, ...]) -> CapturedFiles | None:
    try:
        return await capture(name, paths)
    except (CaptureLimitError, LocalSandboxError) as error:
        # The call already ran: its result stands even when the stored login can't be refreshed from it.
        log.error(f"{LogTag.SANDBOX} connector capture failed", error=str(error))
        return None


async def capture(name: str, paths: tuple[str, ...]) -> CapturedFiles:
    """Copy each ~/ file or dir out of a stopped container; a path it never wrote is skipped."""
    found: list[tuple[str, bytes]] = []
    for path in paths:
        relative = home_relative(path)
        rc, archive, stderr = await run_docker("cp", f"{name}:{SANDBOX_USER_HOME}/{relative}", "-")
        if rc != 0:
            if _NO_SUCH_PATH in stderr:
                continue
            raise LocalSandboxError(f"docker cp failed for {path}: {stderr.strip()}")
        parent = posixpath.dirname(relative)
        with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
            for member in tar.getmembers():
                extracted = tar.extractfile(member) if member.isreg() else None
                if extracted is not None:
                    found.append((f"~/{posixpath.join(parent, member.name)}", extracted.read()))
    return kept_capture(found)


class _DockerLogin:
    """A login's commands, each a docker exec into one container whose home they share."""

    def __init__(self, name: str, env: Mapping[str, str]) -> None:
        self._name = name
        # The login's env is plain (no secret), so it may sit in the host's argv.
        self._env_args = [arg for key, value in env.items() for arg in ("--env", f"{key}={value}")]
        # login() starts a command before anything reads these, so their first values are never seen.
        self._proc: asyncio.subprocess.Process | None = None  # pragma: no mutate
        self._output = LoginOutput()  # pragma: no mutate
        self._waiter: asyncio.Task[None] | None = None  # pragma: no mutate

    async def start(self, argv: tuple[str, ...]) -> None:
        proc = await spawn_process(
            ["docker", "exec", "--interactive", *self._env_args, self._name, *argv],
            stdin=_OPEN_STDIN,
        )
        # spawn_process pipes stdin when given bytes, and always pipes both output streams.
        assert proc.stdin and proc.stdout and proc.stderr  # pragma: no mutate
        output = LoginOutput()
        pumps = [
            asyncio.create_task(pump_stream(proc.stdout, output.add)),
            asyncio.create_task(pump_stream(proc.stderr, output.add)),
        ]
        self._proc, self._output = proc, output
        # Waiting on the pumps only orders the last chunk before the exit; no test can time that.
        self._waiter = asyncio.create_task(
            _drain_then_close(proc, pumps, output)  # pragma: no mutate
        )

    async def read(self, timeout: float) -> str | None:
        return await self._output.read(timeout)

    async def write(self, text: str) -> None:
        assert self._proc is not None and self._proc.stdin is not None  # pragma: no mutate
        self._proc.stdin.write(text.encode())
        await self._proc.stdin.drain()

    @property
    def exit_code(self) -> int | None:
        return None if self._proc is None else self._proc.returncode

    async def run_aside(self, argv: tuple[str, ...]) -> tuple[int, str]:
        rc, stdout, stderr = await run_docker("exec", *self._env_args, self._name, *argv)
        return rc, stdout.decode(errors="replace") + stderr

    async def capture(self, paths: tuple[str, ...]) -> CapturedFiles:
        return await capture(self._name, paths)

    async def stop(self) -> None:
        # The kill below ends the waiter as well; cancelling only ends it sooner.
        if self._waiter is not None:  # pragma: no mutate
            self._waiter.cancel()
        if self._proc is not None and self._proc.returncode is None:
            self._proc.kill()


async def _drain_then_close(
    proc: asyncio.subprocess.Process, pumps: list[asyncio.Task[None]], output: LoginOutput
) -> None:
    try:
        await proc.wait()
        await asyncio.gather(*pumps)
    finally:
        output.close()


def _keep_until_cap(output: CappedOutput, cap_reached: asyncio.Event) -> Callable[[str], None]:
    """Keep a stream up to the cap and signal once it passes; pump_stream drains the rest so docker never blocks."""

    def keep(text: str) -> None:
        output.add(text)
        if output.capped:
            cap_reached.set()

    return keep


async def _remove_or_log(name: str) -> None:
    """Remove a container on the way out of a call, without masking what ended it; the sweep catches a miss."""
    try:
        await _remove(name)
    except LocalSandboxError as error:
        log.error(f"{LogTag.SANDBOX} connector container removal failed", error=str(error))


async def _remove(name: str) -> None:
    rc, _, stderr = await run_docker("rm", "-f", name)
    if rc != 0:
        raise LocalSandboxError(f"docker rm failed for {name}: {stderr.strip()}")
