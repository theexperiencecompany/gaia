"""Answering a task with no AI usage left: what was allowed is done at once, and the rest goes on when it is back."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.contracts.postgres.task_world import DAY, ME, World
from tests.helpers import last_await
import time_machine

from app.constants.tasks import (
    ALLOWED_IS_DONE,
    TASK_CHAT_BUSY_WAIT,
    USAGE_TO_BE_BACK,
    RunCause,
    TaskState,
)
from app.db.repositories.task_events import task_event_repository
from app.models.task_models import RunResult, TaskAnswer, TaskRunDocument
from app.models.workflow_execution_models import RunEndReason
from app.schemas.tasks import TaskDetailResponse
from app.services.hil.ledger_decide import RedeemResult
from app.services.tasks.engine import approved, running
from app.services.tasks.engine.running import carry_out
from app.services.tasks.engine.starting import run_now
from app.services.tasks.reading import get_task
from shared.py.approvals import ActionResult

NOW = datetime(2027, 1, 4, 3, 30, tzinfo=UTC)
CHAT = "8f2a1c4e-0b3d-4a71-9c62-5d8e1f0a7b34"
NO_USAGE = RunResult(
    status="skipped",
    end_reason=RunEndReason.COST_BUDGET,
    changed_something=False,
    summary="Skipped: you are out of AI usage for now",
    again_at=NOW + DAY,
)
YES = TaskAnswer(note="Forward the lease", conversation_id=CHAT, approval_id="ap_1")
SAID = TaskAnswer(note="They answered: the window seat", conversation_id=CHAT)


@pytest.fixture(autouse=True)
def _now() -> Iterator[None]:
    with time_machine.travel(NOW, tick=False):
        yield


@pytest.fixture(autouse=True)
def refusal() -> Iterator[AsyncMock]:
    with patch.object(running, "refusal", AsyncMock(return_value=NO_USAGE)) as refusal:
        yield refusal


@pytest.fixture(autouse=True)
def redeem() -> Iterator[AsyncMock]:
    """Stand in for the app the allowed call goes to."""
    with (
        patch.object(approved, "redeem_approved", AsyncMock()) as redeem,
        patch.object(approved, "dispatch_config_for", AsyncMock(return_value={})),
    ):
        redeem.return_value = _went(ActionResult.EXECUTED)
        yield redeem


@pytest.fixture
async def world(pg_engine: AsyncEngine, make_user: MakeUser) -> World:
    await make_user(ME)
    return World(pg_engine, NOW)


def _went(how: ActionResult) -> RedeemResult:
    return RedeemResult(
        ok=how is ActionResult.EXECUTED, approval_id="ap_1", action=how, detail="As Gmail said"
    )


async def _answered(world: World, *answers: TaskAnswer) -> TaskRunDocument:
    """Return the run that goes on with what the user answered, once a worker looked at it."""
    task = await world.make()
    for number, answer in enumerate(answers):
        await task_event_repository.answer(ME, task, f"answer:{number}", answer, NOW)
    assert await world.tick() == 1
    run = await world.live(task)
    work = AsyncMock()
    assert await carry_out(run.id, work) == "skipped"
    work.assert_not_awaited()
    (closed,) = await world.runs(task)
    return closed


async def _shown(run: TaskRunDocument) -> TaskDetailResponse:
    return await get_task(ME, run.task_id)


async def test_what_they_said_yes_to_is_done_with_no_ai_usage_left(
    world: World, redeem: AsyncMock
) -> None:
    """Regression: a yes said once usage was used up sent nothing until the day after, and the page said "Working on it"."""
    run = await _answered(world, YES)

    assert redeem.await_count == 1
    assert last_await(redeem).args == ("ap_1",)
    assert run.summary == ALLOWED_IS_DONE
    shown = await _shown(run)
    assert (shown.state, shown.waiting_for) == (TaskState.WAITING, USAGE_TO_BE_BACK)


@pytest.mark.parametrize("how", [ActionResult.FAILED, ActionResult.UNKNOWN])
async def test_a_call_that_did_not_go_through_is_never_said_to_be_done(
    world: World, redeem: AsyncMock, how: ActionResult
) -> None:
    redeem.return_value = _went(how)

    assert (await _answered(world, YES)).summary == NO_USAGE.summary


async def test_an_answer_in_words_waits_for_usage_and_nothing_is_done_for_it(
    world: World, redeem: AsyncMock
) -> None:
    run = await _answered(world, SAID)

    redeem.assert_not_awaited()
    assert run.summary == NO_USAGE.summary
    assert (await _shown(run)).waiting_for == USAGE_TO_BE_BACK


async def test_starting_it_by_hand_goes_on_with_the_answer_that_waits(world: World) -> None:
    run = await _answered(world, YES)

    again = await run_now(ME, run.task_id, NOW)

    assert again.cause is RunCause.RESUME
    assert [each.event_key for each in await task_event_repository.of_run(again.id)] == ["answer:0"]


async def test_a_busy_chat_is_no_lack_of_usage(world: World, refusal: AsyncMock) -> None:
    refusal.return_value = NO_USAGE.model_copy(
        update={"end_reason": RunEndReason.OVERLAPPED, "again_at": NOW + TASK_CHAT_BUSY_WAIT}
    )
    run = await _answered(world, SAID)

    shown = await _shown(run)
    assert (shown.state, shown.waiting_for) == (TaskState.RUNNING, None)
