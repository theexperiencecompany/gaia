"""Expand migration: give each stored briefing schedule its daily and weekly settings.

The one schedule.frequency becomes schedule.daily and schedule.weekly: daily -> every day,
weekdays -> weekdays, weekly_only -> daily off and weekly on, off -> both off. The daily hour
moves into daily; every existing weekly digest goes by email only. frequency and the top-level
hour stay: the previous release serves while the release step runs and still reads them;
contract() drops them a release later. A schedule already carrying daily is left alone, so
re-running is safe.

    cd apps/api && uv run python -m scripts.migrate_brief_schedule_kinds [--apply]
"""

import asyncio
from collections import Counter

from app.db.mongodb.collections import get_async_collection
from app.models.briefing_state_models import LegacySchedule, schedule_from_frequency
from scripts._cli import apply_requested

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
