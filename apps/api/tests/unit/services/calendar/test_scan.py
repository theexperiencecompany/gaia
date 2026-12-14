"""SCAN reconciliation planner: live calendar vs open per-event todos (plan §4)."""

from datetime import UTC, datetime, timedelta

import pytest

from app.models.calendar_models import GoogleCalendarEventResource
from app.models.todo_models import TodoDocument
from app.services.calendar.classify import fingerprint
from app.services.calendar.scan import ScanActionKind, ScanReason, plan_actions

NOW = datetime(2026, 1, 15, 9, 0, tzinfo=UTC)
SELF = {"self": True, "email": "me@acme.com", "responseStatus": "accepted"}


def _at(hours: float) -> str:
    return (NOW + timedelta(hours=hours)).isoformat()


def _event(**overrides: object) -> GoogleCalendarEventResource:
    payload: dict[str, object] = {
        "id": "evt1",
        "summary": "Client call",
        "calendarId": "primary",
        "location": "Room A",
        "start": {"dateTime": _at(2)},
        "end": {"dateTime": _at(3)},
        "organizer": {"email": "client@bigcorp.com"},
        "attendees": [SELF, {"email": "client@bigcorp.com", "responseStatus": "accepted"}],
    }
    payload.update(overrides)
    return GoogleCalendarEventResource.model_validate(payload)


def _todo(event: GoogleCalendarEventResource, *, paused: bool = False) -> TodoDocument:
    from app.models.scheduler_models import DeactivationReason
    from app.services.calendar.classify import instance_start_iso

    canvas = f"# Client call\n\n## Event\n- Fingerprint: {fingerprint(event)}\n"
    payload: dict[str, object] = {
        "id": "507f1f77bcf86cd7994390aa",
        "user_id": "507f1f77bcf86cd799439011",
        "title": "Client call",
        "created_at": NOW,
        "updated_at": NOW,
        "canvas_content": canvas,
        "external_ref": {
            "source": "calendar_event",
            "id": f"{event.id}:{instance_start_iso(event)}",
            "account": "primary",
        },
    }
    if paused:
        payload["pause_reason"] = DeactivationReason.SUBSCRIPTION_LAPSED.value
    return TodoDocument.model_validate(payload)


@pytest.mark.unit
class TestPlanActions:
    def test_new_live_event_spawns(self):
        actions = plan_actions(live=[_event()], open_todos=[], now=NOW)
        assert len(actions) == 1
        assert actions[0].kind is ScanActionKind.SPAWN
        assert actions[0].reason is ScanReason.NEW

    def test_unchanged_event_needs_nothing(self):
        event = _event()
        actions = plan_actions(live=[event], open_todos=[_todo(event)], now=NOW)
        assert actions == []

    def test_changed_location_updates_todo(self):
        event = _event()
        todo = _todo(event)
        moved = _event(location="Room B")
        actions = plan_actions(live=[moved], open_todos=[todo], now=NOW)
        assert len(actions) == 1
        assert actions[0].kind is ScanActionKind.UPDATE
        assert actions[0].todo_id == "507f1f77bcf86cd7994390aa"

    def test_future_event_missing_from_live_completes_cancelled(self):
        todo = _todo(_event())
        actions = plan_actions(live=[], open_todos=[todo], now=NOW)
        assert len(actions) == 1
        assert actions[0].kind is ScanActionKind.COMPLETE
        assert actions[0].reason is ScanReason.EVENT_CANCELLED

    def test_past_instance_missing_is_history_not_cancellation(self):
        past = _event(start={"dateTime": _at(-5)}, end={"dateTime": _at(-4)})
        todo = _todo(past)
        actions = plan_actions(live=[], open_todos=[todo], now=NOW)
        assert actions == []

    def test_declined_live_event_completes_todo(self):
        event = _event()
        todo = _todo(event)
        declined = _event(
            attendees=[
                {"self": True, "email": "me@acme.com", "responseStatus": "declined"},
                {"email": "client@bigcorp.com"},
            ]
        )
        actions = plan_actions(live=[declined], open_todos=[todo], now=NOW)
        assert len(actions) == 1
        assert actions[0].kind is ScanActionKind.COMPLETE
        assert actions[0].reason is ScanReason.DECLINED

    def test_paused_todo_is_left_alone(self):
        todo = _todo(_event(), paused=True)
        actions = plan_actions(live=[], open_todos=[todo], now=NOW)
        assert actions == []
