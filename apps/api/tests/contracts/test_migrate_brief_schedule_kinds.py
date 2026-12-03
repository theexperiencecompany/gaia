"""The briefing schedule migration against real Mongo: each frequency to its daily and weekly settings."""

from __future__ import annotations

from typing import Any

from motor.motor_asyncio import AsyncIOMotorCollection
import pytest

from app.models.brief_settings_models import BriefingSchedule
from app.models.briefing_state_models import BriefingStateDocument
from scripts import migrate_brief_schedule_kinds as script

EMAIL_AND_CHAT = ["email", "chat"]


@pytest.fixture(autouse=True)
def _script_collection(
    raw_collection: AsyncIOMotorCollection, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(script, "briefing_state_collection", raw_collection)


async def _seed(raw_collection: AsyncIOMotorCollection, user: str, **schedule: Any) -> None:
    await raw_collection.insert_one({"user_id": user, "schedule": schedule})


async def _schedule(raw_collection: AsyncIOMotorCollection, user: str) -> dict[str, Any]:
    row = await raw_collection.find_one({"user_id": user})
    assert row is not None
    return row["schedule"]


def _daily(enabled: bool, days: str, hour: int) -> dict[str, Any]:
    return {"enabled": enabled, "days": days, "hour": hour, "channels": EMAIL_AND_CHAT}


class TestMigrate:
    @pytest.mark.parametrize(
        ("frequency", "daily_enabled", "days", "weekly_enabled"),
        [
            ("daily", True, "every_day", True),
            ("weekdays", True, "weekdays", True),
            ("weekly_only", False, "every_day", True),
            ("off", False, "every_day", False),
        ],
    )
    async def test_each_frequency_becomes_its_daily_and_weekly_settings(
        self,
        raw_collection: AsyncIOMotorCollection,
        frequency: str,
        daily_enabled: bool,
        days: str,
        weekly_enabled: bool,
    ) -> None:
        await _seed(raw_collection, "u1", frequency=frequency, hour=10)

        assert await script.migrate(apply=True) == 1

        stored = await _schedule(raw_collection, "u1")
        assert stored["daily"] == _daily(daily_enabled, days, 10)
        assert stored["weekly"] == {"enabled": weekly_enabled, "channels": ["email"]}
        assert (stored["frequency"], stored["hour"]) == (frequency, 10)

    async def test_a_migrated_schedule_reads_back_through_the_model(
        self, raw_collection: AsyncIOMotorCollection
    ) -> None:
        await _seed(raw_collection, "u1", frequency="weekdays", hour=7)

        await script.migrate(apply=True)

        row = await raw_collection.find_one({"user_id": "u1"})
        schedule = BriefingStateDocument.model_validate(row).schedule
        assert (schedule.daily.days.value, schedule.daily.hour) == ("weekdays", 7)
        assert schedule.weekly.channels[0].value == "email"

    async def test_a_dry_run_counts_and_changes_nothing(
        self, raw_collection: AsyncIOMotorCollection
    ) -> None:
        await _seed(raw_collection, "u1", frequency="off", hour=9)

        assert await script.migrate(apply=False) == 1

        assert "daily" not in await _schedule(raw_collection, "u1")

    async def test_a_schedule_already_carrying_daily_is_left_alone(
        self, raw_collection: AsyncIOMotorCollection
    ) -> None:
        current = BriefingSchedule().model_dump(mode="json")
        await _seed(raw_collection, "u1", frequency="off", hour=9, **current)

        assert await script.migrate(apply=True) == 0

        assert (await _schedule(raw_collection, "u1"))["daily"] == current["daily"]


class TestContract:
    async def test_it_migrates_stragglers_then_drops_frequency_and_the_top_level_hour(
        self, raw_collection: AsyncIOMotorCollection
    ) -> None:
        await _seed(raw_collection, "u1", frequency="weekdays", hour=7)

        assert await script.contract(apply=True) == 1

        stored = await _schedule(raw_collection, "u1")
        assert "frequency" not in stored and "hour" not in stored
        assert stored["daily"] == _daily(True, "weekdays", 7)
