"""The task tools as the model meets them: what it asks for is stored, and what it reads back is plain JSON."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from datetime import UTC, datetime, time, timedelta
import json
from typing import Any
from unittest.mock import patch
from zoneinfo import ZoneInfo

from langchain_core.messages import ToolMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.contracts.postgres.mail_world import Mailbox
from tests.contracts.postgres.task_world import ME, World
from tests.helpers import at, ensure_postgres_conversation

from app.agents.tools import task_tools
from app.agents.tools.task_tools import (
    create_task,
    get_task,
    list_tasks,
    start_task_when,
    update_task,
)
from app.db.repositories.task_triggers import task_trigger_repository
from app.db.repositories.tasks import TaskRepository, task_repository
from app.schemas.tasks import TaskCreateRequest
from app.services.tasks import threads
from app.services.tasks.making import make_task
from app.services.tasks.reading import get_task as get_task_on_page

CHAT = "6812f0b3c9a14e2b7d5a9c01"
SOMEONE_ELSE = "6812f0b3c9a14e2b7d5a9b02"
AS_ME = RunnableConfig(configurable={"user_id": ME, "conversation_id": CHAT})


@pytest.fixture(autouse=True)
def cards() -> Iterator[list[object]]:
    """Catch the cards the tools show in the chat."""
    shown: list[object] = []
    with patch.object(task_tools, "current_stream_writer", lambda: shown.append):
        yield shown


@pytest.fixture
async def world(pg_engine: AsyncEngine, make_user: MakeUser) -> World:
    await make_user(ME)
    await ensure_postgres_conversation(pg_engine, CHAT, ME)
    here = World(pg_engine, datetime(2027, 1, 4, 0, 30, tzinfo=UTC))
    await here.move_to(here.zone)
    return here


async def _says(tool: BaseTool, **asked: object) -> dict[str, object]:
    """Call a tool the way the graph does and read the text the model gets."""
    call = {"type": "tool_call", "id": "c1", "name": tool.name, "args": asked}
    message = await tool.ainvoke(call, AS_ME)
    assert isinstance(message, ToolMessage)
    said = json.loads(str(message.content))
    assert isinstance(said, dict)
    return said


@pytest.mark.usefixtures("world")
async def test_a_list_with_dates_in_it_reads_as_json() -> None:
    await _says(create_task, who="user", title="Renew the passport", due="2027-02-10T09:30")
    listed = await _says(list_tasks)
    [row] = at(listed, "tasks")
    assert (row["title"], row["due_on"], row["due_time"]) == (
        "Renew the passport",
        "2027-02-10",
        "09:30:00",
    )


async def test_a_start_added_to_a_task_is_read_back_with_it(world: World) -> None:
    task = await world.make(title="Water the plants")
    await _says(
        start_task_when,
        task_id=task,
        start={"kind": "schedule", "cron": "0 17 * * L5"},
        asked_by_user=True,
    )
    read = await _says(get_task, task_id=task)
    assert "0 17 * * L5" in json.dumps(read)


@pytest.fixture
def gmail() -> Iterator[Mailbox]:
    box = Mailbox()
    with box.open(), patch.object(threads, "_messages_in", lambda _ref: []):
        yield box


async def test_a_thread_is_followed_with_no_time_to_look_and_with_one(
    world: World, gmail: Mailbox
) -> None:
    now = datetime.now(UTC)
    gmail.receive("t-1", now)
    gmail.send("t-2", now)
    plain = await _says(create_task, who="gaia", title="Priya · plan", email_thread="t-1")
    assert at(plain, "result") == "Created."
    timed = await _says(
        create_task,
        who="gaia",
        title="Rahul · quote",
        email_thread="t-2",
        check_again="3d",
        waits_on="event",
        waiting_for="Rahul to answer",
    )
    first, second = at(plain, "task", "id"), at(timed, "task", "id")
    planned = await task_trigger_repository.for_tasks(ME, [first, second])
    assert first not in planned
    [look] = planned[second]
    assert look.kind.value == "at"
    assert look.next_fire_at is not None
    assert abs(look.next_fire_at - now - timedelta(days=3)) < timedelta(minutes=5)
    assert at(timed, "task", "waiting_for") == "Rahul to answer"
    again = await _says(create_task, who="gaia", title="Priya", email_thread="t-1")
    assert str(at(again, "result")).startswith("Nothing was made: this thread has an open task")
    assert at(again, "task", "id") == first


@pytest.mark.usefixtures("world", "gmail")
async def test_a_task_of_gaias_with_nothing_to_wake_it_is_refused_and_a_blank_thread_too() -> None:
    call = {"type": "tool_call", "id": "c1", "name": create_task.name}
    for asked, why in (
        ({"title": "Chase the rent"}, "A task of yours needs a next step or it is forgotten"),
        ({"title": "Priya", "email_thread": "", "check_again": "3d"}, "Name the thread"),
        (
            {"title": "Priya", "email_thread": "t-1", "email_account": "work"},
            "Error: no Gmail account",
        ),
    ):
        said = await create_task.ainvoke({**call, "args": {"who": "gaia", **asked}}, AS_ME)
        assert json.loads(str(said.content))["error"].startswith(why)


@pytest.mark.usefixtures("world")
async def test_one_thing_that_starts_a_task_of_gaias_is_enough() -> None:
    every_monday = [{"kind": "schedule", "cron": "0 9 * * 1"}]
    for asked in ({"starts": every_monday}, {"only_when_asked": True}):
        made = await _says(create_task, who="gaia", title="Send me my meetings", **asked)
        assert at(made, "result") == "Created."


async def test_a_thread_with_a_deadline_is_kept_to_it_on_the_users_clock(
    world: World, gmail: Mailbox
) -> None:
    gmail.receive("t-1", datetime.now(UTC))
    zone = ZoneInfo(world.zone)
    due = (datetime.now(zone) + timedelta(days=2)).date()
    made = await _says(
        create_task,
        who="gaia",
        title="Card bill",
        email_thread="t-1",
        due=due.isoformat(),
        flags=["action_needed"],
    )
    task = await task_repository.get(str(at(made, "task", "id")), user_id=ME)
    assert task is not None
    assert (task.due_on, task.due_timezone) == (due, world.zone)
    assert task.expires_at == datetime.combine(due + timedelta(days=2), time.min, tzinfo=zone)


async def test_the_same_to_do_twice_is_one_and_another_users_is_not_theirs(
    world: World, make_user: MakeUser
) -> None:
    await make_user(SOMEONE_ELSE)
    milk = TaskCreateRequest(title="Buy milk")
    await make_task(SOMEONE_ELSE, milk, "UTC")
    first = await _says(create_task, who="user", title="Buy milk")
    again = await _says(create_task, who="user", title="buy milk")
    assert at(first, "result") == "Created."
    assert at(again, "result") == "They already have this one; nothing was added."
    assert at(again, "task", "id") == at(first, "task", "id")


async def test_lines_added_in_one_step_are_all_kept(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression for #2668: one step made a call for each line, and only the last one was saved."""
    add = TaskRepository.add_checklist_items

    async def _add_slowly(repository: TaskRepository, *line: Any) -> None:
        # Its transaction is still open when the next one writes, unless that one has to wait.
        await add(repository, *line)
        await asyncio.sleep(0.05)

    monkeypatch.setattr(TaskRepository, "add_checklist_items", _add_slowly)
    task = await world.make(title="Pack for Lisbon")
    lines = ["Passport", "Charger", "Sun cream"]
    await asyncio.gather(*(_says(update_task, task_id=task, add_steps=[line]) for line in lines))
    kept = await task_repository.checklist(task)
    assert sorted(line.title for line in kept) == sorted(lines)


