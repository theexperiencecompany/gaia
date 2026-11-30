"""A schedule the previous release saved as one frequency reads as the user's daily and weekly choice."""

import pytest

from app.constants.briefing import BriefChannel, DailyBriefDays
from app.models.briefing_state_models import BriefingStateDocument


def _read(schedule: dict[str, object]) -> BriefingStateDocument:
    return BriefingStateDocument.model_validate({"user_id": "u1", "schedule": schedule})


@pytest.mark.unit
@pytest.mark.parametrize(
    ("frequency", "daily_on", "days", "weekly_on"),
    [
        ("daily", True, DailyBriefDays.EVERY_DAY, True),
        ("weekdays", True, DailyBriefDays.WEEKDAYS, True),
        ("weekly_only", False, DailyBriefDays.EVERY_DAY, True),
        ("off", False, DailyBriefDays.EVERY_DAY, False),
    ],
)
def test_frequency_saved_by_the_previous_release_keeps_the_users_choice(
    frequency: str, daily_on: bool, days: DailyBriefDays, weekly_on: bool
) -> None:
    schedule = _read({"frequency": frequency, "hour": 9}).schedule

    assert schedule.daily.enabled is daily_on
    assert schedule.daily.days is days
    assert schedule.daily.hour == 9
    assert schedule.daily.channels == [BriefChannel.EMAIL, BriefChannel.CHAT]
    assert schedule.weekly.enabled is weekly_on
    assert schedule.weekly.channels == [BriefChannel.EMAIL]


@pytest.mark.unit
def test_a_schedule_already_set_per_kind_ignores_a_stale_frequency() -> None:
    schedule = _read(
        {
            "frequency": "off",
            "hour": 9,
            "daily": {"enabled": True, "days": "weekdays", "hour": 6, "channels": ["chat"]},
            "weekly": {"enabled": True, "channels": ["chat"]},
        }
    ).schedule

    assert schedule.daily.enabled is True
    assert schedule.daily.hour == 6
    assert schedule.weekly.channels == [BriefChannel.CHAT]
