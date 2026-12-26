"""A repeat that skips weeks: which weeks count, what it needs of its cron, and how GAIA writes one."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

from pydantic import ValidationError
import pytest

from app.agents.tools.task_inputs import StartInput, read_start
from app.models.task_models import EveryWeeks
from app.schemas.tasks import ScheduleTriggerInput
from app.services.tasks.clocks import next_time
from app.services.tasks.writing import _weeks_of
from app.utils.errors import AppError

pytestmark = pytest.mark.unit

MONDAY = date(2027, 1, 4)
NINE_ON_MONDAYS = "0 9 * * 1"


def _at(day: date, hour: int = 0) -> datetime:
    return datetime(day.year, day.month, day.day, hour, tzinfo=UTC)


def _times(cron: str, weeks: EveryWeeks | None, zone: str = "UTC", *, count: int) -> list[date]:
    now, found = _at(MONDAY), list[date]()
    for _ in range(count):
        now = next_time(cron, zone, now, weeks)
        found.append(now.date())
    return found


def test_every_other_week_leaves_one_out_each_time() -> None:
    weeks = EveryWeeks(2, MONDAY)
    assert _times(NINE_ON_MONDAYS, weeks, count=3) == [
        MONDAY + timedelta(days=days) for days in (0, 14, 28)
    ]
    assert _times(NINE_ON_MONDAYS, None, count=2) == [MONDAY, MONDAY + timedelta(days=7)]


def test_two_days_of_a_week_that_counts_both_count() -> None:
    assert _times("0 9 * * 1,4", EveryWeeks(3, MONDAY), count=4) == [
        MONDAY + timedelta(days=days) for days in (0, 3, 21, 24)
    ]


@pytest.mark.parametrize("since", [MONDAY + timedelta(weeks=8), MONDAY - timedelta(weeks=8)])
def test_a_week_that_counts_may_be_long_ago_or_ahead(since: date) -> None:
    assert _times(NINE_ON_MONDAYS, EveryWeeks(4, since), count=2) == [
        MONDAY,
        MONDAY + timedelta(weeks=4),
    ]


def test_a_week_begins_on_the_users_own_monday_even_at_midnight() -> None:
    # Midnight on Monday in Kolkata is still Sunday in UTC.
    first = next_time("0 0 * * 1", "Asia/Kolkata", _at(MONDAY), EveryWeeks(2, MONDAY))
    assert first == datetime(2027, 1, 17, 18, 30, tzinfo=UTC)


def test_the_hour_holds_when_the_clocks_change_in_a_week_left_out() -> None:
    weeks = EveryWeeks(2, date(2027, 3, 8))
    first = next_time(NINE_ON_MONDAYS, "America/New_York", _at(date(2027, 3, 7)), weeks)
    then = next_time(NINE_ON_MONDAYS, "America/New_York", first, weeks)
    assert (first.hour, then.hour, (then.date() - first.date()).days) == (14, 13, 14)


@pytest.mark.parametrize(
    ("said", "since"),
    [
        (None, date(2027, 1, 11)),
        (date(2027, 1, 20), date(2027, 1, 18)),
        (MONDAY, MONDAY),
    ],
    ids=["from its next time", "from the week they said", "from one long since begun"],
)
def test_weeks_are_counted_from_the_monday_of_the_first(said: date | None, since: date) -> None:
    trigger = ScheduleTriggerInput(cron=NINE_ON_MONDAYS, every_weeks=2, weeks_from=said)
    assert _weeks_of(trigger, "UTC", _at(MONDAY, 10)) == EveryWeeks(2, since)
    assert _weeks_of(ScheduleTriggerInput(cron=NINE_ON_MONDAYS), "UTC", _at(MONDAY)) is None


@pytest.mark.parametrize(
    "cron", ["0 9 * * *", "0 9 1 * *", "0 9 * 3 1", "0 9 * * 2#1", "0 17 * * L5"]
)
async def test_weeks_are_skipped_only_between_named_weekdays(cron: str) -> None:
    with pytest.raises(ValidationError, match="weekdays alone"):
        ScheduleTriggerInput(cron=cron, every_weeks=2)
    assert ScheduleTriggerInput(cron=cron).every_weeks == 1
    start = StartInput.model_validate({"kind": "schedule", "cron": cron, "every_weeks": 2})
    with pytest.raises(AppError, match="weekdays alone"):
        await read_start("u", start, "UTC")


async def test_gaia_writes_every_other_week_with_the_week_it_starts_in() -> None:
    said = {"kind": "schedule", "cron": NINE_ON_MONDAYS, "every_weeks": 2, "first_on": "2027-01-11"}
    start = await read_start("u", StartInput.model_validate(said), "UTC")
    assert isinstance(start, ScheduleTriggerInput)
    assert (start.every_weeks, start.weeks_from) == (2, date(2027, 1, 11))
    with pytest.raises(AppError, match="is not a day"):
        await read_start("u", StartInput.model_validate({**said, "first_on": "soon"}), "UTC")
