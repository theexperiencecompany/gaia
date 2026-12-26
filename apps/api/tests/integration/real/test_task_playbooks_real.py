"""A repeating task done from its playbook on the real conversation runtime; tools and the write-up are scripted."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

from langchain_core.messages import ToolMessage
import pytest
from sqlalchemy import insert

from app.agents.core.background.executor_queue import build_lock_value
from app.agents.tools.run_record import append_call
from app.constants.cache import EXECUTOR_BUSY_PREFIX, EXECUTOR_BUSY_TTL
from app.db.redis import redis_cache
from app.db.repositories.conversations import conversation_repository
from app.db.repositories.playbooks import playbook_repository
from app.db.repositories.task_triggers import task_trigger_repository
from app.db.tables.tasks import TaskTriggerRow
from app.models.playbook_models import (
    AskSlot,
    PlaybookAskAnswer,
    PlaybookAskFill,
    PlaybookDocument,
    PlaybookRunStatus,
    ToolStep,
)
from app.models.task_models import TaskRunDocument
from app.models.workflow_execution_models import RecordedCall, RunEndReason, RunMode, RunPathReason
from app.schemas.tasks import TaskUpdateRequest
from app.services.conversation.work_log import record_user_stop
from app.services.tasks import writing
from app.services.tasks.engine.arriving import receive
from app.services.tasks.engine.starting import run_now
from app.services.workflow.playbook import runner
from app.services.workflow.playbook.runner import PlaybookNarration
from app.services.workflow.playbook.scripted_model import ScriptedCall
from app.services.workflow.playbook.task_hash import task_hash
from app.workers.tasks import task_run_tasks
from app.workers.tasks.task_run_tasks import execute_task_run
from tests.helpers import last_await
from tests.integration.real import (
    test_conversation_runtime_real as runtime,
    test_task_runs_real as task_runs,
)
from tests.integration.real.test_task_runs_real import Gaia

rig_for = runtime.rig_for
gaia = task_runs.gaia
tool_registry = runtime.tool_registry
pytestmark = [pytest.mark.service, pytest.mark.usefixtures("tool_registry")]

DAILY = {"kind": "schedule", "cron": "0 9 * * *"}
TITLE = "Watch for invoices"


@dataclass
class Tools:
    """The apps a replay calls: each answers as scripted, and says what it was asked."""

    asked: list[tuple[str, dict[str, object]]] = field(default_factory=list)
    broken: set[str] = field(default_factory=set)
    held: asyncio.Event | None = None
    entered: asyncio.Event = field(default_factory=asyncio.Event)
    doubt: str = ""

    async def call(self, call: ScriptedCall, _run: object, _space: object) -> ToolMessage:
        self.asked.append((call.name, dict(call.args)))
        self.entered.set()
        if self.held is not None:
            await self.held.wait()
        if call.name in self.broken:
            return ToolMessage(content="Error: it is down", tool_call_id="c", status="error")
        return ToolMessage(content='{"found": [1, 2]}', tool_call_id="c")

    async def narrate(self, *_: object, **__: object) -> PlaybookNarration:
        return PlaybookNarration(
            result="Two invoices are unpaid",
            outcome="suspect" if self.doubt else "ok",
            reason=self.doubt,
        )


@pytest.fixture
def tools() -> Iterator[Tools]:
    here = Tools()
    with (
        patch.object(runner, "_replay_call", here.call),
        patch.object(runner, "tool_space_denial", MagicMock(return_value=None)),
        patch.object(runner, "ainvoke_structured", here.narrate),
    ):
        yield here


async def _freeze(gaia: Gaia, task: str, *steps: ToolStep, title: str = TITLE) -> None:
    now = datetime.now(UTC)
    await playbook_repository.upsert_for_task(
        PlaybookDocument(
            task_id=task,
            user_id=gaia.rig.user_id,
            task_hash=task_hash(title, None),
            description="Find the invoices",
            steps=list(steps)
            or [
                ToolStep(id="fetch", tool="GMAIL_FETCH_EMAILS", args={}),
                ToolStep(id="note", tool="NOTION_ADD_PAGE", args={}),
            ],
            created_at=now,
            updated_at=now,
        )
    )


async def _playbook(gaia: Gaia, task: str) -> PlaybookDocument | None:
    return await playbook_repository.get_for_task(task, gaia.rig.user_id)


async def _run_that_calls(gaia: Gaia, task: str, *tools_called: str) -> TaskRunDocument:
    """Carry out a run whose agent makes these calls."""
    run = await run_now(gaia.rig.user_id, task, datetime.now(UTC))
    for name in tools_called:
        await append_call(run.id, RecordedCall(tool_name=name, result_digest='{"ok": 1}'))
    await execute_task_run({}, run.id)
    await gaia.rig.settle()
    return await gaia.stored(run.id)


async def test_only_the_agents_good_runs_of_a_repeating_task_are_looked_at_for_a_playbook(
    gaia: Gaia, tools: Tools
) -> None:
    repeats, once = await gaia.make(DAILY), await gaia.make()
    with patch.object(task_run_tasks, "enqueue_learning", AsyncMock()) as learns:
        run = await _run_that_calls(gaia, repeats, "GMAIL_FETCH_EMAILS")
        learns.assert_awaited_once_with(run.id)
        assert run.task_hash == task_hash(TITLE, None)
        # No run is ever told about playbooks.
        assert "playbook" not in gaia.briefs[0]

        await _run_that_calls(gaia, repeats)
        await _run_that_calls(gaia, once, "GMAIL_FETCH_EMAILS")
        await _freeze(gaia, repeats)
        assert (await gaia.run(repeats)).run_mode is RunMode.REPLAY
        assert learns.await_count == 1


async def test_a_run_done_from_its_playbook_tells_the_user_without_waking_the_agent(
    gaia: Gaia, tools: Tools
) -> None:
    task = await gaia.make(DAILY)
    await _freeze(gaia, task)
    run = await gaia.run(task)
    assert gaia.briefs == []
    assert (run.status, run.run_mode, run.summary) == (
        "success",
        RunMode.REPLAY,
        "Two invoices are unpaid",
    )
    assert [call.tool_name for call in run.trace] == ["GMAIL_FETCH_EMAILS", "NOTION_ADD_PAGE"]
    gaia.sent.assert_awaited_once()
    assert last_await(gaia.sent).args[0].message == "Two invoices are unpaid"
    kept = await _playbook(gaia, task)
    assert kept is not None
    assert kept.last_run_status is PlaybookRunStatus.SUCCESS


async def test_an_edited_task_forgets_its_playbook_and_is_done_afresh(
    gaia: Gaia, tools: Tools
) -> None:
    task = await gaia.make(DAILY)
    await _freeze(gaia, task)
    await writing.update_task(
        gaia.rig.user_id, task, TaskUpdateRequest(body="Only from Acme"), "Asia/Kolkata"
    )
    run = await gaia.run(task)
    assert tools.asked == []
    assert run.playbook_reason is RunPathReason.STALE_WORKFLOW_HASH
    assert len(gaia.briefs) == 1
    assert await _playbook(gaia, task) is None


async def test_a_step_that_breaks_hands_over_with_what_was_already_done(
    gaia: Gaia, tools: Tools
) -> None:
    task = await gaia.make(DAILY)
    await _freeze(gaia, task)
    tools.broken = {"NOTION_ADD_PAGE"}
    run = await gaia.run(task)
    [brief] = gaia.briefs
    assert "ALREADY RAN" in brief
    assert "GMAIL_FETCH_EMAILS" in brief
    assert (run.status, run.run_mode) == ("success", RunMode.REPLAY_FALLBACK)
    assert run.trace[0].tool_name == "GMAIL_FETCH_EMAILS"
    gaia.sent.assert_awaited_once()
    kept = await _playbook(gaia, task)
    assert kept is not None
    assert (kept.last_run_status, kept.breaks) == (PlaybookRunStatus.FAILED, 1)


async def test_a_result_the_write_up_doubts_is_never_sent_as_it_is(
    gaia: Gaia, tools: Tools
) -> None:
    task = await gaia.make(DAILY)
    await _freeze(gaia, task)
    tools.doubt = "Only one page was read"
    run = await gaia.run(task)
    assert run.playbook_reason is RunPathReason.REPLAY_SUSPECT
    assert "Only one page was read" in gaia.briefs[0]
    gaia.sent.assert_awaited_once()
    assert last_await(gaia.sent).args[0].message != "Two invoices are unpaid"


async def test_a_broken_playbook_waits_for_another_and_the_third_to_break_is_the_last(
    gaia: Gaia, tools: Tools
) -> None:
    task = await gaia.make(DAILY)
    tools.broken = {"NOTION_ADD_PAGE"}
    for breaks in (1, 2):
        await _freeze(gaia, task)
        assert (await gaia.run(task)).run_mode is RunMode.REPLAY_FALLBACK
        kept = await _playbook(gaia, task)
        assert kept is not None and kept.breaks == breaks
        # It is not tried again: the agent does the runs until there is another.
        tools.asked.clear()
        run = await gaia.run(task)
        assert (run.run_mode, run.playbook_reason) == (
            RunMode.AGENT,
            RunPathReason.PLAYBOOK_BROKEN,
        )
        assert tools.asked == []
        assert await _playbook(gaia, task) == kept
    await _freeze(gaia, task)
    await gaia.run(task)
    assert await _playbook(gaia, task) is None


async def test_a_question_nothing_settles_costs_the_playbook_nothing(
    gaia: Gaia, tools: Tools
) -> None:
    task = await gaia.make(DAILY)
    look = ToolStep(id="fetch", tool="GMAIL_FETCH_EMAILS", args={})
    asked = AskSlot.model_validate({"$ask": "Is one of them overdue?"})
    await _freeze(gaia, task, look, ToolStep(id="note", tool="NOTION_ADD_PAGE", when=asked))
    before = await _playbook(gaia, task)
    unsure = PlaybookAskFill(asks=[PlaybookAskAnswer(name="note.$when", text="unsure")])
    with patch.object(runner, "ainvoke_structured", AsyncMock(return_value=unsure)):
        run = await gaia.run(task)
    assert (run.run_mode, run.status) == (RunMode.REPLAY_FALLBACK, "success")
    assert [name for name, _ in tools.asked] == ["GMAIL_FETCH_EMAILS"]
    assert "Is one of them overdue?" in gaia.briefs[0]
    assert await _playbook(gaia, task) == before


async def test_stopping_a_replay_ends_the_run_and_nothing_is_sent_or_tried_again(
    gaia: Gaia, tools: Tools
) -> None:
    task = await gaia.make(DAILY)
    await _freeze(gaia, task)
    tools.held = asyncio.Event()
    running = asyncio.create_task(gaia.run(task))
    await asyncio.wait_for(tools.entered.wait(), 10)
    chat = await conversation_repository.find_task_conversation_id(gaia.rig.user_id, task)
    assert chat is not None
    await record_user_stop(chat, gaia.rig.user_id, "stop-it")
    tools.held.set()
    run = await asyncio.wait_for(running, 30)
    assert (run.status, run.end_reason, run.retry_at) == (
        "stopped",
        RunEndReason.STOPPED_BY_USER,
        None,
    )
    assert [name for name, _ in tools.asked] == ["GMAIL_FETCH_EMAILS"]
    assert gaia.briefs == []
    gaia.sent.assert_not_awaited()


async def test_a_replay_waits_its_turn_while_the_user_talks_in_the_tasks_chat(
    gaia: Gaia, tools: Tools
) -> None:
    task = await gaia.make(DAILY)
    await gaia.run(task)
    await _freeze(gaia, task)
    chat = await conversation_repository.find_task_conversation_id(gaia.rig.user_id, task)
    await redis_cache.client.set(
        f"{EXECUTOR_BUSY_PREFIX}{chat}", build_lock_value("someone", "else"), ex=EXECUTOR_BUSY_TTL
    )
    run = await gaia.run(task)
    assert (run.status, run.end_reason) == ("skipped", RunEndReason.OVERLAPPED)
    assert tools.asked == []


async def _hears(gaia: Gaia, task: str, *subjects: str) -> None:
    """Have the task's listener hold what came in, waiting for its next run."""
    async with gaia.db.begin() as connection:
        await connection.execute(
            insert(TaskTriggerRow).values(
                id="mail",
                task_id=task,
                user_id=gaia.rig.user_id,
                kind="event",
                set_by="user",
                trigger_name="gmail_new_message",
                integration_id="gmail",
            )
        )
    trigger = await task_trigger_repository.get("mail", user_id=gaia.rig.user_id)
    assert trigger is not None
    for subject in subjects:
        await receive(trigger, subject, {"subject": subject}, datetime.now(UTC))


async def test_a_step_reads_the_event_that_started_the_run(gaia: Gaia, tools: Tools) -> None:
    task = await gaia.make()
    await _hears(gaia, task, "Acme invoice")
    await _freeze(
        gaia,
        task,
        ToolStep(
            id="find", tool="GMAIL_FETCH_EMAILS", args={"query": "$trigger.trigger_data.subject"}
        ),
    )
    run = await gaia.run(task)
    assert run.run_mode is RunMode.REPLAY
    assert tools.asked == [("GMAIL_FETCH_EMAILS", {"query": "Acme invoice"})]


async def test_several_events_at_once_are_read_by_the_agent(gaia: Gaia, tools: Tools) -> None:
    task = await gaia.make()
    await _hears(gaia, task, "Acme invoice", "Globex invoice")
    await _freeze(gaia, task)
    run = await gaia.run(task)
    assert run.playbook_reason is RunPathReason.SEVERAL_EVENTS
    assert tools.asked == []
    assert "Globex invoice" in gaia.briefs[0]
    assert await _playbook(gaia, task) is not None
