"""The two tasks before a meeting: said once, on time, about the meeting as it is now."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
import hashlib
from importlib import import_module
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeIntegration, MakeUser
from tests.contracts.postgres.task_world import ME

from app.constants.meetings import (
    MEETING_PREP_BODY,
    MEETING_PREP_KEY,
    MEETING_REMINDER_BODY,
    MEETING_REMINDER_KEY,
)
from app.constants.user_activity import ActivityStatus
from app.db.repositories.task_events import task_event_repository
from app.db.repositories.task_runs import task_run_repository
from app.db.repositories.task_triggers import task_trigger_repository
from app.db.repositories.tasks import task_repository
from app.models.calendar_models import GoogleCalendarEventResource
from app.models.meeting_models import MeetingBrief
from app.models.memory_models import MemoryEntry, MemorySearchResult
from app.models.task_models import TaskAnswer, TaskDocument, TaskRunDocument
from app.models.web_search_models import SearchResultItem, WebSearchResult
from app.schemas.tasks import TaskCreateRequest
from app.services import checked_call
from app.services.tasks import writing
from app.services.tasks.engine import checks, pipelines
from app.services.tasks.engine.arriving import Pace, receive
from app.services.tasks.engine.pipelines import do_the_work
from app.services.tasks.engine.running import carry_out
from app.services.tasks.engine.starting import start_due
from app.services.tasks.jobs.meetings import prep, reading

STARTS = datetime(2027, 1, 7, 10, 0, tzinfo=UTC)
migration = import_module("app.db.migrations.versions.0031_meeting_jobs")
#: The words 137 of 149 live reminders held on 2026-12-23, by their md5.
SHIPPED_BEFORE = "dca88ca66fd70bf99aab6f5252d4dae7"


@pytest.fixture
def pooled_connections() -> bool:
    return True


@dataclass
class Calendar:
    """The user's calendar, and what is known of the people in it."""

    events: dict[str, dict[str, object] | None] = field(default_factory=dict)
    is_down: bool = False
    briefs: list[MeetingBrief] = field(default_factory=list)
    prompts: list[str] = field(default_factory=list)
    searched: list[str] = field(default_factory=list)

    async def read(
        self, _user_id: str, _calendar: str, event_id: str
    ) -> GoogleCalendarEventResource | None:
        if self.is_down:
            raise HTTPException(status_code=502, detail="down")
        event = self.events[event_id]
        return GoogleCalendarEventResource.model_validate(event) if event else None

    async def answer(self, _schema: type, prompt: str, **_: object) -> MeetingBrief:
        self.prompts.append(prompt)
        return self.briefs.pop(0)

    async def search(self, query: str, _count: int) -> WebSearchResult:
        self.searched.append(query)
        page = SearchResultItem(url="https://acme.com/alice", title="Alice", content="CTO at Acme")
        return WebSearchResult(web=[page], query=query)


