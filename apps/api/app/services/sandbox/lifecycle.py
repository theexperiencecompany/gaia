"""Per-user E2B sandbox lifecycle.

Public API:

    async with acquire_sandbox(user_id) as sbx:
        await sbx.commands.run(...)

The context manager handles per-user serialization (asyncio.Lock + refcount),
first-call creation vs. subsequent-call connect (auto-resumes a paused sandbox
— no separate resume step), mount-script execution after every cold boot,
canary verification (E2B GH#884 mitigation, force recreate on stale FS across
pause/resume), and debounced pause-on-idle when refcount hits zero. Yields a
live AsyncSandbox from e2b.

acquire_ephemeral_sandbox instead yields a new sandbox with no user files, removed on exit.
"""

from __future__ import annotations

import asyncio
import base64
from collections.abc import AsyncGenerator
import contextlib
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from pathlib import Path
import time
from urllib.parse import unquote, urlsplit, urlunsplit
import weakref

from e2b import AsyncSandbox, CommandExitException, NotFoundException, SandboxState

from app.api.v1.middleware.tiered_rate_limiter import RateLimitExceededException
from app.config.deployment import DeploymentKind
from app.config.settings import settings
from app.constants.log_tags import LogTag
from app.constants.providers import CredentialProviderName
from app.constants.sandbox import (
    HEALTH_PROBE_REQUEST_TIMEOUT_SECONDS,
    HEALTH_PROBE_RETRY_REQUEST_TIMEOUT_SECONDS,
    HEALTH_PROBE_RETRY_WAIT_TIMEOUT_SECONDS,
    HEALTH_PROBE_WAIT_TIMEOUT_SECONDS,
    SANDBOX_AGENTS_SETUP_TIMEOUT_SECONDS,
    SANDBOX_CONNECT_TIMEOUT_SECONDS,
    SANDBOX_MOUNT_TIMEOUT_SECONDS,
)
from app.db.repositories.e2b_sandboxes import e2b_sandbox_repository
from app.decorators import enforce_cost_budget, enforce_rate_limit
from app.models.sandbox_models import E2bSandboxDocument, E2bSandboxState, SandboxAcquisition
from app.services.agent_lab.agents_home import build_agents_setup_command, restored_from
from app.services.agent_lab.agents_saves import save_agents_home
from app.services.agent_lab.lab_runs import lab_run_status
from app.services.agent_lab.sandbox_events import SandboxEventKind, report_sandbox_event
from app.services.feature_flags import is_agent_lab_enabled
from app.services.providers.provider_credentials_service import (
    ProviderConfig,
    resolve as resolve_e2b_config,
)
from app.services.run_timings import record_phase_timing
from app.services.sandbox.errors import (
    CodeExecutionDisabledError,
    SandboxAcquisitionError,
    SandboxRateLimitError,
)
from app.services.sandbox.local_sandbox import (
    CodingSandbox,
    EphemeralDockerSandbox,
    LocalDockerSandbox,
    ensure_local_sandbox_image,
    get_local_sandbox,
    pop_local_sandbox,
)
from app.services.sandbox.pool import (
    PooledSandbox,
    get_sandbox_pool,
    is_agent_lab_template,
    refresh_sandbox_timeout,
    sandbox_lifetime_seconds,
)
from app.services.sandbox.shard_router import shard_for, shard_meta_url
from app.services.storage import (
    FsOps,
    JuiceFSUnavailable,
    ensure_user_skills_dir,
    ensure_user_workspace,
    fs_timer,
)
from app.services.storage.juicefs import _configured_mount_root, _local_fallback_root
from shared.py.wide_events import log

CANARY_PATH = "/workspace/.gaia/canary.txt"
CANARY_IO_TIMEOUT_SECONDS = 10
WARM_SANDBOX_VERIFY_WINDOW_SECONDS = 15.0
MOUNT_SCRIPT_PATH = "/etc/gaia/mount.sh"  # template-baked copy (runtime-ship fallback)
# The API ships its own copy of mount_juicefs.sh at acquire time (see
# _run_mount_script), so script changes need no template rebuild.
MOUNT_SCRIPT_FILE = Path(__file__).resolve().parents[3] / "scripts" / "mount_juicefs.sh"
# Graceful JuiceFS unmount before a hard kill — short, best-effort.
JFS_UNMOUNT_TIMEOUT_SECONDS = 15
SANDBOX_CREATION_FEATURE_KEY = "sandbox_creation"
_EPHEMERAL_HANDLES: weakref.WeakSet[object] = weakref.WeakSet()


async def _resolved_e2b_api_key() -> str | None:
    """Return the E2B key from the credential store, falling back to the environment.

    Single seam for every E2B routing decision here: a key saved in Settings
    wins over the env var without a restart, and resolutions cache for 60s.
    """
    config: ProviderConfig | None = await resolve_e2b_config(CredentialProviderName.E2B)
    return config.api_key if config else None


async def use_local_sandbox() -> bool:
    """Report whether coding sandboxes should be local Docker-exec containers.

    Self-host without a resolvable E2B credential is the only mode that routes
    here, and only when the operator opted in; otherwise CodeExecutionDisabledError.
    Checked per acquire so saving an E2B key switches backends with no restart.
    """
    if settings.deployment.kind is not DeploymentKind.SELFHOST:
        return False
    if await _resolved_e2b_api_key() is not None:
        return False
    if not settings.deployment.local_code_sandbox:
        raise CodeExecutionDisabledError
    return True


async def warm_local_sandbox_image() -> None:
    """Build the local sandbox's image ahead of its first use, where local sandboxes run."""
    if settings.deployment.local_code_sandbox and await use_local_sandbox():
        await ensure_local_sandbox_image()


