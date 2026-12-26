"""Which one thing a new chat opens on: the most pressing that is really known, or nothing."""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest
import time_machine

from app.constants.moment import CALENDAR_REACH, MOST_MAIL_COUNTED
from app.models.calendar_models import GoogleCalendarEventResource
from app.models.moment_models import (
    AllClearMoment,
    EventMoment,
    MailMoment,
    Moment,
    ReminderMoment,
)
from app.models.reminder_models import ReminderDocument, StaticReminderPayload
from app.models.todo_models import TodoDocument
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


def _reminder(title: str, *, due: int) -> ReminderDocument:
    return ReminderDocument(
        user_id=USER_ID,
        scheduled_at=NOW + timedelta(minutes=due),
        payload=StaticReminderPayload(title=title, body=title),
    )


def _todo(title: str, **fields: object) -> TodoDocument:
    return TodoDocument.model_validate({"user_id": USER_ID, "title": title, **fields})


@pytest.fixture
def day():
    """Start from an empty day with nothing done in it; tests put things in."""
    with (
        time_machine.travel(NOW, tick=False),
        patch(f"{MODULE}.fetch_calendar", new_callable=AsyncMock, return_value=[]) as calendar,
        patch(f"{MODULE}.reminder_repository") as reminders,
        patch(f"{MODULE}.todo_repository") as todos,
        patch(f"{CACHE}.get_cache", new_callable=AsyncMock, return_value=None) as cached,
        patch(f"{CACHE}.set_cache", new_callable=AsyncMock) as cache,
    ):
        reminders.find_scheduled_between = AsyncMock(return_value=[])
        todos.list_active_tracked = AsyncMock(return_value=[])
        todos.list_completed_since = AsyncMock(return_value=[])
        todos.next_due = AsyncMock(return_value=None)
        yield {
            "calendar": calendar,
            "reminders": reminders,
            "todos": todos,
            "cached": cached,
            "cache": cache,
        }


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
        day["reminders"].find_scheduled_between.return_value = [_reminder("Rent", due=20)]
        day["todos"].list_active_tracked.return_value = [_todo("Sam · contract")]

        assert await _meeting_title() == "Design review"
        day["calendar"].return_value = []
        assert await _moment() == ReminderMoment(title="Rent", due_at=NOW + timedelta(minutes=20))
        day["reminders"].find_scheduled_between.return_value = []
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
        day["reminders"].find_scheduled_between.return_value = [_reminder("Rent", due=60)]

        assert await _moment() == ReminderMoment(title="Rent", due_at=NOW + timedelta(hours=1))

    async def test_only_one_due_within_the_hour(self, day) -> None:
        day["reminders"].find_scheduled_between.return_value = [_reminder("Rent", due=61)]

        assert await _moment() is None
        day["reminders"].find_scheduled_between.assert_awaited_once_with(USER_ID, NOW, MIDNIGHT)


@pytest.mark.unit
class TestMail:
    async def test_names_nobody_when_the_todo_does_not(self, day) -> None:
        day["todos"].list_active_tracked.return_value = [
            _todo("Answer the landlord"),
            _todo("Sam · contract"),
        ]

        assert await _moment() == MailMoment(count=2, sender=None)
        day["todos"].list_active_tracked.assert_awaited_once_with(
            USER_ID, limit=MOST_MAIL_COUNTED, labels=["needs-reply"]
        )

    async def test_the_sender_ends_at_the_first_separator(self, day) -> None:
        day["todos"].list_active_tracked.return_value = [_todo("Sam · contract · draft 2")]

        assert await _moment() == MailMoment(count=1, sender="Sam")


@pytest.mark.unit
class TestAllClear:
    async def test_when_something_was_finished_and_nothing_is_left_today(self, day) -> None:
        day["todos"].list_completed_since.return_value = [_todo("Pay rent")]
        day["todos"].next_due.return_value = _todo("Taxes", due_date=MIDNIGHT)

        assert await _moment() == AllClearMoment()
        day["todos"].list_completed_since.assert_awaited_once_with(
            USER_ID, since=MIDNIGHT - timedelta(days=1)
        )
        # From the beginning of time, so a todo that is late counts as left.
        day["todos"].next_due.assert_awaited_once_with(
            USER_ID, after=datetime.min.replace(tzinfo=UTC)
        )

    @pytest.mark.parametrize("due", [NOW - timedelta(days=2), NOW + timedelta(hours=1)])
    async def test_not_while_a_todo_is_due_today_or_late(self, day, due) -> None:
        day["todos"].list_completed_since.return_value = [_todo("Pay rent")]
        day["todos"].next_due.return_value = _todo("Taxes", due_date=due)

        assert await _moment() is None

    async def test_not_while_a_reminder_is_still_to_come_today(self, day) -> None:
        day["todos"].list_completed_since.return_value = [_todo("Pay rent")]
        day["reminders"].find_scheduled_between.return_value = [_reminder("Gym", due=180)]

        assert await _moment() is None