@pytest.fixture
async def calendar(
    pg_engine: AsyncEngine,
    make_user: MakeUser,
    make_integration: MakeIntegration,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[Calendar]:
    await make_user(ME)
    await make_integration("googlecalendar")
    async with pg_engine.begin() as connection:
        await connection.execute(
            text("UPDATE users SET timezone = 'Asia/Kolkata', email = 'me@gaia.dev'")
        )
    for name, said in {
        "is_paid": True,
        "activity_status_of": ActivityStatus.ACTIVE,
        "_is_onboarded": True,
        "enforce_cost_budget": None,
    }.items():
        monkeypatch.setattr(checks, name, AsyncMock(return_value=said))
    here = Calendar()
    remembered = MemorySearchResult(
        memories=[MemoryEntry(content="Alice prefers short calls")], has_confident_match=True
    )
    with (
        patch.object(reading, "read_calendar_event", here.read),
        patch.object(checked_call, "ainvoke_structured", here.answer),
        patch.object(prep, "perform_search", here.search),
        patch.object(prep, "recall", AsyncMock(return_value=remembered)),
        patch.object(
            prep, "get_connected_integration_ids", AsyncMock(return_value={"googlecalendar"})
        ),
    ):
        yield here


def _event(title: str = "Acme kickoff", *guests: str, **said: object) -> dict[str, object]:
    everyone = [{"email": "me@gaia.dev", "self": True}, *({"email": each} for each in guests)]
    return {
        "summary": title,
        "start": {"dateTime": STARTS.isoformat()},
        "attendees": everyone if guests else None,
        **said,
    }


async def _task(pg_engine: AsyncEngine, key: str, body: str) -> TaskDocument:
    request = TaskCreateRequest.model_validate(
        {"title": "Meeting", "body": body, "assignee": "gaia"}
    )
    task = await writing.create_task(ME, request, "Asia/Kolkata")
    async with pg_engine.begin() as connection:
        await connection.execute(
            text("UPDATE tasks SET system_key = :key, origin = 'system'"), {"key": key}
        )
        await connection.execute(
            text(
                "INSERT INTO task_triggers (id, task_id, user_id, kind, set_by, trigger_name)"
                " VALUES ('soon', :task, :me, 'event', 'user', 'calendar_event_starting_soon')"
            ),
            {"task": task.id, "me": ME},
        )
    found = await task_repository.get(task.id, user_id=ME)
    assert found is not None
    return found


async def _starts_soon(*event_ids: str, **said: object) -> None:
    trigger = await task_trigger_repository.get("soon", user_id=ME)
    assert trigger is not None
    for id_ in event_ids:
        payload = {"event_id": id_, "calendar_id": "primary", "start_time": STARTS.isoformat()}
        await receive(trigger, id_, {**payload, **said}, datetime.now(UTC), Pace(is_urgent=True))


async def _run(task: TaskDocument) -> TaskRunDocument:
    assert await start_due(datetime.now(UTC)) == 1
    live = await task_run_repository.live(task.id)
    assert live is not None
    await carry_out(live.id, do_the_work)
    run = await task_run_repository.get(live.id, user_id=ME)
    assert run is not None
    return run


async def _said(pg_engine: AsyncEngine) -> list[str]:
    async with pg_engine.connect() as connection:
        rows = await connection.execute(
            text(
                "SELECT payload ->> 'message' FROM outbox WHERE effect = 'task_message'"
                " ORDER BY created_at, id"
            )
        )
        return [str(row[0]) for row in rows]


async def test_a_reminder_says_what_when_and_where_and_asks_no_model(
    pg_engine: AsyncEngine, calendar: Calendar
) -> None:
    task = await _task(pg_engine, MEETING_REMINDER_KEY, MEETING_REMINDER_BODY)
    calendar.events = {
        "e1": _event("Standup"),
        "e2": _event(
            "Demo",
            conferenceData={
                "entryPoints": [
                    {"entryPointType": "phone", "uri": "tel:1"},
                    {"entryPointType": "video", "uri": "https://zoom.us/j/1"},
                ]
            },
        ),
        "e3": _event("Lunch", location="Cafe Mondegar"),
    }
    await _starts_soon("e1", hangout_link="https://meet.google.com/abc")
    await _starts_soon("e2", "e3")

    run = await _run(task)

    assert (run.status, run.run_mode) == ("success", "job")
    assert sorted(await _said(pg_engine)) == [
        "Demo · 3:30 PM\nJoin: https://zoom.us/j/1",
        "Lunch · 3:30 PM\nAt: Cafe Mondegar",
        "Standup · 3:30 PM\nJoin: https://meet.google.com/abc",
    ]
    assert calendar.prompts == []


async def test_a_meeting_cancelled_or_moved_since_is_not_told_of(
    pg_engine: AsyncEngine, calendar: Calendar
) -> None:
    task = await _task(pg_engine, MEETING_REMINDER_KEY, MEETING_REMINDER_BODY)
    later = (STARTS + timedelta(hours=1)).isoformat()
    calendar.events = {"gone": None, "moved": _event(start={"dateTime": later})}
    await _starts_soon("gone", "moved")
    run = await _run(task)
    assert (run.status, run.summary) == ("success", "The meeting was cancelled or moved")
    assert await _said(pg_engine) == []


async def test_a_calendar_that_does_not_answer_costs_no_reminder(
    pg_engine: AsyncEngine, calendar: Calendar
) -> None:
    task = await _task(pg_engine, MEETING_REMINDER_KEY, MEETING_REMINDER_BODY)
    calendar.is_down = True
    await _starts_soon("e1", summary="Standup", location="Room 4")
    await _run(task)
    assert await _said(pg_engine) == ["Standup · 3:30 PM\nAt: Room 4"]


async def test_a_reminder_the_user_reworded_is_their_agents(
    pg_engine: AsyncEngine, calendar: Calendar, monkeypatch: pytest.MonkeyPatch
) -> None:
    agent = AsyncMock(side_effect=RuntimeError("no agent here"))
    monkeypatch.setattr(pipelines, "do_with_agent", agent)
    task = await _task(pg_engine, MEETING_REMINDER_KEY, "Remind me in Hindi")
    await _starts_soon("e1")
    with pytest.raises(RuntimeError, match="no agent here"):
        await _run(task)
    agent.assert_awaited_once()


async def test_a_briefing_reads_what_is_known_of_who_is_in_it(
    pg_engine: AsyncEngine, calendar: Calendar
) -> None:
    task = await _task(pg_engine, MEETING_PREP_KEY, MEETING_PREP_BODY)
    open_one = TaskCreateRequest.model_validate({"title": "Send alice the contract"})
    await writing.create_task(ME, open_one, "UTC")
    calendar.events = {
        "e1": _event("Acme kickoff", "alice@acme.com", "raj@gaia.dev", description="Bring the plan")
    }
    calendar.briefs = [MeetingBrief(message="Acme kickoff · 3:30 PM · with Alice", work="")]
    await _starts_soon("e1", hangout_link="https://meet.google.com/abc")

    run = await _run(task)

    assert (run.status, run.run_mode) == ("success", "job")
    (prompt,) = calendar.prompts
    for known in (
        "alice <alice@acme.com> (from outside)",
        "raj <raj@gaia.dev> (same company)",
        "Bring the plan",
        "Alice prefers short calls",
        "- Send alice the contract",
        "CTO at Acme (https://acme.com/alice)",
    ):
        assert known in prompt
    # Only people from outside are looked up, and the shipped words are not taken for the user's.
    assert calendar.searched == ["alice acme.com"]
    assert "OWN WORDS ON THESE BRIEFINGS\n" not in prompt
    assert await _said(pg_engine) == [
        "Acme kickoff · 3:30 PM · with Alice\nJoin: https://meet.google.com/abc"
    ]


async def test_an_event_with_nobody_else_in_it_gets_no_briefing(
    pg_engine: AsyncEngine, calendar: Calendar
) -> None:
    task = await _task(pg_engine, MEETING_PREP_KEY, MEETING_PREP_BODY)
    room = {"email": "room4@resource.calendar.google.com", "resource": True}
    calendar.events = {"e1": _event("Gym"), "e2": _event("Focus", attendees=[room])}
    await _starts_soon("e1", "e2")
    run = await _run(task)
    assert run.summary == "Nobody else is in it"
    assert calendar.prompts == []
    assert await _said(pg_engine) == []


async def test_what_the_user_wants_beyond_the_facts_is_left_to_the_agent(
    pg_engine: AsyncEngine, calendar: Calendar
) -> None:
    task = await _task(pg_engine, MEETING_PREP_KEY, "Brief me, and pull the deal from HubSpot")
    calendar.events = {"e1": _event("Acme kickoff", "alice@acme.com")}
    calendar.briefs = [MeetingBrief(message="Acme kickoff", work="Pull Acme's deal from HubSpot")]
    await _starts_soon("e1")
    await _run(task)
    assert "Brief me, and pull the deal from HubSpot" in calendar.prompts[0]
    (left,) = await task_event_repository.due_answers(datetime.now(UTC), limit=5)
    brief = TaskAnswer.model_validate(left.payload)
    assert brief.is_left_over
    assert "Pull Acme's deal from HubSpot" in brief.note


def test_the_words_that_shipped_before_are_the_ones_the_migration_brings_up_to_date() -> None:
    assert (
        hashlib.md5(migration._BEFORE.encode(), usedforsecurity=False).hexdigest() == SHIPPED_BEFORE
    )
    assert migration._AFTER == MEETING_REMINDER_BODY
