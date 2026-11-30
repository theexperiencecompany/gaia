"""Expand migration: give each stored briefing schedule its daily and weekly settings.

The one schedule.frequency becomes schedule.daily and schedule.weekly: daily -> every day,
weekdays -> weekdays, weekly_only -> daily off and weekly on, off -> both off. The daily hour
moves into daily; every existing weekly digest goes by email only. contract() migrates what is
left, then drops frequency and the top-level hour. A schedule already carrying daily is left
alone, so re-running is safe.

    cd apps/api && uv run python -m scripts.migrate_brief_schedule_kinds [--apply]
"""

import asyncio
from collections import Counter
from typing import Literal

from pydantic import BaseModel

from app.constants.briefing import DAILY_BRIEFING_HOUR, BriefChannel, DailyBriefDays
from app.db.mongodb.collections import get_async_collection
from app.models.brief_settings_models import (
    BriefingSchedule,
    DailyBriefSettings,
    WeeklyBriefSettings,
)
from scripts._cli import apply_requested

StoredFrequency = Literal["daily", "weekdays", "weekly_only", "off"]


class LegacySchedule(BaseModel):
    """A schedule as the release before per-kind settings stored it: one frequency and the daily hour."""

    frequency: StoredFrequency
    hour: int | None = None


#: The one frequency the previous release stored, as the daily and weekly choice it meant.
_FREQUENCY_KINDS: dict[StoredFrequency, tuple[bool, DailyBriefDays, bool]] = {
    "daily": (True, DailyBriefDays.EVERY_DAY, True),
    "weekdays": (True, DailyBriefDays.WEEKDAYS, True),
    "weekly_only": (False, DailyBriefDays.EVERY_DAY, True),
    "off": (False, DailyBriefDays.EVERY_DAY, False),
}


def schedule_from_frequency(legacy: LegacySchedule) -> BriefingSchedule:
    """Read a schedule stored as one frequency; an existing weekly digest goes by email only."""
    daily_on, days, weekly_on = _FREQUENCY_KINDS[legacy.frequency]
    return BriefingSchedule(
        daily=DailyBriefSettings(
            enabled=daily_on,
            days=days,
            hour=DAILY_BRIEFING_HOUR if legacy.hour is None else legacy.hour,
            channels=[BriefChannel.EMAIL, BriefChannel.CHAT],
        ),
        weekly=WeeklyBriefSettings(enabled=weekly_on, channels=[BriefChannel.EMAIL]),
    )


_LEGACY = ("schedule.frequency", "schedule.hour")
_UNMIGRATED = {"schedule.frequency": {"$exists": True}, "schedule.daily": {"$exists": False}}

briefing_state_collection = get_async_collection("briefing_state")


async def migrate(apply: bool) -> int:
    """Store daily and weekly on every schedule still carrying only frequency; return how many."""
    mode = "APPLY" if apply else "DRY RUN"
    counts: Counter[str] = Counter()
    async for row in briefing_state_collection.find(_UNMIGRATED, {"schedule": 1}):
        legacy = LegacySchedule.model_validate(row["schedule"])
        counts[legacy.frequency] += 1
        if apply:
            schedule = schedule_from_frequency(legacy)
            await briefing_state_collection.update_one(
                {"_id": row["_id"], **_UNMIGRATED},
                {"$set": {f"schedule.{k}": v for k, v in schedule.model_dump(mode="json").items()}},
            )
    print(f"[{mode}] schedules " + " ".join(f"{name}={n}" for name, n in sorted(counts.items())))
    return sum(counts.values())


async def contract(apply: bool) -> int:
    """Migrate what the previous release wrote since, then drop frequency and the top-level hour."""
    await migrate(apply)
    legacy = {"$or": [{field: {"$exists": True}} for field in _LEGACY]}
    dropped = await briefing_state_collection.count_documents(legacy)
    if apply:
        await briefing_state_collection.update_many(legacy, {"$unset": dict.fromkeys(_LEGACY, "")})
    print(f"[{'APPLY' if apply else 'DRY RUN'}] dropped the legacy schedule from {dropped}")
    return dropped


if __name__ == "__main__":
    asyncio.run(migrate(apply=apply_requested(__doc__)))
