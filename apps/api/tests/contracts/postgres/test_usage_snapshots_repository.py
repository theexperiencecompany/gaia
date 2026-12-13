"""UsageSnapshotsRepository on real Postgres: one row per user per hour, merged in place."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
import time_machine

from app.db.repositories.usage_snapshots import UsageSnapshotsRepository
from app.models.payment_models import PlanType
from app.models.usage_models import FeatureUsage, UsagePeriod, UserUsageSnapshot

USER = "6812f0b3c9a14e2b7d5a91cc"
OTHER = "6812f0b3c9a14e2b7d5a91cd"
NOW = datetime.now(UTC)
RESET = datetime(2026, 12, 1, tzinfo=UTC)

pytestmark = pytest.mark.usefixtures("pg_engine")


@pytest.fixture
async def repo(make_user: MakeUser) -> UsageSnapshotsRepository:
    for user in (USER, OTHER):
        await make_user(user)
    return UsageSnapshotsRepository()


def _feature(used: int) -> FeatureUsage:
    return FeatureUsage(
        feature_key="chat",
        period=UsagePeriod.MONTH,
        used=used,
        limit=100,
        reset_time=RESET,
        updated_at=RESET,
    )


def _snap(
    user_id: str = USER, plan_type: PlanType = PlanType.FREE, used: int = 1
) -> UserUsageSnapshot:
    return UserUsageSnapshot(user_id=user_id, plan_type=plan_type, features=[_feature(used)])


async def _count(engine: AsyncEngine) -> int:
    async with engine.begin() as connection:
        return int(
            (await connection.execute(text("SELECT count(*) FROM usage_snapshots"))).scalar_one()
        )


class TestUpsertHourly:
    async def test_a_second_write_in_the_hour_merges_into_the_same_row(self, repo, pg_engine):
        # mid-hour, so the two writes cannot straddle an hour boundary
        with time_machine.travel(NOW.replace(minute=30), tick=False):
            first = await repo.upsert_hourly(_snap(plan_type=PlanType.FREE, used=1))
            second = await repo.upsert_hourly(_snap(plan_type=PlanType.PRO, used=5))

        assert second == first
        assert await _count(pg_engine) == 1
        [merged] = await repo.history_for_user(USER, since=NOW - timedelta(days=1))
        assert (merged.id, merged.plan_type) == (first, "pro")
        assert merged.features == [_feature(5)]
        assert merged.snapshot_date == NOW.replace(minute=0, second=0, microsecond=0)

    async def test_a_row_from_an_earlier_hour_is_left_alone(self, repo, pg_engine):
        earlier = await repo.upsert_hourly(_snap(used=1))
        async with pg_engine.begin() as connection:
            await connection.execute(
                text("UPDATE usage_snapshots SET snapshot_date = snapshot_date - interval '1 hour'")
            )

        current = await repo.upsert_hourly(_snap(used=9))

        assert current != earlier
        assert await _count(pg_engine) == 2
        stored = await repo.get(earlier, user_id=USER)
        assert stored is not None and stored.features == [_feature(1)]

    async def test_another_users_hour_is_never_merged_into(self, repo, pg_engine):
        mine = await repo.upsert_hourly(_snap(USER))

        theirs = await repo.upsert_hourly(_snap(OTHER))

        assert theirs != mine
        assert await _count(pg_engine) == 2

    async def test_a_snapshot_of_the_next_hour_is_not_merged_into(self, repo, pg_engine):
        next_hour = await repo.create(
            UserUsageSnapshot(
                user_id=USER,
                plan_type=PlanType.FREE,
                snapshot_date=datetime(2026, 3, 1, 11, tzinfo=UTC),
            )
        )

        with time_machine.travel(datetime(2026, 3, 1, 10, 30, tzinfo=UTC), tick=False):
            current = await repo.upsert_hourly(_snap(USER))

        assert current != next_hour.id
        assert await _count(pg_engine) == 2


class TestHistoryForUser:
    async def test_a_snapshot_created_exactly_at_since_is_included(self, repo):
        created = await repo.create(
            UserUsageSnapshot(user_id=USER, plan_type=PlanType.FREE, created_at=NOW)
        )

        assert [s.id for s in await repo.history_for_user(USER, since=NOW)] == [created.id]

    async def test_history_is_scoped_to_the_user_and_the_since_bound(self, repo):
        await repo.upsert_hourly(_snap(USER))
        await repo.upsert_hourly(_snap(OTHER))

        assert [
            s.user_id for s in await repo.history_for_user(USER, since=NOW - timedelta(days=1))
        ] == [USER]
        assert await repo.history_for_user(USER, since=NOW + timedelta(days=1)) == []

    async def test_history_is_newest_first(self, repo):
        old = await repo.create(
            UserUsageSnapshot(
                user_id=USER, plan_type=PlanType.FREE, created_at=NOW - timedelta(days=2)
            )
        )
        new = await repo.create(
            UserUsageSnapshot(
                user_id=USER, plan_type=PlanType.FREE, created_at=NOW - timedelta(days=1)
            )
        )

        history = await repo.history_for_user(USER, since=NOW - timedelta(days=3))

        assert [s.id for s in history] == [new.id, old.id]


async def test_delete_all_for_user_drops_only_that_users_rows(repo, pg_engine):
    await repo.upsert_hourly(_snap(USER))
    await repo.upsert_hourly(_snap(OTHER))

    assert await repo.delete_all_for_user(USER) == 1
    assert await _count(pg_engine) == 1
