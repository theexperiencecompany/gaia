"""Spawner: one tracked todo per (event, instance), T-60/T-10 subs, short-lead late packet."""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.constants.notifications import NotificationKind, ProactiveMessageClass
from app.constants.todos import WaitingOn
from app.models.calendar_models import GoogleCalendarEventResource
from app.models.notification.details_models import CalendarPacketNotification
from app.models.todo_models import (
    ExternalRef,
    ExternalRefSource,
    TodoDocument,
    TrackedTodoCreation,
)
from app.services.calendar.spawn import SpawnReason, spawn_event_todo
from app.services.todos.errors import ExternalRefTakenError
from app.services.todos.ref_watch_spec import ref_watch

USER_ID = "507f1f77bcf86cd799439011"
NOW = datetime(2026, 1, 15, 9, 0, tzinfo=UTC)
SELF = {"self": True, "email": "me@acme.com", "responseStatus": "accepted"}


def _at(minutes: float) -> str:
    return (NOW + timedelta(minutes=minutes)).isoformat()


def _event(**overrides: object) -> GoogleCalendarEventResource:
    payload: dict[str, object] = {
        "id": "evt1",
        "summary": "Client call",
        "calendarId": "primary",
        "start": {"dateTime": _at(120)},
        "end": {"dateTime": _at(180)},
        "organizer": {"email": "client@bigcorp.com"},
        "attendees": [SELF, {"email": "client@bigcorp.com", "responseStatus": "accepted"}],
    }
    payload.update(overrides)
    return GoogleCalendarEventResource.model_validate(payload)


def _todo_doc(todo_id: str = "507f1f77bcf86cd7994390aa") -> TodoDocument:
    return TodoDocument.model_validate(
        {
            "id": todo_id,
            "user_id": USER_ID,
            "title": "Client call",
            "created_at": NOW,
            "updated_at": NOW,
            "external_ref": {
                "source": ExternalRefSource.CALENDAR_EVENT.value,
                "id": f"evt1:{_at(120)}",
                "account": "primary",
            },
        }
    )


@pytest.fixture
def seams():
    """Patch the spawner's collaborators where the spawner imports them."""
    with (
        patch("app.services.calendar.spawn.tracked_todo_service") as todos,
        patch(
            "app.services.calendar.spawn.register_subscription",
            new=AsyncMock(return_value=(MagicMock(), MagicMock(), True)),
        ) as subs,
        patch("app.services.calendar.spawn.calendar_repository") as prefs,
        patch("app.services.calendar.spawn.is_paid", new=AsyncMock(return_value=True)),
        patch("app.services.calendar.spawn.capture") as capture,
        patch("app.services.calendar.packet.notification_service") as notify_service,
        patch("app.services.calendar.packet.capture"),
        patch("app.services.calendar.packet.user_repository") as users,
    ):
        todos.create_tracked_todo = AsyncMock(
            return_value=TrackedTodoCreation(todo=_todo_doc(), reopened=False)
        )
        prefs.get_for_user = AsyncMock(return_value=None)
        notify_service.notify = AsyncMock()
        users.get = AsyncMock(return_value=None)
        yield {
            "todos": todos,
            "subs": subs,
            "capture": capture,
            "notify": notify_service,
        }


def _sub_kwargs(call) -> dict:
    return call.kwargs


@pytest.mark.unit
class TestSpawn:
    async def test_spawns_todo_with_ref_schedule_canvas_and_two_subs(self, seams):
        outcome = await spawn_event_todo(USER_ID, _event(), now=NOW)
        assert outcome.reason is SpawnReason.SPAWNED
        assert outcome.todo_id == "507f1f77bcf86cd7994390aa"

        create_kwargs = seams["todos"].create_tracked_todo.await_args.kwargs
        ref = create_kwargs["external_ref"]
        assert ref.source is ExternalRefSource.CALENDAR_EVENT
        assert ref.id == f"evt1:{_at(120)}"
        schedule = create_kwargs["schedule"]
        assert schedule.waiting_on is WaitingOn.EVENT
        # The backup check sits at the event end, inside the 14-day open-state limit.
        assert schedule.scheduled_at == NOW + timedelta(minutes=180)
        assert "Fingerprint:" in create_kwargs["initial_canvas"]

        sub_calls = seams["subs"].await_args_list
        assert len(sub_calls) == 2
        by_action = {_sub_kwargs(c)["action"].value: _sub_kwargs(c) for c in sub_calls}
        prep = by_action["execute"]
        assert prep["trigger_name"] == "calendar_event_starting_soon"
        assert prep["trigger_data"]["minutes_before_start"] == 60
        packet = by_action["notify"]
        assert packet["trigger_data"]["minutes_before_start"] == 10
        # Not short-lead: no immediate packet.
        seams["notify"].notify.assert_not_awaited()

    async def test_short_lead_event_delivers_late_packet_immediately(self, seams):
        event = _event(
            start={"dateTime": _at(5)},
            end={"dateTime": _at(35)},
        )
        outcome = await spawn_event_todo(USER_ID, event, now=NOW)
        assert outcome.reason is SpawnReason.SPAWNED
        seams["notify"].notify.assert_awaited_once()
        request = seams["notify"].notify.await_args.args[0]
        assert request.message_class is ProactiveMessageClass.USER_TIMED
        assert isinstance(request.details, CalendarPacketNotification)
        assert request.details.kind is NotificationKind.CALENDAR_PACKET
        assert request.details.lead_bucket == "late"

    async def test_unpaid_user_spawns_nothing(self, seams):
        with patch("app.services.calendar.spawn.is_paid", new=AsyncMock(return_value=False)):
            outcome = await spawn_event_todo(USER_ID, _event(), now=NOW)
        assert outcome.reason is SpawnReason.UNPAID
        assert outcome.todo_id is None
        seams["todos"].create_tracked_todo.assert_not_awaited()

    async def test_declined_event_is_skipped_without_todo(self, seams):
        event = _event(
            attendees=[
                {"self": True, "email": "me@acme.com", "responseStatus": "declined"},
                {"email": "client@bigcorp.com"},
            ]
        )
        outcome = await spawn_event_todo(USER_ID, event, now=NOW)
        assert outcome.reason is SpawnReason.SKIPPED
        seams["todos"].create_tracked_todo.assert_not_awaited()

    async def test_existing_open_todo_heals_subscriptions(self, seams):
        seams["todos"].create_tracked_todo = AsyncMock(
            side_effect=ExternalRefTakenError(_todo_doc())
        )
        outcome = await spawn_event_todo(USER_ID, _event(), now=NOW)
        assert outcome.reason is SpawnReason.EXISTS
        assert outcome.todo_id == "507f1f77bcf86cd7994390aa"
        assert seams["subs"].await_count == 2

    async def test_focus_event_registers_no_subscriptions(self, seams):
        event = _event(
            summary="Deep work block",
            attendees=[SELF],
            organizer={"self": True, "email": "me@acme.com"},
        )
        outcome = await spawn_event_todo(USER_ID, event, now=NOW)
        assert outcome.reason is SpawnReason.SPAWNED
        seams["subs"].assert_not_awaited()
        seams["notify"].notify.assert_not_awaited()


@pytest.mark.unit
class TestRefWatch:
    def test_calendar_event_ref_has_no_auto_watch(self):
        ref = ExternalRef(
            source=ExternalRefSource.CALENDAR_EVENT,
            id=f"evt1:{_at(120)}",
            account="primary",
        )
        assert ref_watch(ref) is None