@contextlib.asynccontextmanager
async def _acquire_local_sandbox(user_id: str) -> AsyncGenerator[LocalDockerSandbox]:
    """Yield the local Docker-exec sandbox with the E2B path acquire guarantees.

    Per-user serialized with death-eviction of dead containers; JuiceFS mounts
    and pause scheduling are absent because a local volume needs neither.
    """
    pool = get_sandbox_pool()
    lock = await pool.get_lock(user_id)
    await lock.acquire()
    try:
        sbx = get_local_sandbox(user_id)
        async with fs_timer(FsOps.SBX_ACQUIRE):
            created = await sbx.ensure_started()
        _record(operation="acquire", source="local_docker", sandbox_id=sbx.sandbox_id)
        if created:
            # A run watching this user lived in a container that is gone, so this is a replacement.
            await _set_up_agents_home(user_id, sbx, replaced=True)
        try:
            yield sbx
        except Exception:
            # Same contract as the E2B branch below: if a tool op failed AND
            # the container died underneath it, evict so the next acquire
            # doesn't hand out the same corpse.
            if not await sbx.is_running():
                _record(health_ok=False)
                pop_local_sandbox(user_id)
                with contextlib.suppress(Exception):
                    await sbx.kill()
            raise
    finally:
        lock.release()


def _now() -> datetime:
    return datetime.now(UTC)


def _record(**fields: object) -> None:
    """Merge fields into the wide event's sandbox namespace.

    Thin wrapper over log.set_ns so the multi-step acquire path accumulates
    into one sandbox dict instead of clobbering it. Valid keys are the
    SandboxContext schema in shared.py.wide_events.
    """
    log.set_ns("sandbox", **fields)


def _split_meta_url(url: str) -> tuple[str, str]:
    """Split a Postgres meta URL into (url_without_password, password).

    Keeping the password out of argv is mandatory: the juicefs daemon
    long-lives with the URL in its cmdline, and /proc/<pid>/cmdline is
    world-readable. JuiceFS reads META_PASSWORD from env when the URL has no
    userinfo password; empty/userinfo-less URLs round-trip cleanly.
    """
    if not url:
        return "", ""
    parts = urlsplit(url)
    # urlsplit() does not decode userinfo, and JuiceFS treats META_PASSWORD as
    # literal — so a password with a reserved char must be decoded here.
    password = unquote(parts.password) if parts.password else ""
    if not password:
        return url, ""
    # Rebuild netloc without the password but with the username intact.
    username = parts.username or ""
    host = parts.hostname or ""
    if parts.port:
        host = f"{host}:{parts.port}"
    netloc = f"{username}@{host}" if username else host
    sanitized = urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))
    return sanitized, password


def host_uses_local_fallback() -> bool:
    """Return True when the host spills workspaces to local dev disk instead of a FUSE mount."""
    if _local_fallback_root() is None:
        return False
    try:
        return not _configured_mount_root().is_mount()
    except OSError:
        return True


_host_uses_local_fallback = host_uses_local_fallback


_LOCAL_FALLBACK_EMPTY_MOUNT_KEYS = (
    "JFS_META_URL",
    "META_PASSWORD",
    "JFS_R2_KEY",
    "JFS_R2_SECRET",
    "JFS_R2_BUCKET",
    "JFS_R2_ACCOUNT",
)


def _mount_env(user_id: str, shard_id: int) -> dict[str, str]:
    """Build the per-call root env block consumed by mount.sh.

    Credentials stay out of argv and sandbox-wide environ, and are stripped
    because secret stores can append trailing newlines that break AWS SigV4.
    Omitted on local dev disk fallback so mount.sh takes its ephemeral fast-path.
    """
    if _host_uses_local_fallback():
        return {"USER_ID": user_id, **dict.fromkeys(_LOCAL_FALLBACK_EMPTY_MOUNT_KEYS, "")}
    meta_url_with_pw = shard_meta_url(shard_id)
    meta_url, meta_password = _split_meta_url(meta_url_with_pw)
    return {
        "USER_ID": user_id,
        "JFS_META_URL": meta_url,
        "META_PASSWORD": meta_password,
        "JFS_R2_KEY": (settings.R2_ACCESS_KEY or "").strip(),
        "JFS_R2_SECRET": (settings.R2_SECRET_KEY or "").strip(),
        "JFS_R2_BUCKET": (settings.R2_BUCKET or "").strip(),
        "JFS_R2_ACCOUNT": (settings.R2_ACCOUNT_ID or "").strip(),
    }


async def _enforce_creation_limit(user_id: str) -> None:
    """Gate fresh sandbox provisioning behind the tiered rate limiter.

    Only the create path is gated — reusing or resuming an existing sandbox
    stays unlimited; provisioning a new E2B VM is the cost driver.
    """
    try:
        await enforce_rate_limit(user_id, SANDBOX_CREATION_FEATURE_KEY)
    except RateLimitExceededException as e:
        # The gate and reset ride on the exception itself (not the wire
        # detail), so there is nothing to dig out of a string-keyed dict.
        reset = e.reset_time.isoformat() if e.reset_time is not None else None
        _record(
            rate_limited=True,
            rate_limit_reset=reset,
            rate_limit_plan=e.plan_required,
        )
        log.warning(
            f"{LogTag.SANDBOX} creation rate limit hit user",
            user_id=user_id,
            error=str(e),
            error_type=type(e).__name__,
        )
        message = "sandbox creation limit reached"
        if reset is not None:
            message += f"; resets at {reset}"
        if e.plan_required is not None:
            message += f" (upgrade to {e.plan_required.upper()} for higher limits)"
        raise SandboxRateLimitError(message) from e
    except Exception as e:
        log.error(
            f"{LogTag.SANDBOX} creation limit check failed user",
            user_id=user_id,
            error=str(e),
            error_type=type(e).__name__,
        )
        raise SandboxAcquisitionError(f"sandbox creation limit check failed: {e}") from e


