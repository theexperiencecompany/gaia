"""Filing what the agent read out of mail: auto-add, propose, change, cancel, confirm, ics."""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.constants.calendar import BookingIntent, BookingKind
from app.constants.todos import WAITING_FOR_APPROVAL_LABEL
from app.models.calendar_models import (
    CalendarBookingInput,
    CalendarPreferencesDocument,
    GoogleCalendarEventResource,
)
from app.models.todo_models import (
    ExternalRefSource,
    TodoDocument,
    TodoUpdate,
    TrackedTodoCreation,
)
from app.services.calendar.mail_ingest import (
    MailIngestOutcome,
    _resolve_times,
    confirm_proposal,
    file_calendar_booking,
    import_ics_from_mail,
)
from app.services.calendar.spawn import SpawnOutcome, SpawnReason
from app.services.todos.errors import ExternalRefTakenError

pytestmark = pytest.mark.unit

USER_ID = "507f1f77bcf86cd799439011"
NOW = datetime(2026, 1, 15, 9, 0, tzinfo=UTC)
TODO_ID = "507f1f77bcf86cd7994390bb"

ICS_TIMED = (
    "BEGIN:VCALENDAR\n"
    "BEGIN:VEVENT\n"
    "UID:invite-42@example.com\n"
    "SUMMARY:Kickoff with Dana\n"
    "DTSTART:20260320T150000Z\n"
    "DTEND:20260320T160000Z\n"
    "LOCATION:Office 4\n"
    "ORGANIZER:mailto:dana@bigcorp.com\n"
    "END:VEVENT\n"
    "END:VCALENDAR\n"
)


def _prefs(auto_add: bool = True) -> CalendarPreferencesDocument:
    return CalendarPreferencesDocument(
        user_id=USER_ID, selected_calendars=["primary"], auto_add_provider_bookings=auto_add
    )


def _created_event(event_id: str = "evt-mail-1") -> GoogleCalendarEventResource:
    return GoogleCalendarEventResource.model_validate(
        {
            "id": event_id,
            "summary": "Flight AA100",
            "calendarId": "primary",
            "start": {"dateTime": "2026-03-02T09:30:00+00:00"},
            "end": {"dateTime": "2026-03-02T12:45:00+00:00"},
            "description": "Added from mail (gmail) · confirmation ZKX4PD",
        }
    )


def _booking(**overrides: object) -> CalendarBookingInput:
    fields: dict[str, object] = {
        "intent": BookingIntent.CREATE,
        "kind": BookingKind.FLIGHT,
        "summary": "Flight AA100",
        "start": "2026-03-02T09:30:00+00:00",
        "end": "2026-03-02T12:45:00+00:00",
        "location": "SFO",
        "organizer_email": "noreply@airline.example",
        "confirmation_ref": "ZKX4PD",
        "provider_confirmed": True,
        "thread_id": "thr-1",
        "message_id": "msg-1",
    }
    fields.update(overrides)
    return CalendarBookingInput.model_validate(fields)


def _todo_doc() -> TodoDocument:
    return TodoDocument.model_validate(
        {
            "id": TODO_ID,
            "user_id": USER_ID,
            "title": "Flight AA100",
            "created_at": NOW,
            "updated_at": NOW,
        }
    )


@pytest.fixture
def seams():
    with (
        patch("app.services.calendar.mail_ingest.calendar_repository") as prefs_repo,
        patch(
            "app.services.calendar.mail_ingest.create_calendar_event",
            new=AsyncMock(return_value=_created_event()),
        ) as create_event,
        patch(
            "app.services.calendar.mail_ingest.get_calendar_event",
            new=AsyncMock(return_value=_created_event()),
        ),
        patch(
            "app.services.calendar.mail_ingest.spawn_event_todo",
            new=AsyncMock(return_value=SpawnOutcome("todo-1", SpawnReason.SPAWNED)),
        ) as spawn,
        patch("app.services.calendar.mail_ingest.is_paid", new=AsyncMock(return_value=True)),
        patch("app.services.calendar.mail_ingest.capture") as capture,
        patch(
            "app.services.calendar.mail_ingest.fetch_all_calendar_events",
            new=AsyncMock(return_value=MagicMock(items=[], truncated=False)),
        ),
        patch("app.services.calendar.mail_ingest.tracked_todo_service") as todos,
        patch("app.services.calendar.mail_ingest.todo_repository") as todo_repo,
        patch(
            "app.services.calendar.mail_ingest.search_calendar_events_native",
            new=AsyncMock(return_value=MagicMock(matching_events=[])),
        ) as search,
        patch(
            "app.services.calendar.mail_ingest.delete_calendar_event",
            new=AsyncMock(return_value=None),
        ) as delete_event,
        patch(
            "app.services.calendar.mail_ingest.update_calendar_event",
            new=AsyncMock(return_value=_created_event()),
        ) as update_event,
    ):
        prefs_repo.get_for_user = AsyncMock(return_value=_prefs())
        todos.create_tracked_todo = AsyncMock(
            return_value=TrackedTodoCreation(todo=_todo_doc(), reopened=False)
        )
        yield {
            "prefs_repo": prefs_repo,
            "create_event": create_event,
            "spawn": spawn,
            "capture": capture,
            "search": search,
            "delete_event": delete_event,
            "update_event": update_event,
            "todos": todos,
            "todo_repo": todo_repo,
        }


