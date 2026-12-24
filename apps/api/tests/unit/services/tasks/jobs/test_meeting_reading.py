"""Which meetings a run is about, read from the calendar as they are now."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

from fastapi import HTTPException
import pytest

from app.constants.tasks import RunCause, TaskAssignee
from app.models.calendar_models import GoogleCalendarEventResource
from app.models.task_models import TaskDocument, TaskEventDocument, TaskRunDocument
from app.models.user_models import UserDocument
from app.services.tasks.jobs.meetings import reading
from app.services.tasks.jobs.meetings.reading import Guest, Meeting, meetings_of
from app.services.tasks.jobs.shape import JobRun

pytestmark = pytest.mark.unit

STARTS = datetime(2027, 1, 7, 10, 0, tzinfo=UTC)
ID = "6a86d47d4d42eebf6a5670b3"


def _told(**said: object) -> dict[str, object]:
    return {"event_id": "e1", "start_time": STARTS.isoformat(), **said}


def _run(*payloads: dict[str, object]) -> JobRun:
    task = TaskDocument(
        id=ID,
        user_id=ID,
        title="T",
        assignee=TaskAssignee.GAIA,
        created_at=STARTS,
        updated_at=STARTS,
    )
    run = TaskRunDocument(
        id="r1",
        user_id=ID,
        task_id=ID,
        status="running",
        cause=RunCause.EVENT,
        started_at=STARTS,
        lease_expires_at=STARTS + timedelta(hours=1),
    )
    events = [
        TaskEventDocument(
            id=f"ev{n}",
            user_id=ID,
            task_id=ID,
            trigger_id="soon",
            event_key=f"k{n}",
            payload=payload,
        )
        for n, payload in enumerate(payloads)
    ]
    user = UserDocument(id=ID, email="me@gaia.dev")
    return JobRun(task=task, run=run, events=events, user=user, now=STARTS)


@pytest.fixture
def read(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    """Return the calendar's answer for every event; an empty one unless a test says otherwise."""
    calendar = AsyncMock(return_value=GoogleCalendarEventResource())
    monkeypatch.setattr(reading, "read_calendar_event", calendar)
    return calendar


async def test_a_meeting_is_read_from_the_calendar_it_is_in(read: AsyncMock) -> None:
    read.return_value = GoogleCalendarEventResource.model_validate(
        {
            "summary": " Kickoff ",
            "description": " Bring it ",
            "location": " Room 4 ",
            "start": {"dateTime": "2027-01-07T15:30:00+05:30"},
            "attendees": [
                {"email": "me@gaia.dev", "self": True},
                {"email": "room4@resource.example", "resource": True},
                {"displayName": "Nobody's address"},
                {"email": "alice@acme.com", "displayName": "Alice Rao"},
                {"email": '"raj@home"@gaia.dev'},
            ],
        }
    )
    (meeting,) = await meetings_of(_run(_told(calendar_id="team", summary="Old name")))
    read.assert_awaited_once_with(ID, "team", "e1")
    assert meeting == Meeting(
        id="e1",
        title="Kickoff",
        starts_at=STARTS,
        where="Room 4",
        place="Room 4",
        description="Bring it",
        others=(
            Guest("Alice Rao", "alice@acme.com"),
            Guest('"raj@home"', '"raj@home"@gaia.dev'),
        ),
    )
    assert meeting.occasion == "e1:2027-01-07T10:00:00+00:00"


@pytest.mark.parametrize(
    ("told", "title"), [({"summary": "Standup"}, "Standup"), ({}, "Untitled event")]
)
async def test_an_event_without_a_name_has_the_one_it_was_told_with(
    read: AsyncMock, told: dict[str, object], title: str
) -> None:
    timestamp = {"start_time": None, "start_timestamp": STARTS.timestamp()}
    (meeting,) = await meetings_of(_run(_told(**told, **timestamp)))
    read.assert_awaited_once_with(ID, "primary", "e1")
    assert meeting == Meeting("e1", title, STARTS, "", "", "", ())
    assert meeting.starts_at.tzinfo is UTC


async def test_a_calendar_that_does_not_answer_leaves_what_the_event_said(read: AsyncMock) -> None:
    read.side_effect = HTTPException(status_code=502, detail="down")
    said = {
        "summary": "Standup",
        "description": "Daily",
        "location": "Room 4",
        "attendees": [{"email": "alice@acme.com"}],
    }
    (meeting,) = await meetings_of(_run(_told(**said)))
    assert meeting == Meeting(
        "e1", "Standup", STARTS, "Room 4", "Room 4", "Daily", (Guest("alice", "alice@acme.com"),)
    )


@pytest.mark.parametrize(
    ("location", "where", "place"),
    [
        ("12 Canal Row, Leeds", "https://meet.google.com/abc", "12 Canal Row, Leeds"),
        # Zoom and others write their link where a place goes.
        ("https://zoom.us/j/1", "https://zoom.us/j/1", ""),
    ],
)
async def test_a_place_is_known_beside_a_link_and_a_link_is_no_place(
    read: AsyncMock, location: str, where: str, place: str
) -> None:
    read.return_value = GoogleCalendarEventResource.model_validate({"location": location})
    link = where if where != location else None
    (meeting,) = await meetings_of(_run(_told(hangout_link=link)))
    assert (meeting.where, meeting.place) == (where, place)


async def test_the_same_meeting_told_of_twice_is_one(read: AsyncMock) -> None:
    assert len(await meetings_of(_run(_told(), _told(), _told(event_id="e2")))) == 2


@pytest.mark.parametrize("told", [{}, {"start_time": STARTS.isoformat()}, {"event_id": "e1"}])
async def test_a_meeting_told_of_without_its_id_or_time_is_a_fault(
    read: AsyncMock, told: dict[str, object]
) -> None:
    why = "^a meeting was said to start soon without its id or its time$"
    with pytest.raises(ValueError, match=why):
        await meetings_of(_run(told))
