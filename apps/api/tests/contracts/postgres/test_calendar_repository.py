"""CalendarRepository on real Postgres: one preferences row per user."""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser

from app.db.repositories.calendar import CalendarRepository

USER = "6812f0b3c9a14e2b7d5a9c01"
OTHER = "6812f0b3c9a14e2b7d5a9c02"

pytestmark = pytest.mark.usefixtures("pg_engine")


@pytest.fixture
async def repo(make_user: MakeUser) -> CalendarRepository:
    await make_user(USER)
    await make_user(OTHER)
    return CalendarRepository()


async def _rows(engine: AsyncEngine) -> list[tuple[object, ...]]:
    async with engine.begin() as connection:
        result = await connection.execute(
            text("SELECT user_id, selected_calendars FROM calendar ORDER BY user_id")
        )
        return [tuple(row) for row in result.fetchall()]


class TestCalendarRepository:
    async def test_get_for_user_miss_then_hit(self, repo):
        assert await repo.get_for_user(USER) is None

        changed = await repo.set_selected_calendars(USER, ["primary", "work@x.com"])
        assert changed is True

        doc = await repo.get_for_user(USER)
        assert doc is not None
        assert len(doc.id) == 24
        assert (doc.user_id, doc.selected_calendars) == (USER, ["primary", "work@x.com"])

    async def test_set_is_upsert_then_update_on_one_row(self, repo, pg_engine):
        await repo.set_selected_calendars(USER, ["a"])
        first = await repo.get_for_user(USER)

        changed = await repo.set_selected_calendars(USER, ["a", "b"])

        assert changed is True
        assert await _rows(pg_engine) == [(USER, ["a", "b"])]
        again = await repo.get_for_user(USER)
        assert again is not None and first is not None and again.id == first.id

    async def test_set_identical_reports_no_change(self, repo, pg_engine):
        await repo.set_selected_calendars(USER, ["primary"])

        assert await repo.set_selected_calendars(USER, ["primary"]) is False
        assert await _rows(pg_engine) == [(USER, ["primary"])]

    async def test_a_reordered_selection_is_a_change(self, repo):
        await repo.set_selected_calendars(USER, ["a", "b"])

        assert await repo.set_selected_calendars(USER, ["b", "a"]) is True

    async def test_preferences_are_user_scoped(self, repo, pg_engine):
        await repo.set_selected_calendars(USER, ["cal-a"])
        await repo.set_selected_calendars(OTHER, ["cal-b"])

        assert await _rows(pg_engine) == sorted([(USER, ["cal-a"]), (OTHER, ["cal-b"])])

    async def test_repair_rewrites_the_selection_the_read_loaded(self, repo, pg_engine):
        await repo.set_selected_calendars(USER, ["primary"])

        await repo.repair_selected_calendars(USER, ["primary"], ["me@x.com"])

        assert await _rows(pg_engine) == [(USER, ["me@x.com"])]

    async def test_repair_keeps_a_selection_saved_after_the_read_loaded(self, repo, pg_engine):
        await repo.set_selected_calendars(USER, ["primary"])
        await repo.set_selected_calendars(USER, ["team@x.com"])

        await repo.repair_selected_calendars(USER, ["primary"], ["me@x.com"])

        assert await _rows(pg_engine) == [(USER, ["team@x.com"])]

    async def test_repair_of_a_missing_selection_inserts_it(self, repo, pg_engine):
        await repo.repair_selected_calendars(USER, None, ["a", "b"])

        assert await _rows(pg_engine) == [(USER, ["a", "b"])]

    async def test_repair_of_a_missing_selection_keeps_one_saved_since(self, repo, pg_engine):
        await repo.set_selected_calendars(USER, ["team@x.com"])

        await repo.repair_selected_calendars(USER, None, ["a", "b"])

        assert await _rows(pg_engine) == [(USER, ["team@x.com"])]
