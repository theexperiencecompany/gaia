"""account_deletions on real Postgres: one request, one claim at a time, and restore against erase.

The race is the dangerous part: a restore that reports success must mean nothing is ever erased,
and once a run holds the account no restore may succeed. Both orders are forced with a real lock.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, text, update
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser, await_lock_wait
from tests.helpers import present

from app.constants.account_deletion import DeletionSurface
from app.db.repositories.account_deletions import account_deletion_repository
from app.db.repositories.users import user_repository
from app.db.tables.account_deletions import AccountDeletionRow
from app.db.unit_of_work import unit_of_work
from app.models.account_deletion_models import AccountDeletionDocument
from app.models.payment_models import PlanType
from shared.py.ids import new_object_id

ASKED = datetime(2026, 11, 1, 9, tzinfo=UTC)
LEASE = timedelta(minutes=30)
RETRY = timedelta(minutes=50)


def _deletion(user_id: str, *, erase_after: datetime) -> AccountDeletionDocument:
    return AccountDeletionDocument(
        user_id=user_id,
        requested_at=ASKED,
        erase_after=erase_after,
        surface=DeletionSurface.WEB,
        plan=PlanType.PRO,
        had_subscription=True,
        connected_apps=["gmail"],
    )


async def _waiting(make_user: MakeUser, *, due: bool = True) -> str:
    user_id = await make_user(new_object_id())
    now = datetime.now(UTC)
    offset = timedelta(hours=-1) if due else timedelta(days=14)
    assert await account_deletion_repository.open(_deletion(user_id, erase_after=now + offset))
    return user_id


async def _pass_time(engine: AsyncEngine) -> None:
    """Bring every wait to its end, as a lease or a retry delay passing would."""
    async with engine.begin() as connection:
        await connection.execute(text("UPDATE account_deletions SET run_after = now()"))


async def test_a_second_request_keeps_the_first_date(make_user: MakeUser) -> None:
    user_id = await _waiting(make_user, due=False)
    first = present(await account_deletion_repository.get(user_id))

    again = await account_deletion_repository.open(
        _deletion(user_id, erase_after=first.erase_after + timedelta(days=5))
    )

    assert not again
    assert present(await account_deletion_repository.get(user_id)).erase_after == first.erase_after


async def test_the_user_carries_the_date_and_loses_it_with_the_restore(make_user: MakeUser) -> None:
    user_id = await _waiting(make_user, due=False)
    stored = present(await account_deletion_repository.get(user_id))

    locked = present(await user_repository.refresh(user_id))
    assert present(locked.deletion).erase_after == stored.erase_after
    assert present(await user_repository.get(user_id)).deletion == locked.deletion

    assert await account_deletion_repository.withdraw(user_id)
    await user_repository.refresh(user_id)
    assert present(await user_repository.get(user_id)).deletion is None


async def test_work_of_a_request_taken_back_is_not_done_for_the_next_one(
    make_user: MakeUser,
) -> None:
    user_id = await _waiting(make_user, due=False)
    other = await make_user(new_object_id())

    assert await account_deletion_repository.is_request(user_id, ASKED)
    assert not await account_deletion_repository.is_request(user_id, ASKED - timedelta(days=1))
    assert not await account_deletion_repository.is_request(other, ASKED)


async def test_only_an_account_past_its_date_is_claimed(make_user: MakeUser) -> None:
    await _waiting(make_user, due=False)
    due = await _waiting(make_user)

    claimed = present(await account_deletion_repository.claim_due(LEASE))

    assert (claimed.user_id, claimed.attempts) == (due, 1)
    assert await account_deletion_repository.claim_due(LEASE) is None


async def test_the_account_due_longest_goes_first(
    make_user: MakeUser, pg_engine: AsyncEngine
) -> None:
    later, first = await _waiting(make_user), await _waiting(make_user)
    async with pg_engine.begin() as connection:
        await connection.execute(
            text(
                "UPDATE account_deletions SET erase_after = now() - interval '9 days' WHERE user_id = :id"
            ),
            {"id": first},
        )
    claims = [await account_deletion_repository.claim_due(LEASE) for _ in range(2)]
    assert [present(claim).user_id for claim in claims] == [first, later]


async def test_an_account_is_due_at_the_very_moment_named(make_user: MakeUser) -> None:
    due = await _waiting(make_user, due=False)

    @unit_of_work
    async def claim_at_that_moment() -> AccountDeletionDocument | None:
        # One transaction has one now(), so the date and the claim are the same instant.
        await account_deletion_repository._rowcount(
            update(AccountDeletionRow).values(erase_after=func.now(), run_after=func.now())
        )
        return await account_deletion_repository.claim_due(LEASE)

    assert present(await claim_at_that_moment()).user_id == due


async def test_concurrent_runs_never_claim_one_account_twice(make_user: MakeUser) -> None:
    waiting = {await _waiting(make_user) for _ in range(4)}

    claims = await asyncio.gather(*(account_deletion_repository.claim_due(LEASE) for _ in range(8)))

    assert sorted(claim.user_id for claim in claims if claim) == sorted(waiting)


async def test_a_killed_runs_account_comes_back_after_its_lease(
    make_user: MakeUser, pg_engine: AsyncEngine
) -> None:
    user_id = await _waiting(make_user)
    await account_deletion_repository.claim_due(LEASE)
    assert await account_deletion_repository.claim_due(LEASE) is None

    await _pass_time(pg_engine)

    again = present(await account_deletion_repository.claim_due(LEASE))
    assert (again.user_id, again.attempts) == (user_id, 2)


async def test_a_failed_run_keeps_its_error_and_waits_for_the_next(
    make_user: MakeUser, pg_engine: AsyncEngine
) -> None:
    user_id = await _waiting(make_user)
    claimed = present(await account_deletion_repository.claim_due(LEASE))

    assert await account_deletion_repository.record_failure(
        user_id, claimed.attempts, "posthog: 500", RETRY
    )

    async with pg_engine.connect() as connection:
        kept = (
            await connection.execute(
                text(
                    "SELECT last_error, run_after > now() + interval '45 min' FROM account_deletions"
                )
            )
        ).one()
    assert tuple(kept) == ("posthog: 500", True)
    assert await account_deletion_repository.claim_due(LEASE) is None


async def test_a_run_whose_lease_lapsed_cannot_report_over_the_one_that_took_over(
    make_user: MakeUser, pg_engine: AsyncEngine
) -> None:
    user_id = await _waiting(make_user)
    await account_deletion_repository.claim_due(LEASE)
    await _pass_time(pg_engine)
    await account_deletion_repository.claim_due(LEASE)

    assert not await account_deletion_repository.record_failure(user_id, 1, "late", RETRY)


async def test_a_restore_after_a_claim_is_refused(make_user: MakeUser) -> None:
    user_id = await _waiting(make_user)
    await account_deletion_repository.claim_due(LEASE)

    assert not await account_deletion_repository.withdraw(user_id)
    assert await account_deletion_repository.get(user_id) is not None


async def test_a_restore_waiting_on_an_open_claim_loses(
    make_user: MakeUser, pg_engine: AsyncEngine
) -> None:
    user_id = await _waiting(make_user)
    claimed, commit = asyncio.Event(), asyncio.Event()

    @unit_of_work
    async def claim() -> None:
        assert await account_deletion_repository.claim_due(LEASE) is not None
        claimed.set()
        await commit.wait()

    claiming = asyncio.create_task(claim())
    await claimed.wait()
    restoring = asyncio.create_task(account_deletion_repository.withdraw(user_id))
    await await_lock_wait(pg_engine)
    commit.set()
    await claiming

    assert await restoring is False
    assert present(await account_deletion_repository.get(user_id)).attempts == 1


async def test_a_claim_skips_an_account_an_open_restore_holds(make_user: MakeUser) -> None:
    user_id = await _waiting(make_user)
    withdrawn, commit = asyncio.Event(), asyncio.Event()

    @unit_of_work
    async def restore() -> bool:
        ended = await account_deletion_repository.withdraw(user_id)
        withdrawn.set()
        await commit.wait()
        return ended

    restoring = asyncio.create_task(restore())
    await withdrawn.wait()
    assert await account_deletion_repository.claim_due(LEASE) is None
    commit.set()

    assert await restoring is True
    assert await account_deletion_repository.claim_due(LEASE) is None


pytestmark = pytest.mark.usefixtures("pg_engine")
