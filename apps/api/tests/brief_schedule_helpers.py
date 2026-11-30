"""Daily and weekly brief schedules for tests, apart from tests.briefing_helpers so that one imports only base code."""

from typing import Any

from app.constants.briefing import BriefChannel, DailyBriefDays
from app.models.brief_settings_models import (
    BriefingSchedule,
    DailyBriefSettings,
    WeeklyBriefSettings,
)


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
