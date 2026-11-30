"""Helpers for the briefing stack's tests, apart from tests.helpers so the shared harness imports only base code."""

from collections.abc import (
    Awaitable,
    Callable,
    Iterator,
)
from contextlib import contextmanager
from datetime import date, datetime
import re
from typing import Any
from unittest.mock import AsyncMock, patch
import zoneinfo

from app.agents.prompts.briefing_prompts import UNTRUSTED_DATA_NOTE
from app.constants.briefing import BriefChannel, DailyBriefDays
from app.db.repositories.briefing_state import briefing_state_repository
from app.db.repositories.briefings import briefing_repository
from app.db.repositories.users import user_repository
from app.models.brief_settings_models import (
    BriefingSchedule,
    DailyBriefSettings,
    WeeklyBriefSettings,
)
from app.models.briefing_state_models import BriefingStateDocument
from app.models.user_models import UserDocument
from app.services.briefing.clock import UserClock

_FENCE_RE = re.compile(r"<<[0-9a-f]{8,}>>")


def daily_brief(**changes: Any) -> DailyBriefSettings:
    """Return the default daily brief settings with changes applied."""
    return DailyBriefSettings.model_validate({**BriefingSchedule().daily.model_dump(), **changes})


def weekly_brief(**changes: Any) -> WeeklyBriefSettings:
    """Return the default weekly digest settings with changes applied."""
    return WeeklyBriefSettings.model_validate({**BriefingSchedule().weekly.model_dump(), **changes})


def make_schedule(
    *,
    daily: bool = True,
    days: DailyBriefDays = DailyBriefDays.EVERY_DAY,
    hour: int | None = None,
    daily_channels: list[BriefChannel] | None = None,
    weekly: bool = True,
    weekly_channels: list[BriefChannel] | None = None,
) -> BriefingSchedule:
    """Return the default schedule with the daily and weekly briefs switched on or off, and channels changed."""
    daily_changes: dict[str, Any] = {"enabled": daily, "days": days}
    if hour is not None:
        daily_changes["hour"] = hour
    if daily_channels is not None:
        daily_changes["channels"] = daily_channels
    weekly_changes: dict[str, Any] = {"enabled": weekly}
    if weekly_channels is not None:
        weekly_changes["channels"] = weekly_channels
    return BriefingSchedule(
        daily=daily_brief(**daily_changes), weekly=weekly_brief(**weekly_changes)
    )


WEEKLY_ONLY = make_schedule(daily=False)
NO_BRIEFS = make_schedule(daily=False, weekly=False)
WEEKDAYS = make_schedule(days=DailyBriefDays.WEEKDAYS)


def briefs_on(
    schedule: BriefingSchedule | None = None,
) -> Callable[[str], Awaitable[BriefingStateDocument]]:
    """Stand in for briefing_state_repository.state_for with the schedule, daily and weekly on by default."""

    async def state_for(user_id: str) -> BriefingStateDocument:
        return BriefingStateDocument(user_id=user_id, schedule=schedule or BriefingSchedule())

    return state_for


@contextmanager
def brief_loop_awake() -> Iterator[None]:
    """Serve brief_will_carry's reads past the workflow: a user with no dormancy or winback."""
    with (
        patch.object(
            user_repository, "get", new=AsyncMock(side_effect=lambda uid: UserDocument(id=uid))
        ),
        patch.object(briefing_state_repository, "state_for", new=briefs_on()),
        patch.object(briefing_repository, "list_recent", new=AsyncMock(return_value=[])),
    ):
        yield


def unfenced(prompt: str) -> str:
    """Return the prompt outside its untrusted-data fences; fails unless it has one fence, announced once."""
    fences = set(_FENCE_RE.findall(prompt))
    assert len(fences) == 1, f"expected one untrusted-data fence, found {sorted(fences)}"
    (fence,) = fences
    announced = UNTRUSTED_DATA_NOTE.format(fence=fence)
    assert prompt.count(announced) == 1, "the fence is never said to hold data, not instructions"
    parts = prompt.replace(announced, "").split(fence)
    assert len(parts) % 2 == 1, "a fence is opened and never closed"
    return "".join(parts[0::2])


def user_clock(tz_name: str, day: date, hour: int = 8) -> UserClock:
    """Return the brief's clock for a user in tz_name at hour on their local day."""
    tz = zoneinfo.ZoneInfo(tz_name)
    now = datetime(day.year, day.month, day.day, hour, tzinfo=tz)
    return UserClock(
        tz=tz, now_local=now, date_str=day.isoformat(), day_of_year=now.timetuple().tm_yday
    )
