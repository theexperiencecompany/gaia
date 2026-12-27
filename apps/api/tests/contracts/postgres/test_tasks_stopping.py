"""A task the user stops, finishes, takes back or deletes while GAIA is at it: the work ends too."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterator
from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.contracts.postgres.ledger_world import pretend_decisions
from tests.contracts.postgres.task_world import ME, MINUTE, World
from tests.contracts.postgres.test_tasks_approvals import (
    _answer,
    _card,
    _carry_out_what_is_owed,
)
from tests.helpers import present

from app.agents.tools.execute.dispatch import ToolExecutionResult
from app.constants.tasks import TaskState
from app.db.repositories.approval_ledger import approval_ledger_repository
from app.db.repositories.task_events import task_event_repository
from app.db.repositories.task_runs import task_run_repository
from app.models.agent_config import AgentConfigurableView
from app.models.workflow_execution_models import RunEndReason
from app.schemas.tasks import TaskUpdateRequest
from app.services.hil import ledger_decide
from app.services.hil.their_words import ByGaia
from app.services.question_service import ask_question
from app.services.tasks import reading, talking, writing
from app.services.tasks.engine import agent, stopping
from app.services.tasks.engine.finishing import finish
from app.services.tasks.engine.starting import run_now
from shared.py.analytics.catalog.attribution import Trigger
from shared.py.analytics.context import analytics_context, worker_context
from shared.py.approvals import ApprovalOutcome

LetGo = Callable[[World, str], Awaitable[None]]


@pytest.fixture
async def world(pg_engine: AsyncEngine, make_user: MakeUser) -> World:
    await make_user(ME)
    return World(pg_engine, datetime.now(UTC))


@pytest.fixture
def stops() -> Iterator[AsyncMock]:
    """Catch each Stop put in a chat; what one does there is the conversation's own to test."""
    with (
        analytics_context(worker_context(Trigger.INTERACTIVE)),
        pretend_decisions(),
        patch.object(stopping, "record_user_stop", AsyncMock()) as asked,
    ):
        yield asked


async def _at_work(world: World, **fields: object) -> tuple[str, str]:
    """Return a task GAIA is in the middle of, and its chat."""
    task = await world.make(**fields)
    chat = await talking.open_chat(ME, task)
    await run_now(ME, task, world.now)
    return task, chat


async def _pause(world: World, task: str) -> None:
    await world.change(task, is_paused=True)


async def _finish(world: World, task: str) -> None:
    await world.change(task, is_done=True)


async def _take_back(world: World, task: str) -> None:
    await world.change(task, assignee="user")


async def _delete(_: World, task: str) -> None:
    await writing.delete_task(ME, task)


@pytest.mark.parametrize("let_go", [_pause, _finish, _take_back, _delete])
async def test_what_gaia_is_doing_on_a_task_ends_with_it(
    world: World, stops: AsyncMock, let_go: LetGo
) -> None:
    """Regression: 240 emails all went out though the task was paused after 99 of them."""
    task, chat = await _at_work(world)
    run = await world.live(task)
    await let_go(world, task)
    stops.assert_awaited_once_with(chat, ME, f"task:{run.id}")


async def test_a_subtask_gaia_is_doing_ends_with_its_parent(world: World, stops: AsyncMock) -> None:
    for let_go in (_finish, _delete):
        trip = await world.make(title="Plan the trip")
        _, chat = await _at_work(world, title="Find a hotel", parent_id=trip)
        await let_go(world, trip)
        assert stops.await_args is not None
        assert stops.await_args.args[0] == chat


async def test_other_changes_leave_the_work_be(world: World, stops: AsyncMock) -> None:
    task, chat = await _at_work(world)
    await world.change(task, title="Something else", body="Only the red ones")
    idle = await world.make()
    await talking.open_chat(ME, idle)
    await _pause(world, idle)
    # GAIA switching its own task off from inside the work is no Stop of that work.
    await writing.update_task(
        ME, task, TaskUpdateRequest(is_paused=True), "UTC", by_gaia=ByGaia(chat)
    )
    stops.assert_not_awaited()
    assert await task_run_repository.live(task) is not None


async def test_a_task_taken_back_asks_nothing_any_more(world: World, stops: AsyncMock) -> None:
    del stops
    wondering = await world.make()
    run = AgentConfigurableView(
        execution_mode="background",
        task_run_id="run",
        active_task_id=wondering,
        conversation_id=await talking.open_chat(ME, wondering),
        stream_id="stream",
        user_id=ME,
    )
    await ask_question(run, ME, "Which flight?", about="the flight")
    ready = await world.make()
    approval = await _card(ready)
    for task in (wondering, ready):
        assert (await reading.get_task(ME, task)).ask is not None
        await _take_back(world, task)
    await _carry_out_what_is_owed(world)
    for task in (wondering, ready):
        assert (await reading.get_task(ME, task)).ask is None
    row = await approval_ledger_repository.get_by_approval_id(approval)
    assert row is not None
    assert row.outcome == "withdrawn"


async def test_a_stop_among_many_approved_calls_ends_the_run_there(
    world: World, stops: AsyncMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression: a task paused after 44 of 240 emails was called done, with 196 never sent."""
    del stops
    sent: list[str] = []

    async def _dispatch(*, tool_name: str, **_: object) -> ToolExecutionResult:
        sent.append(tool_name)
        return ToolExecutionResult(ok=True, resolved_name=tool_name, output="sent")

    async def _stopped(*_: object) -> bool:
        return len(sent) >= 2

    went_on = AsyncMock()
    monkeypatch.setattr(ledger_decide, "dispatch_tool", _dispatch)
    monkeypatch.setattr(ledger_decide, "_settle_terminal", AsyncMock())
    monkeypatch.setattr(ledger_decide, "stopped_since_decided", _stopped)
    monkeypatch.setattr(agent, "run_on_executor", went_on)
    task = await world.make()
    asked = [await _card(task, f"Email number {number}") for number in range(5)]
    for each in asked:
        await _answer(each, ApprovalOutcome.APPROVED)
    world.now = datetime.now(UTC) + MINUTE
    await world.tick()
    run = await world.live(task)
    events = await task_event_repository.of_run(run.id)

    result = present(await agent.do_with_agent(await reading.require_task(ME, task), run, events))
    await finish(run, result, world.now)

    [ended] = await world.runs(task)
    assert (len(sent), ended.status, ended.end_reason) == (
        2,
        "stopped",
        RunEndReason.STOPPED_BY_USER,
    )
    assert ended.summary == "2 of 5 were done before you stopped it."
    went_on.assert_not_awaited()
    assert (await reading.get_task(ME, task)).state is not TaskState.DONE
