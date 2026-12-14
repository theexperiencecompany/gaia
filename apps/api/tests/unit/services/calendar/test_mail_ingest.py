"""Gmail realtime path: provider confirmations auto-add, person mail proposes, changes mutate."""

from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.constants.desk_buckets import DeskBucket
from app.models.calendar_models import CalendarPreferencesDocument, GoogleCalendarEventResource
from app.models.todo_models import ExternalRefSource, TodoDocument, TrackedTodoCreation
from app.services.calendar.mail_ingest import (
    MailIngestOutcome,
    confirm_proposal,
    ingest_booking_mail,
)
from app.services.calendar.spawn import SpawnOutcome, SpawnReason
from app.services.mail.email_verdict import EmailVerdict
from app.services.todos.errors import ExternalRefTakenError

pytestmark = pytest.mark.unit

USER_ID = "507f1f77bcf86cd799439011"
NOW = datetime(2026, 1, 15, 9, 0, tzinfo=UTC)
TODO_ID = "507f1f77bcf86cd7994390bb"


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
            "description": "Added from mail booking ZKX4PD",
        }
    )


def _flight_data() -> dict[str, object]:
    return {
        "id": "msg-1",
        "thread_id": "thr-1",
        "sender": "Airline Notifications <noreply@airline.example>",
        "subject": "Your flight booking confirmed",
        "message_text": (
            "Booking confirmed. Confirmation number: ZKX4PD\n"
            "Flight AA100 departs 2026-03-02T09:30:00Z\n"
            "Arrives 2026-03-02T12:45:00Z\n"
        ),
        "label_ids": ["INBOX"],
    }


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
            "app.services.calendar.mail_ingest.email_verdict",
            new=AsyncMock(return_value=EmailVerdict(answers={}, bucket=DeskBucket.REPLY)),
        ) as verdict,
        patch(
            "app.services.calendar.mail_ingest.fetch_all_calendar_events",
            new=AsyncMock(return_value=MagicMock(items=[], truncated=False)),
        ),
        patch("app.services.calendar.mail_ingest.tracked_todo_service") as todos,
    ):
        prefs_repo.get_for_user = AsyncMock(return_value=_prefs())
        proposal_doc = TodoDocument.model_validate(
            {
                "id": TODO_ID,
                "user_id": USER_ID,
                "title": "Call",
                "created_at": NOW,
                "updated_at": NOW,
                "external_ref": {
                    "source": ExternalRefSource.CALENDAR_PROPOSAL.value,
                    "id": "thr-9:2026-01-20T15:00:00+00:00",
                    "account": None,
                },
            }
        )
        todos.create_tracked_todo = AsyncMock(
            return_value=TrackedTodoCreation(todo=proposal_doc, reopened=False)
        )
        yield {
            "create_event": create_event,
            "spawn": spawn,
            "capture": capture,
            "verdict": verdict,
            "todos": todos,
            "prefs_repo": prefs_repo,
        }


async def test_provider_confirmation_auto_adds_and_spawns(seams):
    outcome = await ingest_booking_mail(USER_ID, _flight_data(), now=NOW)
    assert outcome is MailIngestOutcome.AUTO_ADDED
    seams["create_event"].assert_awaited_once()
    body = seams["create_event"].call_args.args[0]
    assert body.attendees is None  # provider bookings never mail other people
    assert "ZKX4PD" in body.description
    seams["spawn"].assert_awaited_once()


async def test_auto_add_policy_off_proposes_instead(seams):
    seams["prefs_repo"].get_for_user = AsyncMock(return_value=_prefs(auto_add=False))
    outcome = await ingest_booking_mail(USER_ID, _flight_data(), now=NOW)
    assert outcome is MailIngestOutcome.PROPOSED
    seams["create_event"].assert_not_awaited()
    ref = seams["todos"].create_tracked_todo.call_args.kwargs["external_ref"]
    assert ref.source is ExternalRefSource.CALENDAR_PROPOSAL
    proposed = [c for c in seams["capture"].call_args_list]
    assert any(
        type(c.args[1]).__name__ == "CalendarEventProposed" for c in proposed if len(c.args) > 1
    )


