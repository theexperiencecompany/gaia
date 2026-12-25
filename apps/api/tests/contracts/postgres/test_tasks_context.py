"""What GAIA is told of its open tasks at the start of a turn, read from real Postgres."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeIntegration, MakeUser
from tests.helpers import connect_postgres_app
import time_machine

from app.agents.context.fetchers import build_bound_task_banner, build_open_tasks_block
from app.agents.context.section_context import SectionContext
from app.agents.context.tiers import AgentTier
from app.agents.prompts.task_run_prompts import TASK_REARM_BRIEF, WAKE_REASON_TEXT
from app.constants.task_work import WaitingOn, WakeReason
from app.constants.tasks import (
    TaskAssignee,
    TaskDocumentKind,
    TaskFlag,
    TriggerKind,
    TriggerSetter,
    TriggerStatus,
)
from app.db.repositories.task_runs import task_run_repository
from app.db.repositories.tasks import task_repository
from app.models.agent_config import AgentConfigurableView
from app.models.task_models import (
    TaskDocument,
    TaskEventDocument,
    TaskExtras,
    TaskTriggerDocument,
)
from app.schemas.tasks import TaskCreateRequest, TaskUpdateRequest
from app.services.question_service import ask_question
from app.services.tasks import talking, writing
from app.services.tasks.engine import prompt
from app.services.tasks.engine.finishing import begin
from app.services.tasks.engine.starting import run_now, start_due
from app.services.tasks.making import make_task

ME = "6812f0b3c9a14e2b7d5a9b01"
SOMEONE_ELSE = "6812f0b3c9a14e2b7d5a9b02"


@pytest.fixture(autouse=True)
async def _people(pg_engine: AsyncEngine, make_user: MakeUser) -> None:
    await make_user(ME)
    await make_user(SOMEONE_ELSE)


async def _gaias(title: str, **fields: object) -> TaskDocument:
    request = {"title": title, "assignee": TaskAssignee.GAIA, **fields}
    return await make_task(ME, TaskCreateRequest.model_validate(request), "UTC")


async def _told(about: str | None = None, user_id: str = ME) -> str:
    return await build_open_tasks_block(
        SectionContext(tier=AgentTier.COMMS, user_id=user_id, active_task_id=about)
    )


async def test_every_open_task_of_gaias_is_named_with_where_it_stands() -> None:
    await _gaias("Chase the rent", triggers=[{"kind": "schedule", "cron": "0 9 * * 1"}])
    invoices = await _gaias("Sort the invoices")
    await writing.update_task(ME, invoices.id, TaskUpdateRequest(is_paused=True), "UTC")
    await make_task(ME, TaskCreateRequest(title="Buy milk"), "UTC")
    told = await _told()
    assert "Chase the rent" in told
    assert "paused" in next(line for line in told.splitlines() if "Sort the invoices" in line)
    # The user's own to-dos are theirs; GAIA asks for them when it needs them.
    assert "Buy milk" not in told
    assert await _told(user_id=SOMEONE_ELSE) == ""


async def test_the_task_a_chat_is_about_comes_first_and_only_once() -> None:
    about = await _gaias("The one we talk about")
    other = await _gaias("Made later")
    assert (await _told(about.id)).splitlines()[1:] == [
        '  THIS ONE: "The one we talk about" | on_demand' + _named(about, "the-one-we-talk-about"),
        '  "Made later" | on_demand' + _named(other, "made-later"),
    ]
    # Another user's chat about it is told nothing of it.
    assert await _told(about.id, user_id=SOMEONE_ELSE) == ""


def _named(task: TaskDocument, slug: str) -> str:
    return f" | id: {task.id} | files: /workspace/gaia-tasks/{slug}-{task.id[-8:]}/"


async def test_a_task_says_what_starts_it_and_when_on_the_users_clock(
    pg_engine: AsyncEngine, make_integration: MakeIntegration
) -> None:
    await make_integration("gmail")
    await connect_postgres_app(pg_engine, ME, "gmail")
    async with pg_engine.begin() as connection:
        await connection.execute(text("UPDATE users SET timezone = 'Asia/Kolkata'"))
    at = (datetime.now(UTC) + timedelta(days=2)).replace(microsecond=0)
    clock = f"{at + timedelta(hours=5, minutes=30):%a %d %b %H:%M}"
    first, new_mail, hook = (
        {"kind": "at", "run_at": at.isoformat()},
        {"kind": "event", "trigger_name": "gmail_new_message"},
        {"kind": "webhook"},
    )
    for title, triggers, says in (
        ("One time", [first], f"scheduled, next {clock}"),
        ("Events", [hook, new_mail], "starts on gmail_new_message, webhook"),
        ("Both", [new_mail, first], f"starts on gmail_new_message, next {clock}"),
    ):
        task = await _gaias(title, triggers=triggers)
        assert await _line_of(task) == f'  "{title}" | {says}'


async def test_a_start_whose_time_has_come_is_no_longer_the_next_one() -> None:
    at = datetime.now(UTC).replace(microsecond=0) + timedelta(days=2)
    task = await _gaias("One time", triggers=[{"kind": "at", "run_at": at.isoformat()}])

    with time_machine.travel(at, tick=False):
        assert await _line_of(task) == '  "One time" | scheduled'


async def _line_of(task: TaskDocument) -> str:
    """Return a task's line without its id and folder."""
    lines = (await _told()).splitlines()
    return next(line for line in lines if task.id in line).partition(" | id: ")[0]