async def _template_for(user_id: str) -> str:
    """Return the template the user's sandbox must run: the 8GB agent-lab one when their flag is on."""
    if await is_agent_lab_enabled(user_id):
        if not settings.E2B_AGENT_LAB_TEMPLATE_ID:
            raise SandboxAcquisitionError("E2B_AGENT_LAB_TEMPLATE_ID is not configured")
        return settings.E2B_AGENT_LAB_TEMPLATE_ID
    if not settings.E2B_TEMPLATE_ID:
        raise SandboxAcquisitionError("E2B_TEMPLATE_ID is not configured")
    return settings.E2B_TEMPLATE_ID


def _needs_agent_lab_upgrade(current_template_id: str | None, template_id: str) -> bool:
    """Whether a live sandbox must be replaced to move a flagged user onto the agent-lab template.

    Never the other way: the flag reads off whenever PostHog is unreachable,
    and replacing then would kill a coding agent mid-run.
    """
    return is_agent_lab_template(template_id) and current_template_id != template_id


async def _create_e2b_sandbox(
    template_id: str, *, lifetime_seconds: int, metadata: dict[str, str]
) -> AsyncSandbox:
    """Provision an E2B sandbox on template_id, timed as a create; nothing is mounted or recorded."""
    e2b_api_key = await _resolved_e2b_api_key()
    if not e2b_api_key:
        raise SandboxAcquisitionError("E2B_API_KEY is not configured")
    async with fs_timer(FsOps.SBX_CREATE):
        return await AsyncSandbox.create(
            template=template_id,
            timeout=lifetime_seconds,
            metadata=metadata,
            api_key=e2b_api_key,
        )


async def _create_fresh_sandbox(user_id: str, shard_id: int, template_id: str) -> AsyncSandbox:
    """Provision a new E2B sandbox for the user, run mount script, return handle."""
    # Sandbox-wide env is deliberately empty of credentials — see _mount_env
    # docstring. USER_ID is not a secret but we still scope it per-call so
    # there's no implicit reliance on sandbox-wide identity for security.
    log.info(
        f"{LogTag.SANDBOX} creating fresh sandbox",
        user_id=user_id,
        shard_id=shard_id,
        e2b_template_id=template_id,
        e2b_domain=settings.E2B_DOMAIN,
    )
    sbx = await _create_e2b_sandbox(
        template_id,
        lifetime_seconds=sandbox_lifetime_seconds(template_id),
        metadata={"user_id": user_id, "shard_id": str(shard_id)},
    )
    sandbox_id = getattr(sbx, "sandbox_id", None)
    _record(
        created=True,
        sandbox_id=sandbox_id,
        template_id=template_id,
        shard_id=shard_id,
    )
    log.info(
        f"{LogTag.SANDBOX} provisioned sandbox user=; mounting workspace",
        sandbox_id=sandbox_id,
        user_id=user_id,
    )
    try:
        await _run_mount_script(sbx, _mount_env(user_id, shard_id))
    except SandboxAcquisitionError:
        # Nothing has recorded this sandbox yet, so only this kill stops it running to its cap.
        await sbx.kill()
        raise
    return sbx


async def _set_up_agents_home(user_id: str, sbx: CodingSandbox, *, replaced: bool) -> None:
    """Lay out the coding agents' home on a fresh agent-lab or local sandbox, restoring the last save.

    Runs once the sandbox is recorded, so a failure never orphans it: the
    error is logged, the next run seed retries the idempotent setup, and a
    replacement still tells the todos watching its runs what came back.
    """
    try:
        result = await sbx.commands.run(
            build_agents_setup_command(), timeout=SANDBOX_AGENTS_SETUP_TIMEOUT_SECONDS
        )
        saved_at = restored_from(result.stdout)
        restored = (
            f"their home was restored from the save at {saved_at}"
            if saved_at
            else "no save existed to restore"
        )
        log.info(f"{LogTag.SANDBOX} agents home ready", user_id=user_id, restored_from=saved_at)
    except Exception as e:
        log.error(
            f"{LogTag.SANDBOX} agents home setup failed",
            user_id=user_id,
            error_type=type(e).__name__,
            error=str(e),
        )
        restored = f"restoring their home failed ({str(e)[:300]}); the next launch retries it"
    if replaced:
        await report_sandbox_event(
            user_id,
            SandboxEventKind.REPLACED,
            f"the sandbox was replaced, so the coding agents' processes stopped; {restored}",
        )


async def _run_mount_script(sbx: AsyncSandbox, mount_env: dict[str, str]) -> bool:
    """Run the JuiceFS mount script in the sandbox as root.

    Ships the API's current mount_juicefs.sh (base64 -> bash -s), not the
    template-baked copy, so script changes need no template rebuild —
    falls back to the template-baked copy if unreadable. Returns True when
    JuiceFS mounted durably, False when the script took the ephemeral fallback.
    """
    try:
        script = await asyncio.to_thread(MOUNT_SCRIPT_FILE.read_bytes)
        b64 = base64.b64encode(script).decode("ascii")
        cmd = f"printf %s '{b64}' | base64 -d | bash -s"
    except OSError:
        cmd = MOUNT_SCRIPT_PATH
    async with fs_timer(FsOps.SBX_MOUNT_SCRIPT):
        try:
            result = await sbx.commands.run(
                cmd,
                timeout=SANDBOX_MOUNT_TIMEOUT_SECONDS,
                envs=mount_env,
                user="root",
            )
        except CommandExitException as e:
            raise SandboxAcquisitionError(
                f"Mount script crashed (exit {e.exit_code}): {e.stderr}"
            ) from e
    # If the script took the ephemeral path it logs a `WARN:` to stderr —
    # surface that so we know the sandbox FS isn't durable.
    if "WARN:" in result.stderr:
        _EPHEMERAL_HANDLES.add(sbx)
        _record(mount_status="ephemeral_fallback")
        log.warning(f"{LogTag.SANDBOX} ephemeral /workspace fallback", stderr=result.stderr.strip())
        return False
    _EPHEMERAL_HANDLES.discard(sbx)
    _record(mount_status="mounted")
    log.info(f"{LogTag.SANDBOX} workspace mounted")
    return True


