"""The last_active_at backfill: a dry run writes nothing, and --apply only ever moves a user forward."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime

from motor.motor_asyncio import AsyncIOMotorCollection
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db.repositories.users import user_repository
from app.models.user_models import UserDocument
from scripts import backfill_last_active_at as backfill

BEHIND = "64f1c0ffee0000000000aaa1"
AHEAD = "64f1c0ffee0000000000aaa2"
BEHIND_LAST_ACTIVE = datetime(2026, 10, 1, tzinfo=UTC)
AHEAD_LAST_ACTIVE = datetime(2026, 11, 20, tzinfo=UTC)
LATEST_METERED_DAY = datetime(2026, 11, 15, tzinfo=UTC)


@pytest.fixture
async def usage(
    raw_collection: AsyncIOMotorCollection, pg_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[AsyncIOMotorCollection]:
    """Point the script at a per-test usage_daily collection and seed one user behind their metered day and one ahead."""
    monkeypatch.setattr(backfill, "usage_daily_collection", raw_collection)
    for user_id in (BEHIND, AHEAD):
        await user_repository.delete(user_id)
        await user_repository.create(UserDocument(id=user_id, email=f"{user_id}@example.com"))
    await user_repository.set_last_active(BEHIND, BEHIND_LAST_ACTIVE)
    await user_repository.set_last_active(AHEAD, AHEAD_LAST_ACTIVE)
    await raw_collection.insert_many(
        [
            {"user_id": BEHIND, "date": "2026-11-15", "count": 3},
            {"user_id": BEHIND, "date": "2026-11-10", "count": 1},
            {"user_id": BEHIND, "date": "2026-11-18", "count": 0},
            {"user_id": AHEAD, "date": "2026-11-01", "count": 2},
        ]
    )
    yield raw_collection
    for user_id in (BEHIND, AHEAD):
        await user_repository.delete(user_id)


async def _last_active(user_id: str) -> datetime | None:
    dates = await user_repository.get_activity_dates(user_id)
    assert dates is not None
    return dates.last_active_at


async def test_a_dry_run_counts_the_users_behind_and_writes_nothing(
    usage: AsyncIOMotorCollection,
) -> None:
    assert await backfill.backfill(apply=False) == 1

    assert await _last_active(BEHIND) == BEHIND_LAST_ACTIVE
    assert await _last_active(AHEAD) == AHEAD_LAST_ACTIVE


async def test_apply_raises_only_the_users_behind_to_their_latest_metered_day(
    usage: AsyncIOMotorCollection,
) -> None:
    assert await backfill.backfill(apply=True) == 1

    assert await _last_active(BEHIND) == LATEST_METERED_DAY
    assert await _last_active(AHEAD) == AHEAD_LAST_ACTIVE
    assert await backfill.backfill(apply=True) == 0


@pytest.mark.regression
async def test_a_usage_row_metered_to_a_non_user_actor_is_skipped_not_fatal(
    usage: AsyncIOMotorCollection,
) -> None:
    """Regression: a "system" usage row crashed the release migration on an ObjectId parse."""
    await usage.insert_one({"user_id": "system", "date": "2026-11-20", "count": 5})

    assert await backfill.backfill(apply=True) == 1

    assert await _last_active(BEHIND) == LATEST_METERED_DAY
