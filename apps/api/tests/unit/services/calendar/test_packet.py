"""T-10 packet delivery: canvas excerpt, CALENDAR_PACKET details, USER_TIMED, deterministic id."""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest

from app.constants.notifications import NotificationKind, ProactiveMessageClass
from app.models.notification.details_models import CalendarPacketNotification
from app.services.calendar.packet import PacketContext, deliver_calendar_packet
from app.services.canvas_markdown import brief_lines_from_canvas

USER_ID = "507f1f77bcf86cd799439011"
NOW = datetime(2026, 1, 15, 9, 0, tzinfo=UTC)
START = NOW + timedelta(minutes=10)

CANVAS = """# Client call

## Event
- Event: evt1 on calendar primary

## Context
- Their stack is Postgres
- Last thread agreed pricing
- Open: send the deck
-noise line without space
<!-- a comment -->
- One more
- Two more
- Three more
- Four more

## Current State
- fallback line
"""


def _ctx() -> PacketContext:
    return PacketContext(
        user_id=USER_ID,
        todo_id="todo-1",
        event_id="evt1",
        occurrence_key=f"evt1:{START.isoformat()}",
        lead_bucket="t10",
        title="Client call",
        start_at=START,
        end_at=START + timedelta(hours=1),
        location="Meet link in invite",
        join_url="https://meet.example/abc",
        brief_lines=brief_lines_from_canvas(CANVAS),
    )


@pytest.fixture
def mock_notify():
    with (
        patch("app.services.calendar.packet.notification_service") as service,
        patch("app.services.calendar.packet.capture"),
        patch("app.services.calendar.packet.user_repository") as users,
    ):
        service.notify = AsyncMock()
        users.get = AsyncMock(return_value=None)
        yield service


@pytest.mark.unit
class TestBriefLines:
    def test_extracts_context_bullets_capped_at_five(self):
        assert brief_lines_from_canvas(CANVAS) == (
            "Their stack is Postgres",
            "Last thread agreed pricing",
            "Open: send the deck",
            "One more",
            "Two more",
        )

    def test_falls_back_to_current_state_without_context(self):
        canvas = "# T\n\n## Current State\n- only this\n"
        assert brief_lines_from_canvas(canvas) == ("only this",)

    def test_empty_canvas_gives_no_lines(self):
        assert brief_lines_from_canvas(None) == ()
        assert brief_lines_from_canvas("") == ()


@pytest.mark.unit
class TestDeliverPacket:
    async def test_delivers_user_timed_calendar_packet(self, mock_notify):
        await deliver_calendar_packet(_ctx())
        request = mock_notify.notify.await_args.args[0]
        assert request.message_class is ProactiveMessageClass.USER_TIMED
        assert isinstance(request.details, CalendarPacketNotification)
        assert request.details.kind is NotificationKind.CALENDAR_PACKET
        assert request.details.todo_id == "todo-1"
        assert request.details.event_id == "evt1"
        assert request.details.lead_bucket == "t10"
        assert "Client call" in request.content.title
        assert "Their stack is Postgres" in request.content.body
        assert "https://meet.example/abc" in request.content.body

    async def test_same_occurrence_delivers_with_same_notification_id(self, mock_notify):
        await deliver_calendar_packet(_ctx())
        await deliver_calendar_packet(_ctx())
        first = mock_notify.notify.await_args_list[0].args[0]
        second = mock_notify.notify.await_args_list[1].args[0]
        assert first.id == second.id