# NOSONAR python:S7483 — `timeout` is the E2B server-side command-stream
# deadline forwarded to `sbx.commands.run`; when it fires the SDK stops
# streaming and raises. An asyncio.timeout() would only cancel the local
# coroutine, not bound the remote command, which is why S7483 doesn't apply.
async def _run_silent(sbx: AsyncSandbox, cmd: str, *, timeout: int = 10) -> tuple[int, str, str]:
    """Run a command, returning (exit_code, stdout, stderr) without raising.

    sbx.commands.run raises CommandExitException on any non-zero exit,
    which is wrong for our internal probes (mountpoint -q, canary read, etc.)
    where non-zero is a legitimate "no" answer, not an error.
    """
    try:
        result = await sbx.commands.run(cmd, timeout=timeout)
    except CommandExitException as e:
        return e.exit_code, e.stdout, e.stderr
    except Exception as e:
        # A probe that could not run at all (timeout, transport) is also a "no".
        return 1, "", str(e)
    return result.exit_code, result.stdout, result.stderr


async def _ensure_mounted(sbx: AsyncSandbox, mount_env: dict[str, str]) -> bool:
    """No-op if /workspace is a HEALTHY mount or already ephemeral, else re-run the mount script.

    A wedged JuiceFS mount can pass mountpoint -q but return EIO on I/O, so
    this probes real I/O (stat, bounded) instead — mount.sh tears down and
    remounts when re-run. mount_env is required since credentials are no
    longer sandbox-wide (see _mount_env). Returns False when ephemeral.
    """
    if sbx in _EPHEMERAL_HANDLES:
        return False
    async with fs_timer(FsOps.SBX_ENSURE_MOUNTED):
        exit_code, _, _ = await _run_silent(
            sbx, "mountpoint -q /workspace && timeout 5 stat /workspace", timeout=8
        )
        if exit_code != 0:
            return await _run_mount_script(sbx, mount_env)
    return True


async def _write_canary(sbx: AsyncSandbox) -> str:
    """Write a fresh canary timestamp and return its value.

    Native files.write auto-creates the .gaia/ parent and treats the
    timestamp as data, not shell argv — no mkdir/echo round-trip.
    """
    ts = _now().isoformat()
    await asyncio.wait_for(
        sbx.files.write(CANARY_PATH, ts, request_timeout=CANARY_IO_TIMEOUT_SECONDS),
        timeout=CANARY_IO_TIMEOUT_SECONDS + 2,
    )
    return ts


async def _read_canary(sbx: AsyncSandbox) -> str | None:
    """Return the canary contents, or None if the file is missing/unreadable."""
    try:
        content = await asyncio.wait_for(
            sbx.files.read(CANARY_PATH),
            timeout=CANARY_IO_TIMEOUT_SECONDS,
        )
    except NotFoundException:
        return None
    except Exception as e:
        # An unreadable canary is treated as stale (the sandbox is recreated), but say why.
        log.warning(
            f"{LogTag.SANDBOX} canary read failed",
            sandbox_id=sbx.sandbox_id,
            error=str(e),
            error_type=type(e).__name__,
        )
        return None
    return content.strip() or None


async def _verify_canary_or_die(user_id: str, entry: PooledSandbox) -> bool:
    """Check the in-sandbox canary against our cached value or the one the e2b_sandboxes row records for this sandbox.

    Returns False when the FS appears stale and the sandbox should be
    discarded + recreated. Another replica resuming the sandbox rewrites the
    canary and records it, so a match there is adopted, not stale.
    """
    async with fs_timer(FsOps.SBX_CANARY_VERIFY):
        if entry.last_canary_ts is None:
            # First use after acquire — write canary now.
            entry.last_canary_ts = await _write_canary(entry.sandbox)
            return True
        actual = await _read_canary(entry.sandbox)
        if actual is not None and actual == entry.last_canary_ts:
            return True
        doc = await e2b_sandbox_repository.get_for_user(user_id)
        recorded_here = (
            doc is not None
            and doc.sandbox_id == entry.sandbox.sandbox_id
            and doc.last_canary_ts == actual
        )
        if actual is not None and recorded_here:
            entry.last_canary_ts = actual
            return True
        return False


async def _connect_sandbox(sandbox_id: str, lifetime_seconds: int) -> AsyncSandbox | None:
    """Connect to a recorded sandbox, auto-resuming it if paused. None on failure.

    AsyncSandbox.connect already resumes a paused sandbox — there is no
    separate resume() in the SDK. Passing timeout refreshes the sandbox's
    server-side lifetime; bounded so a hung E2B control-plane call falls
    through to a fresh create instead of stalling the agent.
    """
    e2b_api_key = await _resolved_e2b_api_key()
    async with fs_timer(FsOps.SBX_CONNECT_RESUME):
        try:
            return await asyncio.wait_for(
                AsyncSandbox.connect(sandbox_id, timeout=lifetime_seconds, api_key=e2b_api_key),
                timeout=SANDBOX_CONNECT_TIMEOUT_SECONDS,
            )
        except Exception as e:
            log.info(
                f"{LogTag.SANDBOX} connect failed sandbox",
                sandbox_id=sandbox_id,
                error=str(e),
                error_type=type(e).__name__,
            )
            return None


async def _health_probe(
    sbx: AsyncSandbox,
    request_timeout: int = HEALTH_PROBE_REQUEST_TIMEOUT_SECONDS,
    wait_timeout: int = HEALTH_PROBE_WAIT_TIMEOUT_SECONDS,
) -> bool:
    """Return True if the sandbox responds within a short window.

    Uses the official E2B health endpoint (HTTP GET /health) which is faster
    and more reliable than spawning a shell process — a degraded sandbox can
    still fork true while being unable to execute real I/O workloads.
    """
    async with fs_timer(FsOps.SBX_HEALTH_PROBE):
        try:
            return await asyncio.wait_for(
                sbx.is_running(request_timeout=request_timeout), timeout=wait_timeout
            )
        except Exception as e:
            log.warning(
                f"{LogTag.SANDBOX} health probe failed",
                sandbox_id=sbx.sandbox_id,
                error=str(e),
                error_type=type(e).__name__,
            )
            return False


