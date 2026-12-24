"""A calendar write tells the user's clients once, through the real Redis broadcast channel.

The web calendar caches events in React Query and re-reads them only on this push
or a reconnect, so a write that does not push leaves every open tab stale, and a
read that pushes refetches the calendar for nothing. The proxy call to Composio is the seam.
"""

from __future__ import annotations

from collections.abc import Iterator
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from fastapi import HTTPException
import pytest

from app.constants.calendar import CALENDAR_CHANGED_EVENT
from app.models.calendar_models import EventDeleteRequest, EventUpdateRequest
from app.services import calendar_service
from tests.helpers import published_broadcasts

GOOGLE_EVENT = {
    "id": "evt_1",
    "summary": "Standup",
    "start": {"dateTime": "2026-11-14T09:00:00+00:00"},
    "end": {"dateTime": "2026-11-14T09:30:00+00:00"},
}


@pytest.fixture
def user() -> str:
    # Pub/Sub ignores the Redis db, so every xdist worker's pushes reach every subscriber.
    return f"calendar_push_{uuid4().hex}"


@pytest.fixture
def google() -> Iterator[AsyncMock]:
    with patch.object(calendar_service, "proxy_request", new_callable=AsyncMock) as proxy:
        proxy.return_value = GOOGLE_EVENT
        yield proxy


async def test_deleting_an_event_pushes_one_calendar_change(
    google, broadcast_channel, user
) -> None:
    await calendar_service.delete_calendar_event(EventDeleteRequest(event_id="evt_1"), user)

    assert await published_broadcasts(broadcast_channel, user) == [
        {"user_id": user, "message": {"type": CALENDAR_CHANGED_EVENT}}
    ]


async def test_an_update_reads_then_writes_and_pushes_once(google, broadcast_channel, user) -> None:
    await calendar_service.update_calendar_event(
        EventUpdateRequest(event_id="evt_1", summary="Retro"), user
    )

    assert [request.args[0].method for request in google.await_args_list] == ["GET", "PATCH"]
    assert await published_broadcasts(broadcast_channel, user) == [
        {"user_id": user, "message": {"type": CALENDAR_CHANGED_EVENT}}
    ]


async def test_a_read_pushes_nothing(google, broadcast_channel, user) -> None:
    google.return_value = {"items": []}

    await calendar_service.list_calendars(user)

    assert await published_broadcasts(broadcast_channel, user) == []


async def test_a_refused_write_pushes_nothing(google, broadcast_channel, user) -> None:
    google.side_effect = HTTPException(status_code=500, detail="boom")

    with pytest.raises(HTTPException):
        await calendar_service.delete_calendar_event(EventDeleteRequest(event_id="evt_1"), user)

    assert await published_broadcasts(broadcast_channel, user) == []
