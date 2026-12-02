"""In-process E2B sandbox pool.

The pool holds a single live AsyncSandbox per user_id. Reuse across tool
calls avoids reconnecting to E2B's control plane for every command. The pool
also exposes per-user asyncio.Lock + refcount used by the lifecycle layer to
serialize calls and time pause-on-idle correctly.

The pool is per-API-process, not cross-process. Two API replicas operating on
the same user will each hold their own AsyncSandbox handle; E2B coordinates
the underlying sandbox state. That's fine — the lifecycle layer reconciles via
the Mongo e2b_sandboxes doc as the source of truth for sandbox_id.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
import contextlib
from dataclasses import dataclass, field
import time

from e2b import AsyncSandbox

from app.config.settings import settings
from app.constants.connectors import DEFAULT_E2B_CONNECTOR_TEMPLATE
from app.constants.log_tags import LogTag
from app.constants.providers import CredentialProviderName
from app.constants.sandbox import (
    SANDBOX_LIFETIME_SECONDS,
    SANDBOX_LOCK_ACQUIRE_TIMEOUT_SECONDS,
    SANDBOX_LOCK_LEASE_SECONDS,
    SANDBOX_LOCK_MAX_HOLD_SECONDS,
    SANDBOX_LOCK_RENEW_SECONDS,
)
from app.core.lazy_loader import MissingKeyStrategy, lazy_provider
from app.services.providers.provider_credentials_service import (
    resolve as resolve_e2b_config,
)
from app.services.sandbox.errors import SandboxAcquisitionError
from app.services.sandbox.shard_router import shard_for
from app.services.storage.metrics import set_sandbox_pool_size
from app.utils.redis_lock import DistributedLock
from shared.py.wide_events import log

SANDBOX_LOCK_KEY_PREFIX = "lock:sandbox:"


@dataclass
class PooledSandbox:
    """Reference to a live AsyncSandbox plus per-user concurrency primitives."""

    sandbox: AsyncSandbox
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    refcount: int = 0
    pause_task: asyncio.Task[None] | None = None
    last_canary_ts: str | None = None
    # monotonic timestamp of the last sandbox kill-timer refresh (set_timeout)
    timeout_refreshed_at: float = 0.0
    template_id: str | None = None


class SandboxPool:
    """Per-user in-process cache of AsyncSandbox handles."""

    def __init__(self) -> None:
        self._entries: dict[str, PooledSandbox] = {}
        self._lock_registry: dict[str, asyncio.Lock] = {}
        # Guards mutation of _entries and _lock_registry themselves.
        self._registry_lock = asyncio.Lock()
        # Shards we have ever published a count for. Tracked so transitions
        # to zero re-publish 0 explicitly (Prometheus gauges otherwise hold
        # their last positive value indefinitely).
        self._known_shards: set[int] = set()
        # Seed warm-pool gauges at zero for each shard so the dashboard renders
        # a flat zero line instead of "No data" until the warm pool populates entries.
        for shard in range(max(1, settings.JUICEFS_NUM_SHARDS)):
            set_sandbox_pool_size("warm", str(shard), 0)

    async def get_lock(self, user_id: str) -> asyncio.Lock:
        """Return the per-user lock, creating it on first access."""
        async with self._registry_lock:
            lock = self._lock_registry.get(user_id)
            if lock is None:
                lock = asyncio.Lock()
                self._lock_registry[user_id] = lock
            return lock

    def get(self, user_id: str) -> PooledSandbox | None:
        """Return the user's pooled sandbox entry, or None if not cached."""
        return self._entries.get(user_id)

    def put(self, user_id: str, entry: PooledSandbox) -> None:
        """Cache entry as the user's pooled sandbox and republish pool size."""
        self._entries[user_id] = entry
        self._publish_size()

    def evict(self, user_id: str) -> PooledSandbox | None:
        """Remove and return the user's pooled entry (keeps its lock); republish size."""
        # Deliberately does NOT prune _lock_registry: a concurrent acquirer
        # mid-`get_lock`->`acquire` could be handed a different Lock object,
        # breaking mutual exclusion. Growth is bounded (distinct active users) and resets on deploy.
        removed = self._entries.pop(user_id, None)
        if removed is not None:
            self._publish_size()
        return removed

    def all(self) -> dict[str, PooledSandbox]:
        """Return a snapshot copy of all pooled entries keyed by user id."""
        return dict(self._entries)

    @contextlib.asynccontextmanager
    async def distributed_lock(self, user_id: str) -> AsyncIterator[None]:
        """Serialize sandbox acquisition for one user across every replica.

        Two locks answer different questions: the in-process asyncio.Lock
        collapses this pod's concurrent acquirers so only one talks to Redis,
        and the Redis lease then serializes against the other pods. Failing
        to take the Redis lease raises rather than proceeding silently.
        """
        async with await self.get_lock(user_id):
            async with _redis_user_lock(user_id):
                yield

    def _publish_size(self) -> None:
        """Recompute per-shard pool occupancy and publish to Prometheus.

        Walks _entries once, buckets by shard_for(user_id), and emits one
        gauge per shard — re-publishing 0 for now-empty shards so the gauge
        falls instead of holding its last positive value. O(N) in active
        users; cheap today.
        """
        counts: dict[int, int] = {}
        # Snapshot keys: a concurrent put/evict from another user's acquire can
        # mutate _entries, and iterating a dict mid-mutation raises RuntimeError.
        for user_id in list(self._entries):
            shard = shard_for(user_id)
            counts[shard] = counts.get(shard, 0) + 1
        for shard, n in counts.items():
            set_sandbox_pool_size("user", str(shard), n)
            self._known_shards.add(shard)
        for shard in self._known_shards - counts.keys():
            set_sandbox_pool_size("user", str(shard), 0)