class SandboxLiveness(StrEnum):
    """What a cached or resumed handle points at: usable, frozen (resume it), or gone (recreate)."""

    ALIVE = "alive"
    PAUSED = "paused"
    GONE = "gone"


async def _liveness(sbx: AsyncSandbox) -> SandboxLiveness:
    """Classify the sandbox, asking E2B's control plane before calling a missed probe a death.

    One missed /health probe is not death: a live sandbox misses it about 1 in
    60 times, and killing on that killed the coding agent running inside. A
    longer second probe decides, also when the control plane cannot be asked.
    """
    if await _health_probe(sbx):
        return SandboxLiveness.ALIVE
    try:
        info = await asyncio.wait_for(
            AsyncSandbox.get_info(sbx.sandbox_id, api_key=await _resolved_e2b_api_key()),
            timeout=SANDBOX_CONNECT_TIMEOUT_SECONDS,
        )
    except NotFoundException:
        return SandboxLiveness.GONE
    except Exception as e:
        log.warning(
            f"{LogTag.SANDBOX} control plane unreachable; the second probe decides",
            sandbox_id=sbx.sandbox_id,
            error_type=type(e).__name__,
            error=str(e),
        )
    else:
        if info.state == SandboxState.PAUSED:
            return SandboxLiveness.PAUSED
    alive = await _health_probe(
        sbx,
        request_timeout=HEALTH_PROBE_RETRY_REQUEST_TIMEOUT_SECONDS,
        wait_timeout=HEALTH_PROBE_RETRY_WAIT_TIMEOUT_SECONDS,
    )
    return SandboxLiveness.ALIVE if alive else SandboxLiveness.GONE


async def _seed_user_subtrees(user_id: str) -> None:
    """Pre-create the per-user JuiceFS subtrees the sandbox's --subdir mounts need.

    Done on the HOST side, so the sandbox never has to do a full-FS admin
    mount itself. Soft-fails when the host JuiceFS mount is missing (dev
    mode) — the sandbox-side mount.sh will then take its ephemeral-fallback
    branch.
    """
    try:
        await ensure_user_workspace(user_id)
        await ensure_user_skills_dir(user_id)
    except JuiceFSUnavailable:
        # Dev mode without juicefs — mount.sh will fall back to ephemeral
        # /workspace, which is fine for tool calls but won't persist.
        return


def _is_recently_verified(entry: PooledSandbox) -> bool:
    """Return True when this pooled handle passed liveness and canary checks moments ago."""
    return (
        entry.last_canary_ts is not None
        and entry.last_verified_at > 0.0
        and (time.monotonic() - entry.last_verified_at) < WARM_SANDBOX_VERIFY_WINDOW_SECONDS
    )


async def _reuse_cached_entry(
    user_id: str, mount_env: dict[str, str], template_id: str
) -> PooledSandbox | None:
    """Return a healthy cached PooledSandbox, or None if it must be recreated.

    Evicts the cached entry when it is unhealthy, its canary is stale, or the
    user has outgrown its template.
    """
    pool = get_sandbox_pool()
    entry = pool.get(user_id)
    if entry is None:
        return None

    if _needs_agent_lab_upgrade(entry.template_id, template_id):
        _record(cache_evicted="template_upgrade")
        log.info(f"{LogTag.SANDBOX} replacing cached sandbox with the agent-lab template")
        await mark_sandbox_dead(user_id)
        return None

    # Wait for the cancel to actually finish — a bare cancel() only requests it,
    # and without the await we could reuse a still-pausing sandbox, forcing a
    # wasteful recreate at the health probe below.
    await _cancel_pause_task(entry)

    if _is_recently_verified(entry):
        await refresh_sandbox_timeout(entry)
        return entry

    # Cheap liveness check first: a stale handle would hang for the full
    # command timeout below. Paused since (a failed renew, another replica):
    # drop the handle, the stored record resumes it. Gone: recreate.
    liveness = await _liveness(entry.sandbox)
    if liveness == SandboxLiveness.PAUSED:
        _record(cache_evicted="paused")
        log.info(f"{LogTag.SANDBOX} cached sandbox paused; resuming from record", user_id=user_id)
        pool.evict(user_id)
        return None
    if liveness == SandboxLiveness.GONE:
        _record(cache_evicted="unhealthy")
        log.info(f"{LogTag.SANDBOX} cached sandbox unhealthy user=; evicting", user_id=user_id)
        await mark_sandbox_dead(user_id)
        return None

    # Running commands does NOT reset E2B's kill timer — only connect()/
    # set_timeout() do, so refresh it here (window-gated inside, so a rapid
    # multi-tool turn pays no round-trip per call for no benefit).
    await refresh_sandbox_timeout(entry)

    if not entry.ephemeral_workspace:
        mounted = await _ensure_mounted(entry.sandbox, mount_env)
        if not mounted:
            entry.ephemeral_workspace = True
    if not await _verify_canary_or_die(user_id, entry):
        _record(cache_evicted="canary_stale")
        log.warning(f"{LogTag.SANDBOX} canary stale user=; recreating sandbox", user_id=user_id)
        await mark_sandbox_dead(user_id)
        return None

    entry.last_verified_at = time.monotonic()
    return entry