async def test_person_request_proposes_only_on_reply_bucket(seams):
    data = {
        "id": "msg-9",
        "thread_id": "thr-9",
        "sender": "Arjun Mehta <arjun@bigcorp.com>",
        "subject": "Call next week?",
        "message_text": "Can we meet 2026-01-20T15:00:00Z to talk renewals? Are you free then?",
        "label_ids": ["INBOX"],
        "to": "me@acme.com",
        "payload": {"headers": []},
    }
    outcome = await ingest_booking_mail(USER_ID, data, now=NOW)
    assert outcome is MailIngestOutcome.PROPOSED
    seams["create_event"].assert_not_awaited()


async def test_duplicate_proposal_is_reported_exists(seams):
    seams["todos"].create_tracked_todo = AsyncMock(
        side_effect=ExternalRefTakenError(
            TodoDocument.model_validate(
                {
                    "id": TODO_ID,
                    "user_id": USER_ID,
                    "title": "x",
                    "created_at": NOW,
                    "updated_at": NOW,
                }
            )
        )
    )
    data = _flight_data()
    data["sender"] = "Arjun Mehta <arjun@bigcorp.com>"
    data["subject"] = "Call?"
    data["message_text"] = "Can we meet 2026-03-02T09:30:00Z? Confirmation number: ZKX4PD"
    outcome = await ingest_booking_mail(USER_ID, data, now=NOW)
    assert outcome is MailIngestOutcome.EXISTS


async def test_cancel_mail_deletes_matched_event(seams):
    with (
        patch(
            "app.services.calendar.mail_ingest.search_calendar_events_native",
            new=AsyncMock(
                return_value=MagicMock(
                    matching_events=[
                        _created_event().model_copy(
                            update={"description": "Added from mail booking ZKX4PD"}
                        )
                    ]
                )
            ),
        ),
        patch(
            "app.services.calendar.mail_ingest.delete_calendar_event",
            new=AsyncMock(return_value=None),
        ) as delete_event,
    ):
        data = _flight_data()
        data["subject"] = "Flight cancelled"
        data["message_text"] = "Your flight booking is cancelled. Confirmation number: ZKX4PD\n"
        outcome = await ingest_booking_mail(USER_ID, data, now=NOW)
    assert outcome is MailIngestOutcome.DELETED
    delete_event.assert_awaited_once()


async def test_confirm_proposal_creates_event_spawns_and_completes(seams):
    canvas = (
        "# Proposed\n\n## Proposed event\n"
        "- Kind: meeting_request\n"
        "- Summary: Call with Arjun\n"
        "- Start: 2026-01-20T15:00:00+00:00\n"
        "- End: 2026-01-20T16:00:00+00:00\n"
        "- All day: no\n"
        "- Location:\n"
        "- Organizer: arjun@bigcorp.com\n"
        "- Confirmation ref:\n"
        "- Source: gmail\n"
    )
    doc = TodoDocument.model_validate(
        {
            "id": TODO_ID,
            "user_id": USER_ID,
            "title": "Call with Arjun",
            "canvas_content": canvas,
            "created_at": NOW,
            "updated_at": NOW,
            "external_ref": {
                "source": ExternalRefSource.CALENDAR_PROPOSAL.value,
                "id": "thr-9:2026-01-20T15:00:00+00:00",
                "account": None,
            },
        }
    )
    with (
        patch(
            "app.services.calendar.mail_ingest.todo_repository.get",
            new=AsyncMock(return_value=doc),
        ),
        patch(
            "app.services.calendar.mail_ingest.tracked_todo_service.complete_tracked_todo",
            new=AsyncMock(return_value=True),
        ) as complete,
    ):
        outcome = await confirm_proposal(USER_ID, TODO_ID, now=NOW)
    assert outcome.confirmed is True
    assert outcome.event_id == "evt-mail-1"
    body = seams["create_event"].call_args.args[0]
    assert body.attendees == ["arjun@bigcorp.com"]
    complete.assert_awaited_once()
    assert any(
        type(c.args[1]).__name__ == "CalendarEventConfirmed"
        for c in seams["capture"].call_args_list
        if len(c.args) > 1
    )
