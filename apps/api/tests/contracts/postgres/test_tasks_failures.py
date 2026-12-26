"""A task that did not work, as its user sees it: why, what GAIA does next by itself, and Try again."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.contracts.postgres.task_world import (
    DAY,
    HARMFUL,
    HARMLESS,
    HOUR,
    ME,
    MINUTE,
    OK,
    World,
)
from tests.helpers import present

from app.agents.core.background.todo_run import FinishedTodoRun, TodoRunRequest
from app.constants.integrations import GMAIL_INTEGRATION_ID
from app.constants.tasks import AfterFailure, RunCause, TaskState
from app.db.repositories.task_events import task_event_repository
from app.db.repositories.tasks import task_repository
from app.models.execute_models import DispatchErrorKind
from app.models.task_models import RunResult, TaskAnswer
from app.models.task_record_models import RunRecord
from app.models.workflow_execution_models import RecordedCall, RunEndReason
from app.models.workflow_models import TriggerType
from app.schemas.tasks import TaskFailure
from app.services.tasks import reading
from app.services.tasks.engine import agent
from app.services.tasks.engine.failing import why_it_broke
from app.services.tasks.engine.starting import run_now
from app.services.tasks.jobs.shape import JobWriteFailedError
from app.utils.errors import AppError, IntegrationNotConnectedError
from shared.py.conversation_wire import ReplyOutcome

NOW = datetime(2027, 1, 4, 3, 32, tzinfo=UTC)
WEEKLY = {"kind": "schedule", "cron": "0 9 * * 1"}
SILENT = "Google Sheets didn't answer."


@pytest.fixture
async def world(pg_engine: AsyncEngine, make_user: MakeUser) -> World:
    await make_user(ME)
    here = World(pg_engine, NOW)
    await here.move_to(here.zone)
    return here


async def _failure(world: World, task: str) -> TaskFailure:
    with world.clock():
        [row] = [
            each for each in (await reading.list_tasks(ME, world.zone)).tasks if each.id == task
        ]
    return present(row.failure)


async def _fails(world: World, task: str, result: RunResult = HARMLESS) -> None:
    await run_now(ME, task, world.now)
    await world.play(task, result)


# ---- a run says itself that it could not do its work ----


def _says(**record: object) -> FinishedTodoRun:
    return FinishedTodoRun(
        run_id="r",
        todo_id="t",
        user_id=ME,
        conversation_id="c1",
        trigger_type=TriggerType.SCHEDULE,
        result_text="Sheets timed out twice, so there are no numbers.",
        write_up="No numbers this week.",
        reply=ReplyOutcome.ANSWERED,
        record=RunRecord.model_validate({"log": "Read the sheet", "now_true": "No rows", **record}),
    )


async def _worked_by_agent(
    world: World, task: str, said: FinishedTodoRun, *calls: str
) -> tuple[RunResult, AsyncMock]:
    """Have GAIA's agent do the task's live run, making these calls and ending with what it said."""

    async def _executor(_request: TodoRunRequest) -> FinishedTodoRun:
        return said

    deliver = AsyncMock(return_value=None)
    made = [RecordedCall(tool_name=name) for name in calls]
    with (
        patch.object(agent, "run_on_executor", _executor),
        patch.object(agent, "read_run_record", AsyncMock(return_value=made)),
        patch.object(agent, "get_or_create_task_conversation", AsyncMock(return_value=None)),
        patch.object(agent, "deliver", deliver),
    ):
        stored = await reading.require_task(ME, task)
        result = await agent.do_with_agent(stored, await world.live(task), [])
    return present(result), deliver


async def test_a_run_that_could_not_do_its_work_is_a_failure_with_its_own_words(
    world: World,
) -> None:
    task = await world.make(WEEKLY, title="Monday numbers")
    await run_now(ME, task, world.now)

    result, deliver = await _worked_by_agent(
        world, task, _says(failed=SILENT), "retrieve_tools", "finish_task"
    )
    await world.play(task, result.model_copy(update={"conversation_id": None}))

    failure = await _failure(world, task)
    assert (failure.why, failure.at) == (SILENT, world.now)
    # Nothing was sent or changed, so it is tried again before the user is told anything.
    assert (failure.after, failure.after_at) == (AfterFailure.TRIES_AGAIN, world.now + HOUR)
    assert not failure.may_be_half_done
    deliver.assert_not_awaited()
    notes = {note.kind.value: note.body for note in await task_repository.notes(task)}
    assert "No rows" in notes["canvas"]


async def test_a_run_that_did_its_work_is_delivered_as_ever(world: World) -> None:
    task = await world.make(WEEKLY)
    await run_now(ME, task, world.now)
    result, deliver = await _worked_by_agent(world, task, _says(), "finish_task")
    assert result.status == "success"
    deliver.assert_awaited_once()


# ---- what comes next is what the engine has planned ----


@pytest.mark.parametrize(
    ("triggers", "result", "after", "wait"),
    [
        ([], HARMLESS, AfterFailure.TRIES_AGAIN, HOUR),
        # It may have sent something, so nobody starts it over but the user.
        ([], HARMFUL, AfterFailure.STOPPED, None),
        # Monday 9:00 in Kolkata is 3:30 UTC, which has just passed.
        ([WEEKLY], HARMFUL, AfterFailure.COMES_ROUND, timedelta(days=7, minutes=-2)),
        (["mail"], HARMFUL, AfterFailure.WHEN_IT_HAPPENS, None),
        (["mail"], HARMLESS, AfterFailure.TRIES_AGAIN, HOUR),
    ],
    ids=["harmless", "harmful", "weekly", "on every email", "on every email, harmless"],
)
async def test_what_a_failed_task_does_next(
    world: World,
    triggers: list[Mapping[str, object] | str],
    result: RunResult,
    after: AfterFailure,
    wait: timedelta | None,
) -> None:
    task = await world.make(*[each for each in triggers if not isinstance(each, str)])
    if "mail" in triggers:
        await world.listen(task)
    await _fails(world, task, result)

    failure = await _failure(world, task)

    at = None if wait is None else world.now + wait
    assert (failure.after, failure.after_at) == (after, at)
    assert failure.may_be_half_done is result.changed_something
    if at is not None:
        assert await world._next_moment() == at


async def test_the_promise_is_kept_try_by_try_and_then_not_made_again(world: World) -> None:
    task = await world.make()
    await _fails(world, task)
    for wait in (HOUR, 4 * HOUR):
        due = present((await _failure(world, task)).after_at)
        assert due == world.now + wait
        world.now = due
        assert await world.tick() == 1
        await world.play(task, HARMLESS)

    assert (await _failure(world, task)).after is AfterFailure.STOPPED
    world.now += DAY
    assert await world.tick() == 0


async def test_a_task_that_is_off_or_working_again_shows_no_failure(world: World) -> None:
    task = await world.make(WEEKLY)
    await _fails(world, task)
    world.now += MINUTE
    await run_now(ME, task, world.now)
    assert (await reading.get_task(ME, task)).failure is None
    await world.play(task, HARMLESS)
    await world.change(task, is_paused=True)
    assert (await reading.get_task(ME, task)).failure is None
    await world.change(task, is_paused=False)
    world.now += MINUTE
    await run_now(ME, task, world.now)
    await world.play(task, OK)
    assert (await reading.get_task(ME, task)).failure is None


async def test_a_failure_is_new_until_its_page_was_opened(world: World) -> None:
    task = await world.make(WEEKLY)
    await _fails(world, task)
    first = await _failure(world, task)
    assert first.is_unseen
    await world.change(task, seen_run_id=first.run_id)
    assert not (await _failure(world, task)).is_unseen
    world.now += MINUTE
    await _fails(world, task)
    assert (await _failure(world, task)).is_unseen


# ---- an answer that a run failed over ----


async def _answered(world: World, task: str) -> None:
    await task_event_repository.answer(
        ME, task, "approval:ap_1", TaskAnswer(note="Send Sam the quote"), world.now
    )
    assert await world.tick() == 1


async def test_a_failure_over_an_answer_is_tried_again_and_does_not_read_as_working(
    world: World,
) -> None:
    task = await world.make()
    await _answered(world, task)
    await world.play(task, HARMLESS)
    with world.clock():
        row = await reading.get_task(ME, task)
    failure = present(row.failure)
    assert row.state is not TaskState.RUNNING
    assert (failure.after, failure.after_at) == (AfterFailure.TRIES_AGAIN, world.now + HOUR)


async def test_try_again_goes_on_with_what_the_user_had_answered(world: World) -> None:
    task = await world.make()
    await _answered(world, task)
    await world.play(task, HARMLESS)

    again = await run_now(ME, task, world.now)

    assert again.cause is RunCause.RESUME
    [event] = await task_event_repository.of_run(again.id)
    assert TaskAnswer.model_validate(event.payload).note == "Send Sam the quote"


# ---- why, where code knows it, and never where it does not ----


@pytest.mark.parametrize(
    ("reason", "error", "why"),
    [
        (RunEndReason.TIMED_OUT, None, "It took too long, so I stopped it."),
        (RunEndReason.INTERRUPTED, None, "It was cut off before it finished."),
        (RunEndReason.AGENT_ERROR, ValueError("list index out of range"), None),
        (
            RunEndReason.AGENT_ERROR,
            JobWriteFailedError("GMAIL_SEND_DRAFT", DispatchErrorKind.TIMEOUT),
            "Gmail didn't answer.",
        ),
        (
            RunEndReason.AGENT_ERROR,
            JobWriteFailedError("GMAIL_SEND_DRAFT", DispatchErrorKind.INVALID_ARGS),
            None,
        ),
        (
            RunEndReason.AGENT_ERROR,
            IntegrationNotConnectedError(
                integration_id=GMAIL_INTEGRATION_ID, integration_name="Gmail", why="401"
            ),
            "Gmail is signed out.",
        ),
        (
            RunEndReason.AGENT_ERROR,
            AppError("GMAIL API error (503)", status_code=503, public={"toolkit": "GMAIL"}),
            "Gmail didn't answer.",
        ),
        (
            RunEndReason.AGENT_ERROR,
            AppError("GMAIL API error (400)", status_code=400, public={"toolkit": "GMAIL"}),
            None,
        ),
    ],
)
def test_why_a_run_broke_is_said_only_where_it_is_known(
    reason: RunEndReason, error: Exception | None, why: str | None
) -> None:
    assert why_it_broke(reason, error) == why


async def test_nothing_technical_reaches_the_page(world: World) -> None:
    task = await world.make()
    await _fails(
        world, task, HARMFUL.model_copy(update={"error_message": "TypeError: Lead with that"})
    )
    with world.clock():
        page = (await reading.get_task(ME, task)).model_dump_json()
    runs = (await reading.list_runs(ME, task)).model_dump_json()
    assert "Lead with that" not in page + runs
    assert (await _failure(world, task)).why is None
