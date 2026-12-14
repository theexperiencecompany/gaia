"""Calendar event classification — the one owner of kind/packet-depth/skip rules (plan §3)."""

from datetime import UTC, datetime, timedelta

import pytest

from app.models.calendar_models import GoogleCalendarEventResource
from app.models.todo_models import ExternalRefSource
from app.services.calendar.classify import (
    EventKind,
    PacketDepth,
    SkipReason,
    classify_event,
    external_ref_for,
    fingerprint,
)

NOW = datetime(2026, 1, 15, 9, 0, tzinfo=UTC)
SELF = {"self": True, "email": "me@acme.com", "responseStatus": "accepted"}


def _at(hours: float) -> str:
    return (NOW + timedelta(hours=hours)).isoformat()


def _event(**overrides: object) -> GoogleCalendarEventResource:
    payload: dict[str, object] = {
        "id": "evt1",
        "summary": "Client call",
        "start": {"dateTime": _at(2)},
        "end": {"dateTime": _at(3)},
        "organizer": {"email": "boss@acme.com"},
        "attendees": [SELF, {"email": "ana@acme.com", "responseStatus": "accepted"}],
    }
    payload.update(overrides)
    return GoogleCalendarEventResource.model_validate(payload)


@pytest.mark.unit
class TestClassify:
    def test_external_meeting_gets_full_prep(self):
        event = _event(
            organizer={"email": "client@bigcorp.com", "displayName": "Client"},
            attendees=[SELF, {"email": "client@bigcorp.com", "responseStatus": "accepted"}],
        )
        result = classify_event(event, NOW)
        assert result.kind is EventKind.EXTERNAL_MEETING
        assert result.packet_depth is PacketDepth.FULL
        assert result.prep_needed is True
        assert result.should_spawn is True

    def test_internal_meeting_same_domain(self):
        result = classify_event(_event(), NOW)
        assert result.kind is EventKind.INTERNAL_MEETING
        assert result.packet_depth is PacketDepth.FULL
        assert result.prep_needed is True

    def test_declined_invite_is_skipped(self):
        event = _event(
            attendees=[
                {"self": True, "email": "me@acme.com", "responseStatus": "declined"},
                {"email": "ana@acme.com"},
            ]
        )
        result = classify_event(event, NOW)
        assert result.skip_reason is SkipReason.DECLINED
        assert result.should_spawn is False

    def test_past_event_is_skipped(self):
        event = _event(
            start={"dateTime": _at(-3)},
            end={"dateTime": _at(-2)},
        )
        assert classify_event(event, NOW).skip_reason is SkipReason.PAST

    def test_cancelled_event_is_skipped(self):
        event = _event(status="cancelled")
        assert classify_event(event, NOW).skip_reason is SkipReason.CANCELLED

    def test_all_day_holiday_is_skipped(self):
        event = _event(
            summary="Company holiday",
            start={"date": "2026-01-16"},
            end={"date": "2026-01-17"},
            attendees=None,
            organizer={"self": True, "email": "me@acme.com"},
        )
        result = classify_event(event, NOW)
        assert result.skip_reason is SkipReason.ALL_DAY
        assert result.should_spawn is False

    def test_all_day_deadline_spawns(self):
        event = _event(
            summary="Tax filing deadline",
            start={"date": "2026-01-20"},
            end={"date": "2026-01-21"},
            attendees=None,
            organizer={"self": True, "email": "me@acme.com"},
        )
        result = classify_event(event, NOW)
        assert result.kind is EventKind.DEADLINE
        assert result.should_spawn is True
        assert result.is_all_day is True

    def test_solo_focus_block_is_silent(self):
        event = _event(
            summary="Deep work block",
            attendees=[SELF],
            organizer={"self": True, "email": "me@acme.com"},
        )
        result = classify_event(event, NOW)
        assert result.kind is EventKind.FOCUS
        assert result.packet_depth is PacketDepth.SILENT
        assert result.prep_needed is False
        assert result.should_spawn is True

    def test_solo_dentist_is_personal_minimal(self):
        event = _event(
            summary="Dentist appointment",
            attendees=None,
            organizer={"self": True, "email": "me@acme.com"},
        )
        result = classify_event(event, NOW)
        assert result.kind is EventKind.PERSONAL
        assert result.packet_depth is PacketDepth.MINIMAL
        assert result.prep_needed is False

    def test_flight_is_travel_with_prep(self):
        event = _event(
            summary="Flight UA123 to JFK",
            attendees=None,
            organizer={"self": True, "email": "me@acme.com"},
        )
        result = classify_event(event, NOW)
        assert result.kind is EventKind.TRAVEL
        assert result.packet_depth is PacketDepth.FULL
        assert result.prep_needed is True

    def test_recurring_standup_is_one_liner_without_prep(self):
        event = _event(
            summary="Daily standup",
            recurrence=["RRULE:FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR"],
        )
        result = classify_event(event, NOW)
        assert result.kind is EventKind.INTERNAL_MEETING
        assert result.packet_depth is PacketDepth.ONE_LINER
        assert result.prep_needed is False
        assert result.is_recurring is True

    def test_ref_identity_encodes_event_and_instance_start(self):
        event = _event(calendarId="cal-9")
        ref = external_ref_for(event)
        assert ref is not None
        assert ref.source is ExternalRefSource.CALENDAR_EVENT
        assert ref.id == f"evt1:{_at(2)}"
        assert ref.account == "cal-9"

    def test_fingerprint_ignores_attendee_order_but_tracks_location(self):
        base = _event(location="Room A")
        reordered = _event(
            location="Room A",
            attendees=list(
                reversed([SELF, {"email": "ana@acme.com", "responseStatus": "accepted"}])
            ),
        )
        moved = _event(location="Room B")
        assert fingerprint(base) == fingerprint(reordered)
        assert fingerprint(base) != fingerprint(moved)