async def test_a_task_says_what_holds_it_up() -> None:
    soon = datetime.now(UTC) + timedelta(minutes=1)
    asks = await _gaias("Asks", due={"on": "2027-01-04"})
    await ask_question(
        AgentConfigurableView(
            execution_mode="background",
            task_run_id="run",
            active_task_id=asks.id,
            conversation_id=await talking.open_chat(ME, asks.id),
            user_id=ME,
        ),
        ME,
        "Window or aisle?",
        about="the seat",
        choices=("Window", "Aisle"),
    )
    assert (
        await _line_of(asks)
        == '  "Asks" | waits for the user\'s answer to your question | due 2027-01-04'
    )
    runs = await _gaias("Runs", triggers=[{"kind": "at", "run_at": soon.isoformat()}])
    assert await start_due(soon) == 1
    (run,) = await task_run_repository.page(ME, runs.id, limit=5, before=None)
    assert await begin(run.id, soon) is not None
    assert await _line_of(runs) == '  "Runs" | running now'
    off = await _gaias("Off")
    await writing.update_task(ME, off.id, TaskUpdateRequest(is_paused=True), "UTC")
    assert await _line_of(off) == '  "Off" | paused'


async def test_what_gaia_read_of_a_mail_thread_is_on_its_tasks_line() -> None:
    thread = await make_task(
        ME,
        TaskCreateRequest(title="Flat viewing", assignee=TaskAssignee.GAIA),
        "UTC",
        TaskExtras(flags=[TaskFlag.ACTION_NEEDED, TaskFlag.NEEDS_REPLY]),
    )
    assert await _line_of(thread) == '  "Flat viewing" | on_demand | action_needed, needs_reply'


async def test_a_finished_task_is_told_no_more() -> None:
    task = await _gaias("Chase the rent")
    assert "Chase the rent" in await _told()
    await writing.update_task(ME, task.id, TaskUpdateRequest(is_done=True), "UTC")
    assert await _told() == ""


async def test_a_subtask_counts_on_its_parent_instead_of_taking_a_line() -> None:
    parent = await _gaias("Plan the trip")
    await _gaias("Find a hotel", parent_id=parent.id)
    told = await _told()
    assert "Find a hotel" not in told
    assert "0 of 1" in told


async def test_a_run_reads_its_canvas_and_a_task_without_one_is_told_of_none() -> None:
    task = await _gaias("Chase the rent")
    run = await run_now(ME, task.id, datetime.now(UTC))
    bare = await prompt.brief_run(task, run, [])
    await task_repository.write_note(task.id, TaskDocumentKind.CANVAS, "# Rent\nOwed since May")

    told = await prompt.brief_run(task, run, [])

    canvas = "Canvas (canvas.md):\n# Rent\nOwed since May\n\n"
    assert canvas in told
    assert told.replace(canvas, "") == bare


@pytest.mark.parametrize("is_heard", [False, True])
async def test_a_run_of_a_task_done_once_is_told_last_why_it_was_woken(is_heard: bool) -> None:
    task = await _gaias("Chase the rent")
    task.waiting_on = WaitingOn.SUBTASKS
    run = await run_now(ME, task.id, datetime.now(UTC))
    once = TaskTriggerDocument(
        id="once",
        user_id=ME,
        task_id=task.id,
        kind=TriggerKind.AT,
        set_by=TriggerSetter.USER,
        run_at=datetime.now(UTC),
        status=TriggerStatus.ENDED,
    )
    heard = TaskEventDocument(
        id="e", user_id=ME, task_id=task.id, trigger_id="once", event_key="k", payload={}
    )

    with patch.object(prompt, "task_trigger_repository") as triggers:
        triggers.for_tasks = AsyncMock(return_value={task.id: [once]})
        told = await prompt.brief_run(task, run, [heard] if is_heard else [])

    why = "what it waited for happened." if is_heard else WAKE_REASON_TEXT[WakeReason.SUBTASK_CHECK]
    assert TASK_REARM_BRIEF.format(why=why) in told


async def test_a_run_is_told_its_task_and_where_its_notes_are() -> None:
    task = await make_task(
        ME,
        TaskCreateRequest(title="Chase the rent", assignee=TaskAssignee.GAIA),
        "UTC",
    )
    context = SectionContext(tier=AgentTier.EXECUTOR, user_id=ME, active_task_id=task.id)
    banner = await build_bound_task_banner(context)
    assert "title: Chase the rent\n" in banner
    folder = f"/workspace/gaia-tasks/chase-the-rent-{task.id[-8:]}"
    assert task.id in banner
    assert f"files: {folder}/canvas.md, {folder}/activity.md\n" in banner
    theirs = SectionContext(tier=AgentTier.EXECUTOR, user_id=SOMEONE_ELSE, active_task_id=task.id)
    assert await build_bound_task_banner(theirs) == ""
    unbound = SectionContext(tier=AgentTier.EXECUTOR, user_id=ME)
    assert await build_bound_task_banner(unbound) == ""
