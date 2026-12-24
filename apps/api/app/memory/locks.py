"""The memory engine's Redis lock: one writer at a time where two would each miss the other's work."""

from app.constants.memory import (
    MEMORY_LOCK_ACQUIRE_TIMEOUT_SECONDS,
    MEMORY_LOCK_LEASE_SECONDS,
    MEMORY_LOCK_MAX_HOLD_SECONDS,
    MEMORY_LOCK_RENEW_SECONDS,
)
from app.utils.redis_lock import DistributedLock


def memory_lock(key: str) -> DistributedLock:
    """Build the lock with the engine's timings.

    Callers write whether or not it was taken: with Redis down, or a holder past the
    wait, a possible duplicate fact beats a lost one.
    """
    return DistributedLock(
        key,
        lease_seconds=MEMORY_LOCK_LEASE_SECONDS,
        acquire_timeout_seconds=MEMORY_LOCK_ACQUIRE_TIMEOUT_SECONDS,
        renew_seconds=MEMORY_LOCK_RENEW_SECONDS,
        max_hold_seconds=MEMORY_LOCK_MAX_HOLD_SECONDS,
    )