async def test_a_tick_a_removal_and_a_new_line_in_one_step_do_not_undo_each_other(
    world: World,
) -> None:
    task = await world.make(title="Sort the catering", checklist=["Tick me", "Drop me", "Leave me"])
    ids = {line.title: line.id for line in await task_repository.checklist(task)}
    await asyncio.gather(
        _says(update_task, task_id=task, tick_steps=[ids["Tick me"]]),
        _says(update_task, task_id=task, remove_steps=[ids["Drop me"]]),
        _says(update_task, task_id=task, add_steps=["Add me"]),
    )
    kept = {line.title: line.completed for line in await task_repository.checklist(task)}
    assert kept == {"Tick me": True, "Leave me": False, "Add me": False}


async def _notes_of(task_id: object) -> dict[str, str]:
    task = await get_task_on_page(ME, str(task_id))
    return {note.kind.value: note.body for note in task.notes}


@pytest.mark.usefixtures("world")
@pytest.mark.parametrize(
    ("said", "kept"),
    [
        ({"notes": "Room B14-Ost, 40 slides at most"}, "Room B14-Ost, 40 slides at most"),
        ({"done_when": ["The slides are sent"]}, "- The slides are sent"),
        ({"evidence": "Priya says so"}, "Priya says so"),
    ],
)
async def test_what_they_ask_to_keep_with_their_own_to_do_is_kept(
    said: dict[str, object], kept: str
) -> None:
    """Regression: the tool threw it away and answered "Created.", so GAIA said the note was saved."""
    made = await _says(create_task, who="user", title="Thesis defence", **said)
    notes = await _notes_of(at(made, "task", "id"))
    assert kept in notes["canvas"]
    # GAIA can find it again too: what it reads back names the file.
    assert "canvas.md" in json.dumps(await _says(get_task, task_id=at(made, "task", "id")))


@pytest.mark.usefixtures("world")
async def test_a_to_do_of_theirs_with_nothing_to_keep_has_no_notes() -> None:
    made = await _says(create_task, who="user", title="Buy milk")
    assert await _notes_of(at(made, "task", "id")) == {}
