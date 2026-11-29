"""Self-host's connector runner: one fresh local docker container per call, removed when it ends.

The install phase happens once per package set: an install container from the local
sandbox image runs the install script behind its own egress proxy, which reaches only
the registries and download hosts, and is committed as the call image. The image is
tagged by the hash of everything baked into it, so a call reuses it and an edit to any
input builds a new one.
"""

import asyncio
from collections.abc import Callable
import hashlib
import io
from pathlib import Path
import shlex
import tarfile
import time
import uuid

from app.constants.connectors import (
    CONNECTOR_DOCKER_CONTAINER_PREFIX,
    CONNECTOR_DOCKER_CPUS,
    CONNECTOR_DOCKER_EXPIRES_LABEL,
    CONNECTOR_DOCKER_IMAGE_REPOSITORY,
    CONNECTOR_DOCKER_IMAGE_RETENTION,
    CONNECTOR_DOCKER_LABEL,
    CONNECTOR_DOCKER_MEMORY_LIMIT,
    CONNECTOR_DOCKER_PIDS_LIMIT,
    CONNECTOR_DOCKER_USER,
    CONNECTOR_INSTALL_TIMEOUT_SECONDS,
)
from app.constants.log_tags import LogTag
from app.constants.sandbox import SANDBOX_USER_HOME
from app.models.connector_models import InstallPackage
from app.services.connectors.docker_egress import (
    EgressProxy,
    egress_proxy,
    expiry_labels,
    sweep_expired,
)
from app.services.connectors.install import install_script
from app.services.connectors.rest_helper import REST_HELPER_PATH, REST_HELPER_SOURCE
from app.services.connectors.runner import (
    CappedOutput,
    RunOutcome,
    RunRequest,
    RunResult,
    capped,
    failed_before_call,
    run_result,
    runner_path,
)
from app.services.connectors.scripts import docker_entrypoint
from app.services.connectors.scripts.docker_entrypoint import (
    PAYLOAD_ENV,
    PayloadFile,
    encode_payload,
)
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
# The install container ran `bash -s`; the committed image keeps its base's command instead.
_IMAGE_CMD = 'CMD ["python3"]'
_UID, _GID = CONNECTOR_DOCKER_USER.split(":")
_RUN_AS = "user"
# Node CLIs (heroku) read the user's passwd entry; the call's uid needs one.
_CALL_USER_SETUP = (
    f"groupadd --gid {_GID} {_RUN_AS} && useradd --uid {_UID} --gid {_GID} "
    f"--home-dir {SANDBOX_USER_HOME} --no-create-home --shell /bin/sh {_RUN_AS}\n"
)

_build_locks: dict[str, asyncio.Lock] = {}
_sweep_lock = asyncio.Lock()
_swept = asyncio.Event()


class DockerConnectorRunner:
    """Run each connector call in its own throwaway local container, reaching only call_hosts.

    The container's only way out is its own egress proxy (see docker_egress).
    """

    async def run(self, request: RunRequest) -> RunResult:
        started = time.monotonic()
        try:
            await ensure_sandbox_image()
            await ensure_sandbox_network()
            await _sweep_once()
        except (LocalSandboxError, FileNotFoundError) as error:
            return failed_before_call(
                RunOutcome.RUNNER_UNAVAILABLE, f"local docker is unavailable: {error}", started
            )
        image = connector_image(request.install)
        build_failed = await _ensure_image(image, request, started)
        if build_failed is not None:
            return build_failed
        return await _call(image, request, started)


async def _sweep_once() -> None:
    """Sweep what an earlier, crashed process left behind, once per process."""
    async with _sweep_lock:
        if _swept.is_set():
            return
        await sweep_expired()
        rc, _, stderr = await run_docker(
            "image",
            "prune",
            "--all",
            "--force",
            "--filter",
            f"label={CONNECTOR_DOCKER_LABEL}=image",
            "--filter",
            f"until={CONNECTOR_DOCKER_IMAGE_RETENTION}",
        )
        if rc != 0:
            raise LocalSandboxError(f"docker image prune failed: {stderr.strip()}")
        _swept.set()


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
        (LOCAL_SANDBOX_IMAGE, _image_script(packages), _ENTRYPOINT_SOURCE, REST_HELPER_SOURCE)
    ).encode()