async def test_a_provider_confirmed_booking_auto_adds_and_spawns_its_todo(seams):
    outcome = await file_calendar_booking(USER_ID, _booking(), now=NOW)

    assert outcome.outcome is MailIngestOutcome.AUTO_ADDED
    assert outcome.todo_id == "todo-1"
    seams["create_event"].assert_awaited_once()
    request = seams["create_event"].call_args.args[0]
    assert request.summary == "Flight AA100"
    assert request.location == "SFO"
    assert request.attendees is None
    assert "ZKX4PD" in request.description
    seams["spawn"].assert_awaited_once()


async def test_the_auto_add_policy_off_proposes_instead(seams):
    seams["prefs_repo"].get_for_user = AsyncMock(return_value=_prefs(auto_add=False))

    outcome = await file_calendar_booking(USER_ID, _booking(), now=NOW)

    assert outcome.outcome is MailIngestOutcome.PROPOSED
    seams["create_event"].assert_not_awaited()
    kwargs = seams["todos"].create_tracked_todo.await_args.kwargs
    ref = kwargs["external_ref"]
    assert ref.source is ExternalRefSource.CALENDAR_PROPOSAL
    assert ref.id == "thr-1:2026-03-02T09:30:00+00:00"
    assert WAITING_FOR_APPROVAL_LABEL in kwargs["labels"]
    assert kwargs["schedule"] == TodoUpdate(due_date=datetime(2026, 3, 2, 9, 30, tzinfo=UTC))
    assert "## Proposed event" in kwargs["initial_canvas"]
    assert "- Kind: flight" in kwargs["initial_canvas"]
    assert any(
        type(call.args[1]).__name__ == "CalendarEventProposed"
        for call in seams["capture"].call_args_list
        if len(call.args) > 1
    )


async def test_a_meeting_a_person_asks_for_is_never_auto_added(seams):
    booking = _booking(
        kind=BookingKind.MEETING,
        summary="Call with Arjun",
        provider_confirmed=True,  # a person's mail never earns auto-add, whatever the flag says
        organizer_email="arjun@bigcorp.com",
    )

    outcome = await file_calendar_booking(USER_ID, booking, now=NOW)

    assert outcome.outcome is MailIngestOutcome.PROPOSED
    seams["create_event"].assert_not_awaited()


async def test_a_past_event_is_skipped_before_any_write(seams):
    booking = _booking(start="2025-12-01T09:00:00+00:00", end="2025-12-01T10:00:00+00:00")

    outcome = await file_calendar_booking(USER_ID, booking, now=NOW)

    assert (outcome.outcome, outcome.reason) == (MailIngestOutcome.SKIPPED, "past")
    seams["create_event"].assert_not_awaited()
    seams["todos"].create_tracked_todo.assert_not_awaited()


def test_a_naive_time_without_a_timezone_is_refused():
    with pytest.raises(ValueError, match="no offset"):
        _resolve_times(_booking(start="2026-03-02T09:30:00", timezone=None), require_start=True)


def test_a_naive_time_takes_the_given_timezone():
    booking = _booking(start="2026-03-02T09:30:00", end=None, timezone="Asia/Kolkata")

    times = _resolve_times(booking, require_start=True)

    assert times is not None
    assert times.start.utcoffset() == timedelta(hours=5, minutes=30)
    assert times.end - times.start == timedelta(hours=1)


def test_an_all_day_date_becomes_utc_midnight_with_a_one_day_end():
    times = _resolve_times(_booking(start="2026-04-10", end=None, all_day=True), require_start=True)

    assert times is not None
    assert times.all_day is True
    assert times.start == datetime(2026, 4, 10, tzinfo=UTC)
    assert times.end == datetime(2026, 4, 11, tzinfo=UTC)