async def _resume_existing_sandbox(
    doc: E2bSandboxDocument, mount_env: dict[str, str]
) -> AsyncSandbox | None:
    """Connect to a recorded sandbox (auto-resuming if paused); None if unusable."""
    sandbox_id = doc.sandbox_id
    if sandbox_id is None:
        return None
    log.info(f"{LogTag.SANDBOX} resuming sandbox", sandbox_id=sandbox_id)
    sbx = await _connect_sandbox(sandbox_id, sandbox_lifetime_seconds(doc.template_id))
    if sbx is None:
        _record(resume_status="failed")
        return None
    if await _liveness(sbx) != SandboxLiveness.ALIVE:
        _record(resume_status="unhealthy")
        log.info(
            f"{LogTag.SANDBOX} resumed sandbox still unhealthy after connect; falling through to fresh create",
            sandbox_id=sandbox_id,
        )
        return None
    _record(resume_status="ok")
    await _ensure_mounted(sbx, mount_env)
    log.info(f"{LogTag.SANDBOX} resumed sandbox", sandbox_id=sandbox_id)
    return sbx


async def _acquire_or_create(user_id: str, template_id: str) -> PooledSandbox:
    """Return a PooledSandbox for the user on template_id, creating/resuming as needed.

    template_id comes from _template_for, evaluated before the user's lock so
    the flag lookup never holds it.
    """
    pool = get_sandbox_pool()
    shard_id = shard_for(user_id)
    _record(operation="acquire", shard_id=shard_id)
    # Built once per acquire so _ensure_mounted can re-run mount.sh on a
    # stale FUSE without resorting to sandbox-wide credential env vars.
    mount_env = _mount_env(user_id, shard_id)

    cached = await _reuse_cached_entry(user_id, mount_env, template_id)
    if cached is not None:
        _record(
            source="cache",
            sandbox_id=getattr(cached.sandbox, "sandbox_id", None),
        )
        return cached

    doc = await e2b_sandbox_repository.get_for_user(user_id)

    sbx: AsyncSandbox | None = None
    workspace_version = 0
    source = "create"
    # A resumed sandbox keeps the template it was built from, not today's choice.
    running_template_id: str | None = template_id

    if doc is not None and doc.shard_id != shard_id:
        # Pin to the shard the user's workspace actually lives on: shard_for
        # recomputes from the CURRENT JUICEFS_NUM_SHARDS, so raising the shard
        # count would otherwise silently route them to a different meta DB (empty workspace).
        log.info(
            f"{LogTag.SANDBOX} honouring recorded shard",
            user_id=user_id,
            doc_shard_id=doc.shard_id,
            shard_id=shard_id,
        )
        shard_id = doc.shard_id
        _record(shard_id=shard_id)
        mount_env = _mount_env(user_id, shard_id)

    if doc is not None and doc.sandbox_id and doc.state != E2bSandboxState.DEAD:
        workspace_version = doc.workspace_version
        if _needs_agent_lab_upgrade(doc.template_id, template_id):
            _record(resume_status="template_upgrade")
            log.info(
                f"{LogTag.SANDBOX} replacing recorded sandbox with the agent-lab template",
                sandbox_id=doc.sandbox_id,
            )
            # Killed by id, not resumed first: its JuiceFS sessions go to the stale reaper.
            await AsyncSandbox.kill(doc.sandbox_id, api_key=await _resolved_e2b_api_key())
        else:
            sbx = await _resume_existing_sandbox(doc, mount_env)
            if sbx is not None:
                source = "resume"
                running_template_id = doc.template_id

    if sbx is None:
        await _enforce_creation_limit(user_id)
        # Pre-create the per-user subtrees host-side so the sandbox's --subdir
        # mounts find them ready — done on the host (full JuiceFS mount) so the
        # sandbox never briefly sees the full cross-user namespace.
        await _seed_user_subtrees(user_id)
        sbx = await _create_fresh_sandbox(user_id, shard_id, template_id)
        workspace_version += 1

    _record(
        source=source,
        sandbox_id=getattr(sbx, "sandbox_id", None),
        workspace_version=workspace_version,
    )

    try:
        canary_ts = await _write_canary(sbx)
    except Exception:
        if source == "create":
            with contextlib.suppress(Exception):
                await sbx.kill()
        raise

    await e2b_sandbox_repository.record_acquisition(
        SandboxAcquisition(
            user_id=user_id,
            sandbox_id=sbx.sandbox_id,
            template_id=running_template_id,
            shard_id=shard_id,
            workspace_version=workspace_version,
            last_canary_ts=canary_ts,
            timestamp=_now(),
        )
    )

    now_mono = time.monotonic()
    # create()/connect() just set the kill timer to a full lifetime, so stamp
    # the refresh clock now — the first reuse won't redundantly re-set it.
    entry = PooledSandbox(
        sandbox=sbx,
        last_canary_ts=canary_ts,
        timeout_refreshed_at=now_mono,
        template_id=running_template_id,
        ephemeral_workspace=(sbx in _EPHEMERAL_HANDLES) or _host_uses_local_fallback(),
        last_verified_at=now_mono,
    )
    pool.put(user_id, entry)
    if source == "create" and is_agent_lab_template(template_id):
        await _set_up_agents_home(
            user_id, sbx, replaced=doc is not None and doc.sandbox_id is not None
        )
    return entry


async def _cancel_pause_task(entry: PooledSandbox) -> None:
    """Cancel a pending idle-pause task and wait for it to fully unwind; never the calling task."""
    task = entry.pause_task
    entry.pause_task = None
    if task is None or task is asyncio.current_task():
        return
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError, Exception):
        await task


async def _pause_sandbox(user_id: str, entry: PooledSandbox) -> bool:
    """Pause the sandbox and record the paused state. False on failure.

    The SDK's pause keeps memory by default, so it snapshots both filesystem
    and memory and a later connect() resumes in place. An
    agent-lab sandbox saves its agents' home first, in case it never resumes.
    """
    if is_agent_lab_template(entry.template_id):
        await save_agents_home(user_id, entry.sandbox)
    try:
        await entry.sandbox.pause()
        await e2b_sandbox_repository.mark_paused(user_id, timestamp=_now())
        log.info(f"{LogTag.SANDBOX} paused idle sandbox user", user_id=user_id)
        return True
    except Exception as e:
        log.warning(
            f"{LogTag.SANDBOX} pause failed user",
            user_id=user_id,
            error=str(e),
            error_type=type(e).__name__,
        )
        return False


