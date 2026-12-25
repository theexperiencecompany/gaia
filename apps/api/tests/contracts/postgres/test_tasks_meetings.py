"""The two tasks before a meeting: said once, on time, about the meeting as it is now."""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
import hashlib
from importlib import import_module
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException
from langchain_core.runnables import RunnableConfig
from pydantic import ValidationError
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeIntegration, MakeUser
from tests.contracts.postgres.task_world import ME
from tests.helpers import emitted_log_records

from app.agents.llm.exceptions import MalformedStructuredOutputError
from app.agents.prompts.meeting_prompts import (
    EVENT_BRIEF_PROMPT,
    MEETING_BRIEF_PROMPT,
    MEETING_BRIEF_REJECTED,
    MEETING_BRIEF_UNREADABLE,
)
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
from app.models.composio_schemas.gmail import GmailMessageView
from app.models.meeting_models import EventBrief, MeetingBrief
from app.models.memory_models import MemoryEntry, MemorySearchResult
from app.models.task_models import TaskAnswer, TaskDocument, TaskRunDocument
from app.models.web_search_models import SearchResultItem, WebSearchResult
from app.schemas.tasks import TaskCreateRequest
from app.services import checked_call
from app.services.tasks import writing
from app.services.tasks.engine import checks, delivering, pipelines
from app.services.tasks.engine.arriving import Pace, receive
from app.services.tasks.engine.pipelines import do_the_work
from app.services.tasks.engine.running import carry_out
from app.services.tasks.engine.starting import start_due
from app.services.tasks.jobs import running as jobs_running
from app.services.tasks.jobs.meetings import prep, reading
from app.utils.general_utils import clip_text

STARTS = datetime(2027, 1, 7, 10, 0, tzinfo=UTC)
migration = import_module("app.db.migrations.versions.0048_meeting_jobs")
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
    briefs: list[MeetingBrief | EventBrief | Exception] = field(default_factory=list)
    prompts: list[str] = field(default_factory=list)
    searched: list[str] = field(default_factory=list)
    #: What each source was asked, by its name.
    asked: dict[str, tuple[object, ...]] = field(default_factory=dict)

    async def read(
        self, user_id: str, calendar: str, event_id: str
    ) -> GoogleCalendarEventResource | None:
        self.asked["calendar"] = (user_id, calendar)
        if self.is_down:
            raise HTTPException(status_code=502, detail="down")
        event = self.events[event_id]
        return GoogleCalendarEventResource.model_validate(event) if event else None

    async def answer(
        self, schema: type, prompt: str, *, label: str, config: RunnableConfig, **_: object
    ) -> MeetingBrief | EventBrief:
        self.asked["model"] = (schema, label, config.get("configurable", {}).get("user_id"))
        self.prompts.append(prompt)
        said = self.briefs.pop(0)
        if isinstance(said, Exception):
            raise said
        return said

    async def search(self, query: str, count: int) -> WebSearchResult:
        self.searched.append(query)
        self.asked["web"] = (count,)
        if "nobody" in query:
            return WebSearchResult(web=[], query=query)
        page = SearchResultItem(url="https://acme.com/alice", title="Alice", content="CTO at Acme")
        return WebSearchResult(web=[page, page], query=query)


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


def _mail(subject: str, *, body: str | None, snippet: str) -> GmailMessageView:
    return GmailMessageView(
        id=subject,
        thread_id="t",
        sender="alice@acme.com",
        from_address="alice@acme.com",
        to="me@gaia.dev",
        subject=subject,
        snippet=snippet,
        time="2027-01-05 09:00",
        is_read=True,
        attachments=[],
        labels=[],
        cc="",
        bcc="",
        body=body,
    )


