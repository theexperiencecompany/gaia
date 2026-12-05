"""BriefingStateRepository on real Postgres: one row per user, every write an upsert, bags as child rows."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import ColumnElement, func, select
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.brief_schedule_helpers import NO_BRIEFS, make_schedule
from tests.contracts.postgres.conftest import MakeUser

from app.constants.briefing import BriefingBag, DailyBriefDays, EditionChoice
from app.db.postgresql import Base
from app.db.repositories.briefing_state import BriefingStateRepository
from app.db.repositories.errors import AlreadyExistsError
from app.db.tables.briefings import BriefingShuffleBagRow, BriefingStateRow
from app.models.briefing_state_models import (
    BriefingStateDocument,
    BriefingStateUpdate,
    BriefingWindDown,
    ShuffleBag,
)

USER = "64f1c0ffee0000000000aaa1"
OTHER = "64f1c0ffee0000000000aaa2"


@pytest.fixture
async def repo(make_user: MakeUser) -> BriefingStateRepository:
    for user_id in (USER, OTHER):
        await make_user(user_id)
    return BriefingStateRepository()


async def _rows(engine: AsyncEngine, table: type[Base], *where: ColumnElement[bool]) -> int:
    async with engine.connect() as connection:
        count = await connection.scalar(select(func.count()).select_from(table).where(*where))
    return int(count or 0)


def _stamped_now(stamp: datetime | None, before: datetime) -> bool:
    return stamp is not None and before <= stamp <= datetime.now(UTC)


def _just_before() -> datetime:
    return datetime.now(UTC) - timedelta(microseconds=1)


class TestAUserWithNoRow:
    async def test_reads_as_every_default_and_writes_nothing(
        self, repo: BriefingStateRepository, pg_engine: AsyncEngine
    ) -> None:
        assert await repo.get(USER) is None
        assert await repo.state_for(USER) == BriefingStateDocument(user_id=USER)
        assert await _rows(pg_engine, BriefingStateRow) == 0

    async def test_clearing_what_was_never_set_creates_no_row(
        self, repo: BriefingStateRepository, pg_engine: AsyncEngine
    ) -> None:
        await repo.clear_wind_down(USER)

        assert await _rows(pg_engine, BriefingStateRow) == 0

    async def test_a_row_with_no_schedule_reads_the_default_schedule(
        self, repo: BriefingStateRepository
    ) -> None:
        await repo.upsert(USER, BriefingStateUpdate(editions={"menu": EditionChoice.OFF}))

        stored = await repo.state_for(USER)
        assert stored == BriefingStateDocument(
            id=stored.id, user_id=USER, editions={"menu": EditionChoice.OFF}
        )


class TestOneRowPerUser:
    async def test_every_write_lands_on_the_users_one_row(
        self, repo: BriefingStateRepository, pg_engine: AsyncEngine
    ) -> None:
        schedule = make_schedule(days=DailyBriefDays.WEEKDAYS, hour=7)
        bag = ShuffleBag(order=["memo", "swiss"], index=1)

        await repo.upsert(USER, BriefingStateUpdate(schedule=schedule))
        await repo.upsert(USER, BriefingStateUpdate(editions={"menu": EditionChoice.OFF}))
        await repo.set_bag(USER, BriefingBag.EDITION_FAMILY, bag)
        await repo.set_idle_day(USER, idle_days=1, date_str="2026-11-18")
        await repo.mark_day_zero_hello_sent(USER, "telegram")
        await repo.upsert(OTHER, BriefingStateUpdate(schedule=make_schedule(hour=9)))

        assert await _rows(pg_engine, BriefingStateRow, BriefingStateRow.user_id == USER) == 1
        assert await _rows(pg_engine, BriefingStateRow) == 2
        stored = await repo.state_for(USER)
        assert (stored.schedule, stored.editions, stored.shuffle_bags) == (
            schedule,
            {"menu": EditionChoice.OFF},
            {BriefingBag.EDITION_FAMILY: bag},
        )
        assert stored.wind_down == BriefingWindDown(idle_days=1, date="2026-11-18")
        assert stored.day_zero_hello is not None
        assert (await repo.state_for(OTHER)).schedule == make_schedule(hour=9)

    async def test_a_second_row_for_a_user_is_refused(self, repo: BriefingStateRepository) -> None:
        await repo.upsert(USER, BriefingStateUpdate(schedule=make_schedule()))

        with pytest.raises(AlreadyExistsError):
            await repo.create(BriefingStateDocument(user_id=USER))

    async def test_deleting_the_row_takes_its_bags(
        self, repo: BriefingStateRepository, pg_engine: AsyncEngine
    ) -> None:
        await repo.set_bag(USER, BriefingBag.ARTWORK, ShuffleBag(order=["a"], index=0))

        assert await repo.delete(USER) is True

        assert await repo.state_for(USER) == BriefingStateDocument(user_id=USER)
        assert await _rows(pg_engine, BriefingShuffleBagRow) == 0


class TestSettings:
    async def test_edition_choices_replace_the_stored_ones_whole(
        self, repo: BriefingStateRepository
    ) -> None:
        await repo.upsert(USER, BriefingStateUpdate(editions={"menu": EditionChoice.OFF}))
        await repo.upsert(USER, BriefingStateUpdate(editions={"swiss": EditionChoice.FAVOURITE}))

        assert (await repo.state_for(USER)).editions == {"swiss": EditionChoice.FAVOURITE}

    async def test_a_new_schedule_leaves_the_editions_alone(
        self, repo: BriefingStateRepository
    ) -> None:
        await repo.upsert(USER, BriefingStateUpdate(editions={"menu": EditionChoice.OFF}))

        await repo.upsert(USER, BriefingStateUpdate(schedule=NO_BRIEFS))

        stored = await repo.state_for(USER)
        assert stored.schedule == NO_BRIEFS
        assert stored.editions == {"menu": EditionChoice.OFF}


class TestShuffleBags:
    async def test_each_bag_is_stored_and_read_on_its_own(
        self, repo: BriefingStateRepository
    ) -> None:
        family = ShuffleBag(order=["gaia", "explorer"], index=1)
        city = ShuffleBag(order=["Lisbon"], index=0)

        await repo.set_bag(USER, BriefingBag.EDITION_FAMILY, family)
        assert (await repo.state_for(USER)).shuffle_bags == {BriefingBag.EDITION_FAMILY: family}
        await repo.set_bag(USER, BriefingBag.STAMP_CITY, city)

        assert (await repo.state_for(USER)).shuffle_bags == {
            BriefingBag.EDITION_FAMILY: family,
            BriefingBag.STAMP_CITY: city,
        }

    async def test_advancing_a_bag_replaces_its_state(self, repo: BriefingStateRepository) -> None:
        await repo.set_bag(USER, BriefingBag.STAMP_CITY, ShuffleBag(order=["Lisbon"], index=0))
        advanced = ShuffleBag(order=["Oslo", "Lima"], index=2)

        await repo.set_bag(USER, BriefingBag.STAMP_CITY, advanced)

        assert (await repo.state_for(USER)).shuffle_bags == {BriefingBag.STAMP_CITY: advanced}


class TestTheIdleLadder:
    async def test_it_counts_goes_dormant_in_utc_and_clears_keeping_the_goal_question(
        self, repo: BriefingStateRepository, local_time_offset_from_utc: None
    ) -> None:
        await repo.set_idle_day(USER, idle_days=3, date_str="2026-10-14")
        counted = (await repo.state_for(USER)).wind_down
        assert counted == BriefingWindDown(idle_days=3, date="2026-10-14")

        before = _just_before()
        await repo.record_goal_question(USER)
        asked = (await repo.state_for(USER)).wind_down
        assert asked is not None and (asked.idle_days, asked.date) == (3, "2026-10-14")
        assert _stamped_now(asked.goal_asked_at, before)

        await repo.enter_wind_down(USER)
        dormant = (await repo.state_for(USER)).wind_down
        assert dormant is not None and (dormant.idle_days, dormant.date) == (3, "2026-10-14")
        assert _stamped_now(dormant.wound_down_since, before)

        await repo.clear_wind_down(USER)
        assert (await repo.state_for(USER)).wind_down == BriefingWindDown(
            goal_asked_at=asked.goal_asked_at
        )

    async def test_a_ladder_with_only_a_wind_down_counts_no_idle_days(
        self, repo: BriefingStateRepository
    ) -> None:
        await repo.enter_wind_down(USER)

        wind_down = (await repo.state_for(USER)).wind_down
        assert wind_down is not None
        assert (wind_down.idle_days, wind_down.date) == (0, None)

    async def test_a_cleared_ladder_with_no_goal_question_reads_as_none(
        self, repo: BriefingStateRepository
    ) -> None:
        await repo.set_idle_day(USER, idle_days=2, date_str="2026-10-14")

        await repo.clear_wind_down(USER)

        assert (await repo.state_for(USER)).wind_down is None


class TestTheDayZeroHello:
    async def test_it_records_when_and_where_in_utc(
        self, repo: BriefingStateRepository, local_time_offset_from_utc: None
    ) -> None:
        before = _just_before()

        await repo.mark_day_zero_hello_sent(USER, "telegram")

        hello = (await repo.state_for(USER)).day_zero_hello
        assert hello is not None and hello.platform == "telegram"
        assert _stamped_now(hello.sent_at, before)