async def _idle_on_every_replica(user_id: str) -> bool:
    """Has nobody, on any replica, used this user's sandbox during the idle window?

    entry.refcount only knows this process. The pause timer outlives the
    acquisition lease, so another replica may have started a long run by the
    time it fires — pausing then kills that call mid-command. last_used_at
    (stamped on every release, every replica) is the shared idleness signal.
    """
    doc = await e2b_sandbox_repository.get_for_user(user_id)
    if doc is None or doc.last_used_at is None:
        return True
    idle_since = _now() - timedelta(seconds=settings.E2B_SANDBOX_IDLE_PAUSE_SECONDS)
    if doc.last_used_at > idle_since:
        log.info(
            f"{LogTag.SANDBOX} skipping idle pause; another replica used the sandbox",
            user_id=user_id,
        )
        return False
    return True


def _schedule_pause(user_id: str, entry: PooledSandbox) -> None:
    """Pause the sandbox after the idle window if no further work arrives."""

    async def _pause_after_delay() -> None:
        # CancelledError (from the sleep or the pause) propagates naturally — the
        # inner ``except Exception`` never catches it — so the idle-pause task
        # cancels cleanly when work arrives.
        await asyncio.sleep(settings.E2B_SANDBOX_IDLE_PAUSE_SECONDS)
        if entry.refcount > 0:
            return
        # At fire time, so a run starting or ending in the idle window counts.
        if is_agent_lab_template(entry.template_id) and (await lab_run_status(user_id)).live:
            return
        await pause_idle_sandbox(user_id)

    # Replace any prior pending pause so two tasks can't both fire on one entry.
    if entry.pause_task is not None and not entry.pause_task.done():
        entry.pause_task.cancel()
    entry.pause_task = asyncio.create_task(_pause_after_delay())


async def _release_juicefs_sessions(sbx: AsyncSandbox) -> None:
    """Unmount the in-sandbox JuiceFS daemons before the sandbox is killed.

    A hard sandbox.kill() SIGKILLs the daemons without unmounting, leaving
    sessions registered until the stale-session timeout. A clean umount closes
    each session immediately; bind mounts are detached first so the FUSE
    mounts aren't busy. Best-effort: failure defers to the GC's stale reaper.
    """
    cmd = (
        "for m in /workspace/skills /workspace/.system /workspace; do "
        'umount -l "$m" 2>/dev/null || true; done; '
        "for m in /mnt/jfs-skills /mnt/jfs-system /mnt/jfs; do "
        'juicefs umount "$m" 2>/dev/null || true; done'
    )
    with contextlib.suppress(Exception):
        await sbx.commands.run(cmd, timeout=JFS_UNMOUNT_TIMEOUT_SECONDS, user="root")


async def _hard_evict(user_id: str, entry: PooledSandbox) -> None:
    """Drop a sandbox from the pool and best-effort kill it."""
    log.info(f"{LogTag.SANDBOX} evicting sandbox user", user_id=user_id)
    get_sandbox_pool().evict(user_id)
    await _cancel_pause_task(entry)
    # Let the JuiceFS daemons close their metadata sessions before the kill so
    # dead sessions don't linger and get re-scanned by the volume's GC owner.
    if not entry.ephemeral_workspace:
        await _release_juicefs_sessions(entry.sandbox)
    # `kill()` returns False (never raises) if the sandbox is already gone.
    with contextlib.suppress(Exception):
        await entry.sandbox.kill()


async def mark_sandbox_dead(user_id: str) -> None:
    """Forcibly drop the cached sandbox and mark it dead in Postgres.

    Only that sandbox: another process may already have recorded its
    replacement, which the next acquire then resumes instead of creating one.
    """
    _record(marked_dead=True)
    log.info(f"{LogTag.SANDBOX} marking sandbox dead user", user_id=user_id)
    entry = get_sandbox_pool().get(user_id)
    sandbox_id: str | None = None
    if entry is not None:
        sandbox_id = entry.sandbox.sandbox_id
        await _hard_evict(user_id, entry)
    await e2b_sandbox_repository.mark_dead(user_id, sandbox_id=sandbox_id, timestamp=_now())


async def renew_sandbox(user_id: str) -> None:
    """Restart E2B's lifetime clock with a pause and resume; processes and local disk survive.

    E2B ends a sandbox at its team's lifetime cap from its start and set_timeout
    cannot pass that, while a resume restarts the clock (both measured). A
    resume that fails leaves the sandbox paused, not lost: it is recorded so,
    and the next acquire resumes it.
    """
    pool = get_sandbox_pool()
    template_id = await _template_for(user_id)
    async with pool.distributed_lock(user_id):
        entry = await _acquire_or_create(user_id, template_id)
        await _cancel_pause_task(entry)
        sandbox_id = entry.sandbox.sandbox_id
        await entry.sandbox.pause()
        resumed = await _connect_sandbox(sandbox_id, sandbox_lifetime_seconds(entry.template_id))
        if resumed is None:
            await e2b_sandbox_repository.mark_paused(user_id, timestamp=_now())
            pool.evict(user_id)
            raise SandboxAcquisitionError(
                f"renewing sandbox {sandbox_id} paused it but the resume failed; "
                "the next acquire resumes it"
            )
        entry.sandbox = resumed
        entry.timeout_refreshed_at = time.monotonic()
        # The resume can leave a stale FUSE mount, and the agents' saves write to it.
        doc = await e2b_sandbox_repository.get_for_user(user_id)
        if doc is None:
            raise SandboxAcquisitionError(f"sandbox record for {user_id} vanished during renew")
        if not entry.ephemeral_workspace:
            mounted = await _ensure_mounted(resumed, _mount_env(user_id, doc.shard_id))
            if not mounted:
                entry.ephemeral_workspace = True
        entry.last_verified_at = time.monotonic()
        await e2b_sandbox_repository.touch_last_used(user_id, timestamp=_now())
        log.info(
            f"{LogTag.SANDBOX} renewed sandbox lifetime", user_id=user_id, sandbox_id=sandbox_id
        )


