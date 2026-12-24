"""How a run leaves its task: one record, written into the notes and the next step as the run closes."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

from langchain_core.runnables import RunnableConfig
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.contracts.postgres.task_world import DAY, HOUR, ME, OK, World

from app.agents.prompts.task_run_prompts import (
    TASK_REARM_BRIEF,
    TASK_STAYS_BRIEF,
    TASK_WAKES_AGAIN_BRIEF,
)
from app.agents.tools import task_tools
from app.agents.tools.task_tools import complete_task, update_task
from app.constants.task_work import STANDING_RULES_MAX_CHARS, WaitingOn
from app.constants.tasks import TaskDocumentKind
from app.db.repositories.task_triggers import task_trigger_repository
from app.db.repositories.tasks import task_repository
from app.models.task_models import RunResult, TaskDocument
from app.models.task_record_models import RunRecord
from app.services.canvas_markdown import section_body
from app.services.tasks.engine.prompt import how_to_end
from app.services.tasks.notes import note_of

AT_NINE = {"kind": "at", "run_at": "2027-01-04T09:00:00+00:00"}
EVERY_DAY = {"kind": "schedule", "cron": "0 9 * * *"}
NINE = datetime(2027, 1, 4, 9, 0, tzinfo=UTC)
CHAT = RunnableConfig(configurable={"user_id": ME})
ALONE = RunnableConfig(configurable={"user_id": ME, "execution_mode": "background"})


@pytest.fixture(autouse=True)
def cards() -> Iterator[None]:
    with patch.object(task_tools, "current_stream_writer", lambda: lambda _card: None):
        yield


@pytest.fixture
async def world(pg_engine: AsyncEngine, make_user: MakeUser) -> World:
    await make_user(ME)
    here = World(pg_engine, datetime(2027, 1, 4, 0, 30, tzinfo=UTC))
    await here.move_to("UTC")
    return here


async def _ran(world: World, task_id: str, **said: object) -> None:
    """Let the task's next run start, and end it with a record."""
    moment = await world._next_moment()
    assert moment is not None
    world.now = max(moment, world.now)
    await world.tick()
    record = RunRecord.model_validate({"log": "Looked", "now_true": "Still open.", **said})
    await world.play(task_id, OK.model_copy(update={"record": record}))


async def _task(task_id: str) -> TaskDocument:
    task = await task_repository.get(task_id, user_id=ME)
    assert task is not None
    return task


async def _section(task_id: str, name: str) -> str | None:
    note = await note_of(task_id, TaskDocumentKind.CANVAS)
    return section_body(note.body if note else None, name)


async def _log(task_id: str) -> str:
    note = await note_of(task_id, TaskDocumentKind.ACTIVITY)
    return note.body if note else ""


async def test_a_record_is_what_the_next_run_reads(world: World) -> None:
    task_id = await world.make(EVERY_DAY)
    await _ran(
        world,
        task_id,
        log="Wrote to\nRahul",
        now_true="Rahul has the contract.",
        details={"thread id": "18f3", "draft": "r-1"},
        learned="Rahul answers at night",
    )
    world.now += DAY
    await _ran(world, task_id, now_true="Rahul signed.", details={"draft": ""})

    assert await _section(task_id, "Current State") == "Rahul signed."
    assert await _section(task_id, "Key Details") == "- thread id: 18f3"
    assert await _section(task_id, "Learnings") == "- Rahul answers at night"
    assert (await _log(task_id)).splitlines() == [
        "- 2027-01-04T09:00:00+00:00 Wrote to Rahul",
        "- 2027-01-05T09:00:00+00:00 Looked",
    ]


async def test_done_finishes_the_task_as_gaia(world: World) -> None:
    task_id = await world.make(AT_NINE)
    await _ran(world, task_id, done="The lease is signed")
    task = await _task(task_id)
    assert (task.completed_at, task.completed_by) == (NINE, "gaia")
    assert await _section(task_id, "Current State") == "Still open."


@pytest.mark.parametrize(
    ("check_again", "at"),
    [
        ("3d", NINE + 3 * DAY),
        ("2027-01-06T10:00:00", datetime(2027, 1, 6, 10, tzinfo=UTC)),
        ("8w", NINE + timedelta(days=14)),
        ("2027-01-01T10:00:00+00:00", NINE),
    ],
    ids=["a wait", "a time on the user's clock", "further than GAIA may look away", "in the past"],
)
async def test_a_next_look_is_planned_in_the_same_breath(
    world: World, check_again: str, at: datetime
) -> None:
    task_id = await world.make(AT_NINE)
    await _ran(
        world, task_id, check_again=check_again, waits_on="event", waiting_for="Rahul to sign"
    )
    task = await _task(task_id)
    assert (task.completed_at, task.waiting_on, task.waiting_for) == (
        None,
        WaitingOn.EVENT,
        "Rahul to sign",
    )
    planned = (await task_trigger_repository.for_tasks(ME, [task_id]))[task_id]
    assert [trigger.next_fire_at for trigger in planned if trigger.next_fire_at] == [at]


async def test_a_task_switched_off_during_its_run_keeps_the_record_and_stays_off(
    world: World,
) -> None:
    task_id = await world.make(AT_NINE)
    world.now = NINE
    await world.tick()
    await world.change(task_id, is_paused=True)
    record = RunRecord(log="Looked", now_true="Half done.", check_again="1h")
    await world.play(task_id, OK.model_copy(update={"record": record}))
    assert await _section(task_id, "Current State") == "Half done."
    await world.live_through(DAY)
    assert await world.ran_at(task_id) == [NINE]


