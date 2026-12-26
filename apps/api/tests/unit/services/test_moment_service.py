"""Which one thing a new chat opens on: the most pressing that is really known, or nothing."""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest
import time_machine

from app.constants.moment import CALENDAR_REACH
from app.constants.tasks import TaskAssignee, TaskFlag
from app.models.calendar_models import GoogleCalendarEventResource
from app.models.moment_models import (
    AllClearMoment,
    EventMoment,
    MailMoment,
    Moment,
    ReminderMoment,
)
from app.models.task_models import TaskDocument
from app.services.briefing.calendar_read import CalendarGap
from app.services.moment_service import current_moment

MODULE = "app.services.moment_service"
CACHE = "app.decorators.caching"
USER_ID = "507f1f77bcf86cd799439011"
#: Half past two in the afternoon in Kolkata.
NOW = datetime(2026, 12, 24, 9, 0, tzinfo=UTC)
MIDNIGHT = datetime(2026, 12, 24, 18, 30, tzinfo=UTC)


def _event(title: str, *, starts: int, minutes: int = 30) -> GoogleCalendarEventResource:
    start = NOW + timedelta(minutes=starts)
    return GoogleCalendarEventResource.model_validate(
        {
            "summary": title,
            "start": {"dateTime": start.isoformat()},
            "end": {"dateTime": (start + timedelta(minutes=minutes)).isoformat()},
        }
    )


def _task(title: str, *, due: datetime | None = None, **fields: object) -> TaskDocument:
    return TaskDocument.model_validate(
        {
            "id": "a" * 24,
            "user_id": USER_ID,
            "title": title,
            "assignee": TaskAssignee.USER,
            "due_at": due,
            **(
                {"due_on": due.date(), "due_time": due.time(), "due_timezone": "UTC"}
                if due is not None
                else {}
            ),
            **fields,
        }
    )


def _reminder(title: str, *, due: int) -> TaskDocument:
    return _task(title, due=NOW + timedelta(minutes=due), is_reminder=True)


def _mail(title: str) -> TaskDocument:
    return _task(title, flags=[TaskFlag.NEEDS_REPLY])


@pytest.fixture
def day():
    """Start from an empty day with nothing done in it; tests put things in."""
    with (
        time_machine.travel(NOW, tick=False),
        patch(f"{MODULE}.fetch_calendar", new_callable=AsyncMock, return_value=[]) as calendar,
        patch(f"{MODULE}.task_repository") as tasks,
        patch(f"{CACHE}.get_cache", new_callable=AsyncMock, return_value=None) as cached,
        patch(f"{CACHE}.set_cache", new_callable=AsyncMock) as cache,
    ):
        tasks.list_open = AsyncMock(return_value=[])
        tasks.list_done = AsyncMock(return_value=[])
        yield {"calendar": calendar, "tasks": tasks, "cached": cached, "cache": cache}


async def _moment() -> Moment | None:
    return await current_moment(USER_ID, "Asia/Kolkata")


async def _meeting_title() -> str | None:
    moment = await _moment()
    return moment.title if isinstance(moment, EventMoment) else None


@pytest.mark.unit
class TestCurrentMoment:
    async def test_nothing_known_is_no_moment(self, day) -> None:
        assert await _moment() is None

    async def test_a_meeting_wins_then_a_reminder_then_mail(self, day) -> None:
        day["calendar"].return_value = [_event("Design review", starts=10)]
        day["tasks"].list_open.return_value = [_mail("Sam · contract"), _reminder("Rent", due=20)]

        assert await _meeting_title() == "Design review"
        day["calendar"].return_value = []
        assert await _moment() == ReminderMoment(title="Rent", due_at=NOW + timedelta(minutes=20))
        day["tasks"].list_open.return_value = [_mail("Sam · contract")]
        assert await _moment() == MailMoment(count=1, sender="Sam")