async def test_a_briefing_is_written_from_all_there_is_and_nothing_else(
    pg_engine: AsyncEngine, calendar: Calendar, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = datetime(2027, 1, 7, 9, 30, tzinfo=UTC)
    monkeypatch.setattr(jobs_running, "datetime", SimpleNamespace(now=lambda _zone: now))
    monkeypatch.setattr(prep, "untrusted_fence", lambda: "<<fence>>")
    monkeypatch.setattr(
        prep,
        "get_connected_integration_ids",
        AsyncMock(side_effect=lambda user: {ME: {"gmail"}}[user]),
    )
    memories = [MemoryEntry(content=words) for words in ("Alice prefers short calls", "Raj cooks")]
    recall = AsyncMock(return_value=MemorySearchResult(memories=memories, has_confident_match=True))
    monkeypatch.setattr(prep, "recall", recall)
    find = AsyncMock(return_value=["m2", "m1"])
    read = AsyncMock(
        return_value=[
            _mail("Contract", body="x" * 701, snippet="cut"),
            _mail("Lunch", body=None, snippet="See you at one"),
        ]
    )
    monkeypatch.setattr(prep, "find_messages", find)
    monkeypatch.setattr(prep, "read_messages", read)
    task = await _task(pg_engine, MEETING_PREP_KEY, "In Hindi, please")
    for title, body in (
        ("Send Alice Rao the contract", None),
        ("The deck", "bo asked for it"),
        ("Buy milk", None),
    ):
        own = TaskCreateRequest.model_validate({"title": title, "body": body})
        await writing.create_task(ME, own, "UTC")
    guests = [
        {"email": "alice@acme.com", "displayName": "Alice Rao"},
        {"email": "raj@gaia.dev"},
        {"email": "bo@gmail.com"},
        {"email": "nobody@x.co"},
        {"email": "fourth@y.co"},
    ]
    calendar.events = {"e1": _event(" Acme kickoff ", attendees=guests, description=" Bring it ")}
    calendar.briefs = [MeetingBrief(message="Acme kickoff", work="")]
    await _starts_soon("e1")

    await _run(task)

    since = int((now - timedelta(days=90)).timestamp())
    anyone = " OR ".join(f"from:{each['email']} OR to:{each['email']}" for each in guests)
    find.assert_awaited_once_with(ME, None, f"after:{since} ({anyone})", limit=6)
    read.assert_awaited_once_with(ME, None, ["m2", "m1"], "full")
    recall.assert_awaited_once_with(ME, "Alice Rao, raj, bo, nobody, fourth: Acme kickoff", limit=8)
    # Three people from outside are looked up, one with no company by name alone.
    assert calendar.searched == ["Alice Rao acme.com", "bo", "nobody x.co"]
    assert calendar.asked == {
        "calendar": (ME, "primary"),
        "web": (3,),
        "model": (MeetingBrief, "meeting_brief", ME),
    }
    pages = "\n".join(["  - Alice: CTO at Acme (https://acme.com/alice)"] * 2)
    (prompt,) = calendar.prompts
    assert prompt == MEETING_BRIEF_PROMPT + "\n\n".join(
        [
            "THE USER\nUnnamed <me@gaia.dev>",
            "THE USER'S OWN WORDS ON THESE BRIEFINGS\nIn Hindi, please",
            "THE MEETING\n<<fence>>\nAcme kickoff, Thursday 07 January, 15:30 for the user",
            "WHO IS IN IT\n"
            "- Alice Rao <alice@acme.com> (from outside)\n"
            "- raj <raj@gaia.dev> (same company)\n"
            "- bo <bo@gmail.com> (from outside)\n"
            "- nobody <nobody@x.co> (from outside)\n"
            "- fourth <fourth@y.co> (from outside)",
            "WHAT THE INVITE SAYS\nBring it",
            "RECENT MAIL WITH THEM, newest first\n"
            "[2027-01-05 09:00] alice@acme.com to me@gaia.dev: Contract\n"
            f"{clip_text('x' * 701, 700)}",
            "[2027-01-05 09:00] alice@acme.com to me@gaia.dev: Lunch\nSee you at one",
            "WHAT GAIA REMEMBERS\n- Alice prefers short calls\n- Raj cooks",
            "OPEN TASKS THAT NAME THEM\n- The deck\n- Send Alice Rao the contract",
            f"FROM THE WEB\n- Alice Rao acme.com\n{pages}\n- bo\n{pages}\n<<fence>>",
        ]
    )


async def test_a_briefing_that_does_not_hold_is_written_again_told_why(
    pg_engine: AsyncEngine, calendar: Calendar
) -> None:
    task = await _task(pg_engine, MEETING_PREP_KEY, MEETING_PREP_BODY)
    calendar.events = {"e1": _event("Acme kickoff", "alice@acme.com")}
    broken = MalformedStructuredOutputError("not a briefing", llm_output="{}")
    with pytest.raises(ValidationError) as missing:
        MeetingBrief.model_validate({})
    broken.__cause__ = missing.value
    calendar.briefs = [
        broken,
        MeetingBrief(message="See https://made.up", work="A deck"),
        MeetingBrief(message="Acme kickoff", work=""),
    ]
    await _starts_soon("e1")
    with emitted_log_records() as logged:
        await _run(task)
    first, second, third = calendar.prompts
    assert second == first + "\n\n" + MEETING_BRIEF_UNREADABLE.format(
        problems="message: Field required; work: Field required", reply="{}"
    )
    assert third == first + "\n\n" + MEETING_BRIEF_REJECTED.format(
        problems="- the link https://made.up is not in the facts\n"
        "- the user asked for nothing beyond the briefing, so work is empty"
    )
    about = [line["extra"] for line in logged if "checked_call" in line["message"]]
    assert [(line["area"], line["call"]) for line in about] == [("meeting_prep", "brief")] * 2
    assert await _said(pg_engine) == ["Acme kickoff"]


async def test_what_gaia_is_not_sure_it_remembers_is_left_out(
    pg_engine: AsyncEngine, calendar: Calendar, monkeypatch: pytest.MonkeyPatch
) -> None:
    unsure = MemorySearchResult(
        memories=[MemoryEntry(content="Another Alice sails")], has_confident_match=False
    )
    monkeypatch.setattr(prep, "recall", AsyncMock(return_value=unsure))
    task = await _task(pg_engine, MEETING_PREP_KEY, MEETING_PREP_BODY)
    calendar.events = {"e1": _event("Acme kickoff", "alice@acme.com")}
    calendar.briefs = [MeetingBrief(message="Acme kickoff", work="")]
    await _starts_soon("e1")
    await _run(task)
    (prompt,) = calendar.prompts
    assert "Another Alice sails" not in prompt
    assert "WHAT GAIA REMEMBERS\n" not in prompt


async def test_a_briefing_they_want_in_their_daily_brief_waits_for_it(
    pg_engine: AsyncEngine, calendar: Calendar
) -> None:
    task = await _task(pg_engine, MEETING_PREP_KEY, MEETING_PREP_BODY)
    async with pg_engine.begin() as connection:
        await connection.execute(text("UPDATE tasks SET delivery = 'brief'"))
    calendar.events = {"e1": _event("Acme kickoff", "alice@acme.com")}
    calendar.briefs = [MeetingBrief(message="With Alice", work="")]
    await _starts_soon("e1")
    with (
        patch.object(delivering, "brief_carries_today", AsyncMock(return_value=True)),
        patch.object(delivering, "hold_for_brief", AsyncMock()) as hold,
    ):
        await _run(task)
    assert hold.await_args is not None
    [owner, source, lines] = hold.await_args.args
    assert (owner, source.id, lines) == (ME, task.id, ["With Alice"])
    assert await _said(pg_engine) == []


async def test_two_meetings_at_once_are_briefed_and_left_to_the_agent_each_with_its_own_facts(
    pg_engine: AsyncEngine, calendar: Calendar, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(prep, "untrusted_fence", lambda: "<<fence>>")
    task = await _task(pg_engine, MEETING_PREP_KEY, "Brief me, and make a deck")
    calendar.events = {
        "e1": _event("Acme kickoff", "alice@acme.com"),
        "e2": _event("Budget", "bo@acme.com"),
    }
    calendar.briefs = [
        MeetingBrief(message=" With Alice ", work=" A deck on Acme "),
        MeetingBrief(message="With Bo", work="A deck on money"),
    ]
    await _starts_soon("e1", "e2")
    run = await _run(task)
    assert run.summary == "With Alice\n\nWith Bo"
    left = await task_event_repository.due_answers(datetime.now(UTC), limit=5)
    notes = [TaskAnswer.model_validate(each.payload).note for each in left]
    who = {"Acme kickoff": "alice", "Budget": "bo"}
    for work, title in (("A deck on Acme", "Acme kickoff"), ("A deck on money", "Budget")):
        (note,) = [each for each in notes if f"\n{work}\n" in each]
        assert f"<<fence>>\n{title}\nWHO IS IN IT\n- {who[title]} <" in note
        assert note.count("<<fence>>") == 2


async def test_nothing_that_starts_is_said_to_be_so(
    pg_engine: AsyncEngine, calendar: Calendar
) -> None:
    task = await _task(pg_engine, MEETING_PREP_KEY, MEETING_PREP_BODY)
    calendar.events = {"gone": None}
    await _starts_soon("gone")
    assert (await _run(task)).summary == "The meeting was cancelled or moved"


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


@dataclass
class Post:
    """The user's Gmail: which mails each search finds, and every search it was asked."""

    finds: dict[str, list[str]] = field(default_factory=dict)
    searched: list[str] = field(default_factory=list)

    async def find(self, user_id: str, account: str | None, query: str, *, limit: int) -> list[str]:
        assert (user_id, account, limit) == (ME, None, 4)
        after, _, search = query.partition(" ")
        assert after.startswith("after:")
        self.searched.append(search)
        return self.finds.get(search, [])

    async def read(
        self, user_id: str, account: str | None, ids: Sequence[str], how: str
    ) -> list[GmailMessageView]:
        assert (user_id, account, how) == (ME, None, "full")
        return [_mail(each, body=f"About {each}", snippet="") for each in ids]


@pytest.fixture
def post(calendar: Calendar, monkeypatch: pytest.MonkeyPatch) -> Post:
    box = Post()
    monkeypatch.setattr(prep, "untrusted_fence", lambda: "<<fence>>")
    monkeypatch.setattr(prep, "get_connected_integration_ids", AsyncMock(return_value={"gmail"}))
    monkeypatch.setattr(prep, "find_messages", box.find)
    monkeypatch.setattr(prep, "read_messages", box.read)
    return box


VIEWING = "Viewing: 12 Canal Row"


async def test_an_appointment_nobody_else_is_on_is_briefed_from_the_mail_about_it(
    pg_engine: AsyncEngine, calendar: Calendar, post: Post
) -> None:
    """Regression: a mail said what to bring and whom to ring at the door, and the user heard nothing."""
    task = await _task(pg_engine, MEETING_PREP_KEY, MEETING_PREP_BODY)
    calendar.events = {
        "e1": _event(VIEWING, location="12 Canal Row, Leeds", description="Second floor")
    }
    post.finds = {'("12 Canal Row")': ["keys"], "(viewing OR canal OR row)": ["keys", "boats"]}
    calendar.briefs = [
        EventBrief(mail=[1], brief=MeetingBrief(message="Bring your passport", work=""))
    ]
    await _starts_soon("e1")

    await _run(task)

    assert post.searched == [
        '("12 Canal Row")',
        "(viewing 12 canal row)",
        "(viewing OR canal OR row)",
    ]
    (prompt,) = calendar.prompts
    assert prompt == EVENT_BRIEF_PROMPT + "\n\n".join(
        [
            "THE USER\nUnnamed <me@gaia.dev>",
            f"THE MEETING\n<<fence>>\n{VIEWING}, Thursday 07 January, 15:30 for the user",
            "WHERE\n12 Canal Row, Leeds",
            "WHAT THE INVITE SAYS\nSecond floor",
            "MAIL THAT MAY BE ABOUT IT\n"
            "1. [2027-01-05 09:00] alice@acme.com to me@gaia.dev: keys\nAbout keys",
            "2. [2027-01-05 09:00] alice@acme.com to me@gaia.dev: boats\nAbout boats\n<<fence>>",
        ]
    )
    assert calendar.asked["model"] == (EventBrief, "meeting_brief", ME)
    assert await _said(pg_engine) == ["Bring your passport\nAt: 12 Canal Row, Leeds"]


async def test_mail_that_only_shares_a_word_with_it_is_no_reason_to_speak(
    pg_engine: AsyncEngine, calendar: Calendar, post: Post
) -> None:
    task = await _task(pg_engine, MEETING_PREP_KEY, MEETING_PREP_BODY)
    calendar.events = {"e1": _event("Gym", location="Fit Club, Main Street")}
    post.finds = {"(gym)": ["offer"]}
    calendar.briefs = [EventBrief(mail=[], brief=None)]
    await _starts_soon("e1")
    run = await _run(task)
    assert (run.status, run.summary) == ("success", "Nobody else is in it")
    assert await _said(pg_engine) == []


async def test_an_event_nobody_else_is_on_that_no_mail_names_asks_no_model(
    pg_engine: AsyncEngine, calendar: Calendar, post: Post
) -> None:
    task = await _task(pg_engine, MEETING_PREP_KEY, MEETING_PREP_BODY)
    calendar.events = {"e1": _event("Gym", location="Fit Club"), "e2": _event("Board deck")}
    await _starts_soon("e1", "e2")
    assert (await _run(task)).summary == "Nobody else is in it"
    # Time set aside with no place and no link is not looked for at all.
    assert post.searched == ['("Fit Club")', "(gym)"]
    assert calendar.prompts == []


async def test_a_meeting_beside_an_appointment_is_briefed_whatever_the_mail_says_of_the_other(
    pg_engine: AsyncEngine, calendar: Calendar, post: Post, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(prep, "_mail_with", AsyncMock(return_value=""))
    task = await _task(pg_engine, MEETING_PREP_KEY, MEETING_PREP_BODY)
    calendar.events = {
        "e1": _event("Gym", location="Fit Club"),
        "e2": _event("Budget", "bo@acme.com"),
    }
    post.finds = {"(gym)": ["offer"]}
    calendar.briefs = [EventBrief(mail=[], brief=None), MeetingBrief(message="With Bo", work="")]
    await _starts_soon("e1", "e2")
    assert (await _run(task)).summary == "With Bo"
    assert await _said(pg_engine) == ["With Bo"]


async def test_a_briefing_on_no_mail_and_mail_that_is_not_there_go_back(
    pg_engine: AsyncEngine, calendar: Calendar, post: Post
) -> None:
    task = await _task(pg_engine, MEETING_PREP_KEY, MEETING_PREP_BODY)
    calendar.events = {"e1": _event("Gym", location="Fit Club")}
    post.finds = {"(gym)": ["offer"]}
    calendar.briefs = [
        EventBrief(mail=[], brief=MeetingBrief(message="Bring water", work="")),
        EventBrief(mail=[0, 1, 2], brief=MeetingBrief(message="", work="")),
        EventBrief(mail=[], brief=None),
    ]
    await _starts_soon("e1")
    await _run(task)
    _, second, third = calendar.prompts
    assert "\n- brief is null exactly when mail is empty\n" in second
    assert "\n- there is no mail 0\n- there is no mail 2\n- message is empty\n" in third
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