def _helpers_tar() -> bytes:
    """Return the tar docker cp unpacks at /: the call entrypoint and the REST helper."""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as tar:
        for path, text in (
            (_ENTRYPOINT_PATH, _ENTRYPOINT_SOURCE),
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
            async with egress_proxy(name, request.install_hosts, plain_http=True) as egress:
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
            *expiry_labels("install"),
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


def _run_argv(name: str, image: str, call_argv: tuple[str, ...], egress: EgressProxy) -> list[str]:
    egress_env = [arg for key, value in egress.env.items() for arg in ("--env", f"{key}={value}")]
    return [
        "docker",
        "run",
        "--rm",
        "--name",
        name,
        *expiry_labels("call"),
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
        SANDBOX_USER_HOME,
        "--env",
        f"HOME={SANDBOX_USER_HOME}",
        *egress_env,
        # Bare name: docker reads the value from its own environment, never from argv.
        "--env",
        PAYLOAD_ENV,
        "--init",
        image,
        "python3",
        _ENTRYPOINT_PATH,
        *call_argv,
    ]


async def _call(image: str, request: RunRequest, started: float) -> RunResult:
    """Run argv in a fresh container behind its own egress proxy, both removed when it ends."""
    name = f"{CONNECTOR_DOCKER_CONTAINER_PREFIX}{uuid.uuid4().hex[:12]}"
    try:
        async with egress_proxy(name, request.call_hosts) as egress:
            return await _run_container(name, image, request, egress, started)
    except LocalSandboxError as error:
        return failed_before_call(
            RunOutcome.RUNNER_UNAVAILABLE, f"connector egress proxy failed: {error}", started
        )


async def _run_container(
    name: str, image: str, request: RunRequest, egress: EgressProxy, started: float
) -> RunResult:
    """Run argv in a fresh container; a timeout or the output cap removes it."""
    payload = encode_payload(
        request.env,
        (PayloadFile(path=runner_path(f.path), content=f.content) for f in request.files),
    )
    proc = await spawn_process(
        _run_argv(name, image, request.argv, egress), extra_env={PAYLOAD_ENV: payload}
    )
    # spawn_process always pipes both streams; this only narrows the types.
    assert proc.stdout is not None and proc.stderr is not None  # pragma: no mutate
    stdout, stderr = CappedOutput(), CappedOutput()
    cap_reached = asyncio.Event()
    pumps = [
        asyncio.create_task(pump_stream(proc.stdout, _keep_until_cap(stdout, cap_reached))),
        asyncio.create_task(pump_stream(proc.stderr, _keep_until_cap(stderr, cap_reached))),
    ]
    exited = asyncio.create_task(proc.wait())
    cap_hit = asyncio.create_task(cap_reached.wait())
    try:
        done, _ = await asyncio.wait(
            {exited, cap_hit}, timeout=request.timeout_seconds, return_when=asyncio.FIRST_COMPLETED
        )
        timed_out = not done
        if not exited.done():
            await _remove(name)
        exit_code = await exited
        await asyncio.gather(*pumps)
    finally:
        cap_hit.cancel()
        if proc.returncode is None:
            await _remove(name)
            proc.kill()
    if timed_out:
        stderr.add(f"\nthe call did not finish within {request.timeout_seconds}s")
        return run_result(RunOutcome.TIMEOUT, None, stdout, stderr, started)
    if exit_code != 0:
        return run_result(RunOutcome.EXIT_NONZERO, exit_code, stdout, stderr, started)
    return run_result(RunOutcome.OK, 0, stdout, stderr, started)


def _keep_until_cap(output: CappedOutput, cap_reached: asyncio.Event) -> Callable[[str], None]:
    """Keep a stream up to the cap and signal once it passes; pump_stream drains the rest so docker never blocks."""

    def keep(text: str) -> None:
        output.add(text)
        if output.capped:
            cap_reached.set()

    return keep


async def _remove(name: str) -> None:
    rc, _, stderr = await run_docker("rm", "-f", name)
    if rc != 0:
        raise LocalSandboxError(f"docker rm failed for {name}: {stderr.strip()}")