@pytest.mark.unit
class TestMeetings:
    @pytest.mark.parametrize(
        ("starts", "is_near"), [(31, False), (30, True), (0, True), (-29, True), (-30, False)]
    )
    async def test_near_from_half_an_hour_before_until_it_ends(self, day, starts, is_near) -> None:
        day["calendar"].return_value = [_event("Standup", starts=starts)]

        assert await _meeting_title() == ("Standup" if is_near else None)

    async def test_the_one_about_to_start_comes_before_the_one_that_is_on(self, day) -> None:
        day["calendar"].return_value = [
            _event("Standup", starts=-10),
            _event("Design review", starts=15),
        ]

        assert await _meeting_title() == "Design review"

    async def test_the_calendar_is_read_as_far_ahead_as_its_answer_is_kept(self, day) -> None:
        await _moment()

        day["calendar"].assert_awaited_once_with(USER_ID, NOW, NOW + CALENDAR_REACH)
        assert day["cache"].await_args.kwargs["key"] == f"moment:calendar:{USER_ID}"

    async def test_four_hours_is_still_a_meeting(self, day) -> None:
        day["calendar"].return_value = [_event("Workshop", starts=-60, minutes=240)]

        assert await _meeting_title() == "Workshop"

    async def test_an_event_without_a_title_or_an_end_is_no_meeting(self, day) -> None:
        start = {"dateTime": NOW.isoformat()}
        end = {"dateTime": (NOW + timedelta(minutes=30)).isoformat()}
        day["calendar"].return_value = [
            GoogleCalendarEventResource.model_validate(event)
            for event in (
                {"start": start, "end": end},
                {"summary": " ", "start": start, "end": end},
                {"summary": "Standup", "start": start},
                {"summary": "Standup", "end": end},
            )
        ]

        assert await _moment() is None

    async def test_a_day_long_block_or_an_untimed_event_is_no_meeting(self, day) -> None:
        day["calendar"].return_value = [
            _event("Working from Lisbon", starts=-60, minutes=241),
            GoogleCalendarEventResource.model_validate(
                {"summary": "Holiday", "start": {"date": "2026-12-24"}}
            ),
        ]

        assert await _moment() is None

    async def test_an_unreadable_calendar_is_asked_again_next_time(self, day) -> None:
        day["calendar"].return_value = CalendarGap.UNAVAILABLE

        assert await _moment() is None
        day["cache"].assert_not_awaited()

    async def test_a_calendar_read_a_moment_ago_is_not_asked_again(self, day) -> None:
        day["calendar"].return_value = [_event("Standup", starts=0)]
        await _moment()
        day["cached"].return_value = day["cache"].await_args.kwargs["value"]
        day["calendar"].reset_mock()

        assert await _meeting_title() == "Standup"
        day["calendar"].assert_not_awaited()


@pytest.mark.unit
class TestReminders:
    async def test_one_due_in_exactly_an_hour_counts(self, day) -> None:
        day["tasks"].list_open.return_value = [_reminder("Rent", due=60)]

        assert await _moment() == ReminderMoment(title="Rent", due_at=NOW + timedelta(hours=1))

    async def test_only_one_due_within_the_hour(self, day) -> None:
        day["tasks"].list_open.return_value = [_reminder("Rent", due=61)]

        assert await _moment() is None


@pytest.mark.unit
class TestMail:
    async def test_names_nobody_when_the_task_does_not(self, day) -> None:
        day["tasks"].list_open.return_value = [
            _mail("Answer the landlord"),
            _task("Buy milk"),
            _mail("Sam · contract"),
        ]

        assert await _moment() == MailMoment(count=2, sender=None)

    async def test_the_sender_ends_at_the_first_separator(self, day) -> None:
        day["tasks"].list_open.return_value = [_mail("Sam · contract · draft 2")]

        assert await _moment() == MailMoment(count=1, sender="Sam")


@pytest.mark.unit
class TestAllClear:
    async def test_when_something_was_finished_and_nothing_is_left_today(self, day) -> None:
        day["tasks"].list_done.return_value = [_task("Pay rent")]
        day["tasks"].list_open.return_value = [_task("Taxes", due=MIDNIGHT), _task("Some day")]

        assert await _moment() == AllClearMoment()
        day["tasks"].list_done.assert_awaited_once_with(
            USER_ID, limit=1, since=MIDNIGHT - timedelta(days=1)
        )

    async def test_not_on_a_day_nothing_was_finished_in(self, day) -> None:
        assert await _moment() is None

    @pytest.mark.parametrize("due", [NOW - timedelta(days=2), NOW + timedelta(hours=1)])
    async def test_not_while_a_task_is_due_today_or_late(self, day, due) -> None:
        day["tasks"].list_done.return_value = [_task("Pay rent")]
        day["tasks"].list_open.return_value = [_task("Taxes", due=due)]

        assert await _moment() is None

    async def test_not_while_a_reminder_is_still_to_come_today(self, day) -> None:
        day["tasks"].list_done.return_value = [_task("Pay rent")]
        day["tasks"].list_open.return_value = [_reminder("Gym", due=180)]

        assert await _moment() is None