async def test_a_repeat_read_of_the_same_mail_reports_exists(seams):
    seams["todos"].create_tracked_todo = AsyncMock(side_effect=ExternalRefTakenError(_todo_doc()))

    outcome = await file_calendar_booking(
        USER_ID, _booking(kind=BookingKind.MEETING, provider_confirmed=False), now=NOW
    )

    assert outcome.outcome is MailIngestOutcome.EXISTS


async def test_cancel_mail_deletes_the_event_its_confirmation_ref_names(seams):
    seams["search"].return_value = MagicMock(matching_events=[_created_event()])

    outcome = await file_calendar_booking(
        USER_ID, _booking(intent=BookingIntent.CANCEL, start=None, end=None), now=NOW
    )

    assert outcome.outcome is MailIngestOutcome.DELETED
    seams["delete_event"].assert_awaited_once()
    request = seams["delete_event"].call_args.args[0]
    assert request.event_id == "evt-mail-1"


async def test_change_mail_updates_the_event_its_confirmation_ref_names(seams):
    seams["search"].return_value = MagicMock(matching_events=[_created_event()])

    outcome = await file_calendar_booking(
        USER_ID,
        _booking(
            intent=BookingIntent.CHANGE,
            start="2026-03-03T10:00:00+00:00",
            end="2026-03-03T12:00:00+00:00",
            location="SFO Terminal 2",
        ),
        now=NOW,
    )

    assert outcome.outcome is MailIngestOutcome.UPDATED
    seams["update_event"].assert_awaited_once()
    request = seams["update_event"].call_args.args[0]
    assert request.event_id == "evt-mail-1"
    assert request.start == "2026-03-03T10:00:00+00:00"
    assert request.location == "SFO Terminal 2"


async def test_a_cancel_mail_naming_no_ref_is_skipped(seams):
    outcome = await file_calendar_booking(
        USER_ID,
        _booking(intent=BookingIntent.CANCEL, start=None, end=None, confirmation_ref=None),
        now=NOW,
    )

    assert (outcome.outcome, outcome.reason) == (
        MailIngestOutcome.SKIPPED,
        "missing_confirmation_ref",
    )


CANVAS = (
    "# Call with Arjun\n\n## Proposed event\n"
    "- Kind: meeting\n"
    "- Summary: Call with Arjun\n"
    "- Start: 2026-01-20T15:00:00+00:00\n"
    "- End: 2026-01-20T16:00:00+00:00\n"
    "- All day: no\n"
    "- Location:\n"
    "- Organizer: arjun@bigcorp.com\n"
    "- Confirmation ref:\n"
    "- Source: gmail\n"
    "- Slot: free\n"
    "- To add this event, confirm this proposal.\n"
)


async def test_confirming_a_proposal_creates_the_event_spawns_and_completes(seams):
    doc = TodoDocument.model_validate(
        {
            "id": TODO_ID,
            "user_id": USER_ID,
            "title": "Call with Arjun",
            "canvas_content": CANVAS,
            "created_at": NOW,
            "updated_at": NOW,
            "external_ref": {
                "source": ExternalRefSource.CALENDAR_PROPOSAL.value,
                "id": "thr-9:2026-01-20T15:00:00+00:00",
                "account": None,
            },
        }
    )
    seams["todo_repo"].get = AsyncMock(return_value=doc)
    seams["todos"].complete_tracked_todo = AsyncMock(return_value=True)

    outcome = await confirm_proposal(USER_ID, TODO_ID, now=NOW)

    assert (outcome.confirmed, outcome.event_id) == (True, "evt-mail-1")
    request = seams["create_event"].call_args.args[0]
    assert request.attendees == ["arjun@bigcorp.com"]
    seams["spawn"].assert_awaited_once()
    seams["todos"].complete_tracked_todo.assert_awaited_once()
    assert any(
        type(call.args[1]).__name__ == "CalendarEventConfirmed"
        for call in seams["capture"].call_args_list
        if len(call.args) > 1
    )


async def test_importing_an_ics_invite_proposes_its_events(seams):
    with patch(
        "app.services.calendar.mail_ingest._fetch_ics_texts",
        new=AsyncMock(return_value=[ICS_TIMED]),
    ):
        outcomes = await import_ics_from_mail(USER_ID, "msg-9", now=NOW)

    assert [o.outcome for o in outcomes] == [MailIngestOutcome.PROPOSED]
    kwargs = seams["todos"].create_tracked_todo.await_args.kwargs
    ref = kwargs["external_ref"]
    assert ref.source is ExternalRefSource.CALENDAR_PROPOSAL
    assert ref.id.startswith("invite-42@example.com:")
    assert "- Kind: ics_event" in kwargs["initial_canvas"]
    assert "- Source: ics" in kwargs["initial_canvas"]
    seams["create_event"].assert_not_awaited()
