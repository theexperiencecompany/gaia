"""The memory engine's lock gives up waiting, and lets go, when it is meant to."""

from unittest.mock import patch

import pytest

from app.constants.memory import (
    MEMORY_LOCK_ACQUIRE_TIMEOUT_SECONDS,
    MEMORY_LOCK_LEASE_SECONDS,
    MEMORY_LOCK_MAX_HOLD_SECONDS,
    MEMORY_LOCK_RENEW_SECONDS,
)
from app.memory import locks


@pytest.mark.unit
def test_the_lock_is_built_with_every_one_of_the_engines_timings() -> None:
    with patch.object(locks, "DistributedLock") as lock:
        assert locks.memory_lock("k") is lock.return_value

    lock.assert_called_once_with(
        "k",
        lease_seconds=MEMORY_LOCK_LEASE_SECONDS,
        acquire_timeout_seconds=MEMORY_LOCK_ACQUIRE_TIMEOUT_SECONDS,
        renew_seconds=MEMORY_LOCK_RENEW_SECONDS,
        max_hold_seconds=MEMORY_LOCK_MAX_HOLD_SECONDS,
    )