async def pause_idle_sandbox(user_id: str) -> bool:
    """Pause the user's running sandbox from any process once nobody used it in the idle window.

    Under the user's lock, so no command another replica starts during the
    save is frozen mid-run. The idle timer and keep-warm (a coding agent makes
    no GAIA calls) both pause through here. False when nothing was running or
    it is still in use.
    """
    pool = get_sandbox_pool()
    async with pool.distributed_lock(user_id):
        doc = await e2b_sandbox_repository.get_for_user(user_id)
        if doc is None or doc.state != E2bSandboxState.ACTIVE or doc.sandbox_id is None:
            return False
        if not await _idle_on_every_replica(user_id):
            return False
        entry = pool.get(user_id)
        if entry is not None and entry.refcount > 0:
            return False
        if entry is None:
            sbx = await _connect_sandbox(doc.sandbox_id, sandbox_lifetime_seconds(doc.template_id))
            if sbx is None:
                return False
            entry = PooledSandbox(sandbox=sbx, template_id=doc.template_id)
        await _cancel_pause_task(entry)
        paused = await _pause_sandbox(user_id, entry)
        # The pooled handle points at a frozen sandbox; the next acquire resumes it from the stored record.
        pool.evict(user_id)
        return paused


@contextlib.asynccontextmanager
async def acquire_sandbox(user_id: str) -> AsyncGenerator[CodingSandbox]:
    """Yield a live sandbox for the user, serialized per user with debounced pause.

    On self-host without an E2B key this yields the local Docker-exec backend
    and bypasses the E2B pool machinery entirely.
    """
    if not user_id:
        raise SandboxAcquisitionError("user_id is required")

    if await use_local_sandbox():
        async with _acquire_local_sandbox(user_id) as sbx:
            yield sbx
        return

    pool = get_sandbox_pool()
    template_id = await _template_for(user_id)
    async with pool.distributed_lock(user_id):
        acquire_started = time.perf_counter()
        async with fs_timer(FsOps.SBX_ACQUIRE):
            entry = await _acquire_or_create(user_id, template_id)
        record_phase_timing("sandbox_acquire", (time.perf_counter() - acquire_started) * 1000.0)
        entry.refcount += 1
        _record(refcount=entry.refcount)
        sandbox_dead = False
        try:
            yield entry.sandbox
        except Exception:
            # A tool op failed — could be the sandbox itself dying or just a
            # command error. Ask the official /health endpoint rather than parse
            # error text; owning eviction here means every tool gets it uniformly.
            sandbox_dead = await _liveness(entry.sandbox) == SandboxLiveness.GONE
            if sandbox_dead:
                _record(health_ok=False)
            raise
        else:
            entry.last_verified_at = time.monotonic()
        finally:
            entry.refcount -= 1
            if sandbox_dead:  # ty: ignore[redundant-condition-strict]  # ty does not follow the except branch into finally
                with contextlib.suppress(Exception):
                    await mark_sandbox_dead(user_id)
            else:
                with contextlib.suppress(Exception):
                    await e2b_sandbox_repository.touch_last_used(user_id, timestamp=_now())
                if entry.refcount <= 0:
                    _schedule_pause(user_id, entry)


async def _start_ephemeral_sandbox(
    user_id: str, *, local: bool, lifetime_seconds: int
) -> CodingSandbox:
    """Create a sandbox with no workspace of the user's: a bare local container or an unmounted E2B one."""
    if local:
        sbx = EphemeralDockerSandbox(user_id, lifetime_seconds=lifetime_seconds)
        async with fs_timer(FsOps.SBX_CREATE):
            await sbx.ensure_started()
        return sbx
    if not settings.E2B_TEMPLATE_ID:
        raise SandboxAcquisitionError("E2B_TEMPLATE_ID is not configured")
    return await _create_e2b_sandbox(
        settings.E2B_TEMPLATE_ID,
        lifetime_seconds=lifetime_seconds,
        metadata={"user_id": user_id, "ephemeral": "true"},
    )


@contextlib.asynccontextmanager
async def acquire_ephemeral_sandbox(
    user_id: str, *, lifetime_seconds: int
) -> AsyncGenerator[CodingSandbox]:
    """Yield a new sandbox holding none of the user's files, removed when the block exits.

    No workspace mount, record or lock, so nothing written in it reaches the user's own
    sandbox. Each is a sandbox creation: refused on a spent cost budget, then charged to the
    user's creation limit. lifetime_seconds also ends one whose removal failed.
    """
    if not user_id:
        raise SandboxAcquisitionError("user_id is required")
    local = await use_local_sandbox()
    await enforce_cost_budget(user_id, SANDBOX_CREATION_FEATURE_KEY)
    await _enforce_creation_limit(user_id)
    sbx = await _start_ephemeral_sandbox(user_id, local=local, lifetime_seconds=lifetime_seconds)
    _record(operation="acquire_ephemeral", source="create", created=True, sandbox_id=sbx.sandbox_id)
    try:
        yield sbx
    finally:
        try:
            await sbx.kill()
        except Exception as e:
            # Not raised over the run's own outcome: its lifetime still ends the sandbox.
            log.error(
                f"{LogTag.SANDBOX} ephemeral sandbox removal failed",
                sandbox_id=sbx.sandbox_id,
                user_id=user_id,
                error=str(e),
                error_type=type(e).__name__,
            )