_pool_singleton: SandboxPool | None = None


@lazy_provider(
    name="e2b_sandbox_pool",
    required_keys=[],
    strategy=MissingKeyStrategy.WARN,
)
async def init_sandbox_pool() -> SandboxPool:
    """Lazy-provider factory; also memoizes the module-level singleton.

    Registered with @lazy_provider purely to expose the E2B_API_KEY
    dependency to provider_registration. The @lazy_provider decorator
    wraps the return value, so callers should use get_sandbox_pool() to
    get the unwrapped SandboxPool instance.
    """
    global _pool_singleton
    if _pool_singleton is None:
        log.info(f"{LogTag.SANDBOX} initializing pool")
        _pool_singleton = SandboxPool()
    config = await resolve_e2b_config(CredentialProviderName.E2B)
    if config is None:
        log.warning(
            "E2B is not configured (no stored credential and no E2B_API_KEY): "
            "hosted sandboxes are unavailable. On self-host, coding tools "
            "fall back to the local Docker backend."
        )
    elif settings.E2B_CONNECTOR_TEMPLATE == DEFAULT_E2B_CONNECTOR_TEMPLATE:
        log.warning(
            f"{LogTag.SANDBOX} connector calls run on the stock E2B template, so each one "
            "downloads its CLI first; build one with `mise connectors:template` "
            "and set E2B_CONNECTOR_TEMPLATE",
            e2b_template_id=settings.E2B_CONNECTOR_TEMPLATE,
        )
    return _pool_singleton


@contextlib.asynccontextmanager
async def _redis_user_lock(user_id: str) -> AsyncIterator[None]:
    """Hold the cross-replica lease for user_id for the duration of the block.

    Correctness-critical: a failed acquire (another replica held it past the
    window, or Redis is unavailable) raises rather than entering the critical
    section unprotected. The lease is short and watchdog-renewed, so a dead
    pod frees the user within SANDBOX_LOCK_LEASE_SECONDS.
    """
    lock = DistributedLock(
        f"{SANDBOX_LOCK_KEY_PREFIX}{user_id}",
        lease_seconds=SANDBOX_LOCK_LEASE_SECONDS,
        acquire_timeout_seconds=SANDBOX_LOCK_ACQUIRE_TIMEOUT_SECONDS,
        renew_seconds=SANDBOX_LOCK_RENEW_SECONDS,
        max_hold_seconds=SANDBOX_LOCK_MAX_HOLD_SECONDS,
    )
    async with lock.hold() as held:
        if not held:
            raise SandboxAcquisitionError(
                "could not acquire the cross-replica sandbox lease for this user "
                "(another replica held it past the wait window, or Redis is unavailable)"
            )
        yield


def get_sandbox_pool() -> SandboxPool:
    """Return the SandboxPool singleton, synchronously.

    The pool itself does no I/O at construction time, so we don't need the
    full providers.aget machinery here. Initializes on first call.
    """
    global _pool_singleton
    if _pool_singleton is None:
        log.info(f"{LogTag.SANDBOX} initializing pool")
        _pool_singleton = SandboxPool()
    return _pool_singleton


def is_agent_lab_template(template_id: str | None) -> bool:
    """Whether template_id is the configured agent-lab template; never true when none is configured."""
    lab_template = settings.E2B_AGENT_LAB_TEMPLATE_ID
    return lab_template is not None and template_id == lab_template


def sandbox_lifetime_seconds(template_id: str | None) -> int:
    """Return the kill-timer lifetime for a sandbox built from template_id: the lab setting, else 1h."""
    return (
        settings.E2B_AGENT_LAB_LIFETIME_SECONDS
        if is_agent_lab_template(template_id)
        else SANDBOX_LIFETIME_SECONDS
    )


async def refresh_sandbox_timeout(entry: PooledSandbox) -> bool:
    """Refresh the sandbox kill timer once half its lifetime has passed since the last refresh.

    Half the lifetime skips a set_timeout round trip on every tool call. Not
    immortality: E2B still ends a sandbox at its team's cap from the start;
    only a pause and resume (lifecycle.renew_sandbox) restarts that clock.
    """
    lifetime = sandbox_lifetime_seconds(entry.template_id)
    if time.monotonic() - entry.timeout_refreshed_at <= lifetime // 2:
        return False
    try:
        await entry.sandbox.set_timeout(lifetime)
    except Exception as e:
        log.warning(
            f"{LogTag.SANDBOX} timeout refresh failed",
            error=str(e),
            error_type=type(e).__name__,
        )
        return False
    entry.timeout_refreshed_at = time.monotonic()
    return True