async def test_a_task_finished_during_its_run_still_keeps_what_the_run_says(world: World) -> None:
    task_id = await world.make(AT_NINE)
    world.now = NINE
    await world.tick()
    await world.change(task_id, is_done=True)
    record = RunRecord(log="Looked", now_true="All done.", check_again="1h")
    await world.play(task_id, OK.model_copy(update={"record": record}))
    assert await _section(task_id, "Current State") == "All done."
    await world.live_through(DAY)
    assert await world.ran_at(task_id) == [NINE]


async def test_a_run_cut_short_of_its_record_is_looked_at_again_tomorrow(world: World) -> None:
    task_id = await world.make(AT_NINE)
    world.now = NINE
    await world.tick()
    await world.play(task_id, RunResult(status="success", summary="Ran out of time"))
    task = await _task(task_id)
    assert task.waiting_on is WaitingOn.UNPLANNED
    await world.live_through(DAY + 2 * HOUR)
    assert len(await world.ran_at(task_id)) == 2


async def test_each_kind_of_task_is_told_how_it_may_end(world: World) -> None:
    async def told(task_id: str) -> str:
        triggers = (await task_trigger_repository.for_tasks(ME, [task_id])).get(task_id, [])
        return how_to_end(await _task(task_id), triggers, [])

    once = await world.make(AT_NINE)
    repeats = await world.make(EVERY_DAY)
    asked_for = await world.make()
    listens = await world.make(AT_NINE)
    await world.listen(listens, set_by="gaia")

    assert (await told(once)).startswith(TASK_REARM_BRIEF.split("{why}")[0])
    assert await told(repeats) == TASK_STAYS_BRIEF
    assert await told(asked_for) == TASK_STAYS_BRIEF
    assert await told(listens) == TASK_WAKES_AGAIN_BRIEF


async def test_a_chat_keeps_a_record_and_the_users_rule(world: World) -> None:
    task_id = await world.make(EVERY_DAY)
    said = await update_task.ainvoke(
        {
            "task_id": task_id,
            "add_rule": "skip newsletters",
            "record": {"log": "They moved the deadline", "details": {"deadline": "Friday"}},
        },
        CHAT,
    )
    assert said["result"] == "Saved."
    rules = await _section(task_id, "Standing rules")
    assert rules is not None and rules.endswith(": skip newsletters") and rules.startswith("- 20")
    assert await _section(task_id, "Key Details") == "- deadline: Friday"
    assert (await _log(task_id)).endswith("They moved the deadline")

    await update_task.ainvoke(
        {"task_id": task_id, "drop_rule": "Newsletters", "add_rule": "show newsletters on Friday"},
        CHAT,
    )
    rules = await _section(task_id, "Standing rules")
    assert rules is not None and rules.endswith(": show newsletters on Friday")
    assert "skip" not in rules


@pytest.mark.parametrize(
    ("asked", "why"),
    [
        ({"drop_rule": "receipts"}, "0 of its Standing rules hold 'receipts'"),
        ({"drop_rule": "mail"}, "2 of its Standing rules hold 'mail'"),
        ({"add_rule": "r" * STANDING_RULES_MAX_CHARS}, "Drop one that this one covers"),
    ],
    ids=["no such rule", "more than one", "no room"],
)
async def test_a_rule_that_cannot_be_changed_changes_nothing(
    world: World, asked: dict[str, str], why: str
) -> None:
    task_id = await world.make(EVERY_DAY)
    for rule in ("no mail at night", "mail in English"):
        await update_task.ainvoke({"task_id": task_id, "add_rule": rule}, CHAT)
    before = await _section(task_id, "Standing rules")
    said = await update_task.ainvoke({"task_id": task_id, "title": "Renamed", **asked}, CHAT)
    assert why in str(said["error"])
    assert await _section(task_id, "Standing rules") == before
    assert (await _task(task_id)).title == "Task"


@pytest.mark.parametrize("asked", [{"add_rule": "retry twice"}, {"drop_rule": "x"}])
async def test_a_run_nobody_is_in_changes_no_rule(world: World, asked: dict[str, str]) -> None:
    task_id = await world.make(EVERY_DAY)
    said = await update_task.ainvoke({"task_id": task_id, **asked}, ALONE)
    assert "nobody is in this run" in str(said["error"])
    assert await _section(task_id, "Standing rules") is None


async def test_a_note_on_the_users_own_task_is_kept_and_changed(world: World) -> None:
    task_id = await world.make(assignee="user")
    for room in ("B14", "C2"):
        said = await update_task.ainvoke(
            {"task_id": task_id, "record": {"log": f"It is in {room}", "details": {"room": room}}},
            CHAT,
        )
        assert said["result"] == "Saved."
    assert await _section(task_id, "Key Details") == "- room: C2"


async def test_the_users_own_task_has_no_standing_rules(world: World) -> None:
    task_id = await world.make(assignee="user")
    said = await update_task.ainvoke({"task_id": task_id, "add_rule": "x"}, CHAT)
    assert "Only a task GAIA does has Standing rules" in str(said["error"])


async def test_finishing_from_a_chat_keeps_what_was_achieved_and_learned(world: World) -> None:
    task_id = await world.make(AT_NINE)
    await complete_task.ainvoke(
        {"task_id": task_id, "outcome": "The lease is signed", "learned": "Priya signs fast"}, CHAT
    )
    assert (await _task(task_id)).completed_at is not None
    assert (await _log(task_id)).endswith("Finished: The lease is signed")
    assert await _section(task_id, "Learnings") == "- Priya signs fast"
