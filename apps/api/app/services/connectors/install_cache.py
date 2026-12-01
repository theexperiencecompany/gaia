"""E2B's install cache: an installed sandbox kept as a snapshot, found again by its install's hash.

The index is one Redis hash, cache key to the snapshot and when a call last used it. A
snapshot is taken before any credential reaches its sandbox, so it holds the install alone.
It is bounded: the least recently used snapshots past the cap, and any unused for the
retention window, are deleted in E2B and dropped from the index.
"""

import hashlib
import json
import time
from typing import TypedDict

from e2b import AsyncSandbox, SandboxException

from app.constants.connectors import (
    CONNECTOR_INSTALL_CACHE_KEY,
    CONNECTOR_INSTALL_CACHE_MAX_SNAPSHOTS,
    CONNECTOR_INSTALL_CACHE_RETENTION_DAYS,
)
from app.constants.log_tags import LogTag
from app.db.redis import redis_cache
from app.models.connector_models import CpuArch
from app.services.sandbox.lifecycle import E2BAccess
from shared.py.wide_events import log

_SECONDS_PER_DAY = 86_400
# Every E2B sandbox is x86_64, so a snapshot holds amd64 builds.
_E2B_ARCH = CpuArch.AMD64


class _Entry(TypedDict):
    snapshot_id: str
    used_at: int


def snapshot_key(domain: str | None, template: str, script: str) -> str:
    """Name the cache entry of one install: the cluster, the base template, the CPU and the script."""
    # Any separator names the same inputs.
    inputs = "\0".join((domain or "", template, _E2B_ARCH, script))  # pragma: no mutate
    return hashlib.sha256(inputs.encode()).hexdigest()


def _dump(snapshot_id: str) -> str:
    return json.dumps(_Entry(snapshot_id=snapshot_id, used_at=int(time.time())))


def _load(raw: str) -> _Entry | None:
    """Read one index entry; None when it is not an entry this module wrote."""
    try:
        entry = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if (
        isinstance(entry, dict)
        and isinstance(entry.get("snapshot_id"), str)
        and isinstance(entry.get("used_at"), int)
    ):
        return _Entry(snapshot_id=entry["snapshot_id"], used_at=entry["used_at"])
    return None


async def lookup(key: str) -> str | None:
    """Return the snapshot cached under key; an unreadable entry is dropped and reads as a miss."""
    raw = await redis_cache.client.hget(CONNECTOR_INSTALL_CACHE_KEY, key)
    if raw is None:
        return None
    entry = _load(raw)
    if entry is None:
        log.error(f"{LogTag.SANDBOX} connector install cache entry unreadable; dropped", key=key)
        await redis_cache.client.hdel(CONNECTOR_INSTALL_CACHE_KEY, key)
        return None
    return entry["snapshot_id"]


async def touch(key: str, snapshot_id: str) -> None:
    """Record that a call just started from the snapshot, so it is the last to be evicted."""
    await redis_cache.client.hset(CONNECTOR_INSTALL_CACHE_KEY, mapping={key: _dump(snapshot_id)})


async def store(key: str, snapshot_id: str, access: E2BAccess) -> str:
    """Index a new snapshot, evict what the bounds no longer hold, and return the snapshot key names.

    When a concurrent call indexed the same install first, this snapshot is deleted and that one returned.
    """
    if await redis_cache.client.hsetnx(CONNECTOR_INSTALL_CACHE_KEY, key, _dump(snapshot_id)):
        await _evict(access)
        return snapshot_id
    winner = await lookup(key)
    if winner is None:
        # The other call's entry went between the two reads: this snapshot takes its place.
        return await store(key, snapshot_id, access)
    await _delete(snapshot_id, access)
    return winner


async def drop(key: str, snapshot_id: str, access: E2BAccess) -> None:
    """Forget a snapshot no sandbox could start from, and delete what E2B still holds of it."""
    await redis_cache.client.hdel(CONNECTOR_INSTALL_CACHE_KEY, key)
    await _delete(snapshot_id, access)


def _evictable(entries: dict[str, _Entry], now: int) -> list[str]:
    """Return the keys past the retention window, then the least recently used past the cap."""
    cutoff = now - CONNECTOR_INSTALL_CACHE_RETENTION_DAYS * _SECONDS_PER_DAY
    by_age = sorted(entries, key=lambda key: entries[key]["used_at"])
    stale = [key for key in by_age if entries[key]["used_at"] < cutoff]
    kept = [key for key in by_age if key not in stale]
    overflow = max(len(kept) - CONNECTOR_INSTALL_CACHE_MAX_SNAPSHOTS, 0)
    return [*stale, *kept[:overflow]]


async def _evict(access: E2BAccess) -> None:
    raw = await redis_cache.client.hgetall(CONNECTOR_INSTALL_CACHE_KEY)
    entries = {key: entry for key, value in raw.items() if (entry := _load(value)) is not None}
    for key in _evictable(entries, int(time.time())):
        if await _delete(entries[key]["snapshot_id"], access):
            await redis_cache.client.hdel(CONNECTOR_INSTALL_CACHE_KEY, key)


async def _delete(snapshot_id: str, access: E2BAccess) -> bool:
    """Delete a snapshot in E2B; False when E2B refused, so its entry stays for the next eviction."""
    try:
        await AsyncSandbox.delete_snapshot(
            snapshot_id, api_key=access.api_key, domain=access.domain
        )
    except SandboxException as error:
        log.error(
            f"{LogTag.SANDBOX} connector install snapshot not deleted",
            snapshot=snapshot_id,
            error=str(error),
        )
        return False
    return True
