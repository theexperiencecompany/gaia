"""DistributedLock against real Redis.

Only real Redis proves this: the lock is a SET NX lease with a token-checked Lua
release, and the properties under test are what happens to that lease *over
time* — two processes must never hold it at once, a holder still working within
its budget must keep it via the watchdog, and a holder wedged past the max-hold
cap must be forcibly evicted so it can't freeze the system forever.

These are the guarantees run_idempotent leans on to stop a cold-start replica
herd from each re-embedding the whole tool catalog: the herd serializes on the
lease, and a follower that acquires after the leader finishes re-runs the
now-empty diff instead of racing it.
"""

from __future__ import annotations

import asyncio

import pytest

from app.utils.redis_lock import DistributedLock
from tests.integration.real.db_fixtures import LeaseRenewals

LOCK_KEY = "test:distributed-lock"


def _lock(**overrides) -> DistributedLock:
    timing = {
        "lease_seconds": 30,
        "acquire_timeout_seconds": 10,
        "renew_seconds": 10,
        "max_hold_seconds": 300,
    }
    timing.update(overrides)
    return DistributedLock(LOCK_KEY, **timing)


@pytest.mark.service
class TestDistributedLock:
    async def test_two_holders_do_not_overlap(
        self, real_redis, lock_refused: asyncio.Event
    ) -> None:
        """A second holder of the same key must wait for the first to release."""
        order: list[str] = []
        entered = asyncio.Event()

        async def first() -> None:
            async with _lock().hold() as held:
                assert held is True
                order.append("A:enter")
                entered.set()
                await lock_refused.wait()
                order.append("A:exit")

        async def second() -> None:
            await entered.wait()
            async with _lock().hold() as held:
                assert held is True
                order.append("B:enter")

        await asyncio.gather(first(), second())

        assert order == ["A:enter", "A:exit", "B:enter"]

    async def test_holder_keeps_lease_past_ttl(
        self, real_redis, lease_renewals: LeaseRenewals, lock_refused: asyncio.Event
    ) -> None:
        """Lease is 1s but max-hold is generous, so the watchdog renews and the waiter must not enter while the holder is still inside."""
        timing = {"lease_seconds": 1, "renew_seconds": 0.3, "max_hold_seconds": 30}
        entered = asyncio.Event()
        waiter_inside = False

        async def holder() -> None:
            async with _lock(**timing).hold() as held:
                assert held is True
                entered.set()
                await lock_refused.wait()
                await lease_renewals.outlive(leases=2, lease_seconds=1, renew_seconds=0.3)
                assert waiter_inside is False

        async def waiter() -> None:
            nonlocal waiter_inside
            await entered.wait()
            async with _lock(**timing).hold() as held:
                assert held is True
                waiter_inside = True

        await asyncio.gather(holder(), waiter())
        assert waiter_inside is True

    async def test_wedged_holder_is_evicted_after_max_hold(self, real_redis) -> None:
        """The watchdog stops renewing at the max-hold cap, so a waiter acquires while the wedged holder is still inside its critical section."""
        entered, evicted = asyncio.Event(), asyncio.Event()

        async def wedged_holder() -> None:
            # max_hold == lease: renewal is capped almost immediately, so the lease
            # expires ~one lease after acquire even though this never lets go.
            async with _lock(lease_seconds=1, renew_seconds=0.3, max_hold_seconds=1).hold() as held:
                assert held is True
                entered.set()
                await evicted.wait()

        async def waiter() -> None:
            await entered.wait()
            async with _lock(
                lease_seconds=1, acquire_timeout_seconds=20, renew_seconds=0.3
            ).hold() as held:
                assert held is True, "the wedged holder was never evicted"
                evicted.set()

        await asyncio.gather(wedged_holder(), waiter())

    async def test_yields_false_when_contended_past_acquire_window(self, real_redis) -> None:
        """A waiter that can't get the lease within its window yields False."""
        async with _lock().hold() as held:
            assert held is True
            async with _lock(acquire_timeout_seconds=0.2).hold() as second:
                assert second is False

    async def test_run_idempotent_serializes_the_herd(
        self, real_redis, lock_refused: asyncio.Event
    ) -> None:
        """Concurrent idempotent runs on one key never overlap their work."""
        order: list[str] = []

        async def work(tag: str) -> None:
            order.append(f"{tag}:enter")
            await lock_refused.wait()
            order.append(f"{tag}:exit")

        await asyncio.gather(
            _lock().run_idempotent(lambda: work("A")), _lock().run_idempotent(lambda: work("B"))
        )

        # Both ran, and neither's critical section interleaved with the other's.
        assert order in (
            ["A:enter", "A:exit", "B:enter", "B:exit"],
            ["B:enter", "B:exit", "A:enter", "A:exit"],
        )
