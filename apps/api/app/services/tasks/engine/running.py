"""Carrying out one run: take it, check it may happen, do the work while showing life, close it."""

import asyncio
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from functools import partial

from app.constants.tasks import ALLOWED_IS_DONE, TASK_RUN_HEARTBEAT, RunCause
from app.core.shutdown_signal import shutdown_requested
from app.db.repositories.task_events import task_event_repository
from app.db.repositories.task_runs import task_run_repository
from app.db.repositories.tasks import task_repository
from app.db.unit_of_work import unit_of_work
from app.models.task_models import (
    RunResult,
    TaskAnswer,
    TaskDocument,
    TaskEventDocument,
    TaskRunDocument,
)
from app.models.workflow_execution_models import RunEndReason
from app.services.tasks.engine.approved import make_calls
from app.services.tasks.engine.checks import refusal
from app.services.tasks.engine.failing import why_it_broke
from app.services.tasks.engine.finishing import (
    begin,
    finish,
    hand_over,
    is_safe_to_repeat,
    stay_alive,
)
from shared.py.wide_events import log

#: Does a run's work and says how it went; None when a later job goes on with it.
Work = Callable[
    [TaskDocument, TaskRunDocument, list[TaskEventDocument]], Awaitable[RunResult | None]
]


async def carry_out(run_id: str, work: Work) -> str:
    """Run one started run with work; return how it ended, or why this worker left it alone."""
    taken = await _take(run_id, datetime.now(UTC))
    if isinstance(taken, str):
        return taken
    task, run, no_usage = taken
    return await _do(task, run, work if no_usage is None else partial(_do_allowed, no_usage))


async def _do_allowed(
    no_usage: RunResult, _task: TaskDocument, run: TaskRunDocument, events: list[TaskEventDocument]
) -> RunResult:
    """Make the calls the user said yes to, which need no AI, and leave the rest for when usage is back."""
    is_done = await make_calls(run, [TaskAnswer.model_validate(each.payload) for each in events])
    return no_usage.model_copy(update={"summary": ALLOWED_IS_DONE}) if is_done else no_usage


async def carry_on(run_id: str, user_id: str, work: Work) -> str:
    """Go on with a run an earlier job handed over, unless it was closed while it waited."""
    run = await task_run_repository.get(run_id, user_id=user_id)
    if run is None or not await stay_alive(run_id, datetime.now(UTC)):
        return "already over"
    # pragma: no mutate start — the database holds a run and its task to one user
    task = await task_repository.get(run.task_id, user_id=run.user_id)
    # pragma: no mutate end
    return "task deleted" if task is None else await _do(task, run, work)


@unit_of_work
async def _take(
    run_id: str, now: datetime
) -> tuple[TaskDocument, TaskRunDocument, RunResult | None] | str:
    """Take a run, closing it at once when it may not go ahead; return it, or why there is nothing to do.

    One that goes on with an answer when no AI usage is left comes with that refusal, still open:
    what the user said yes to needs no AI.
    """
    run = await begin(run_id, now)
    if run is None:
        return "already taken"
    # pragma: no mutate start — the database holds a run and its task to one user
    task = await task_repository.get(run.task_id, user_id=run.user_id)
    # pragma: no mutate end
    if task is None:
        return "task deleted"
    refused = await refusal(task, run, now)
    is_out_of_usage = refused is not None and refused.end_reason is RunEndReason.COST_BUDGET
    if refused is None or (is_out_of_usage and run.cause is RunCause.RESUME):
        return task, run, refused
    await finish(run, refused, now)
    return refused.status


async def _do(task: TaskDocument, run: TaskRunDocument, work: Work) -> str:
    log.set(task_run={"id": run.id, "task_id": task.id, "cause": run.cause.value})
    async with _closed_if_it_breaks(run):
        result = await _work_showing_life(task, run, work)
    if result is None:
        await hand_over(run.id, datetime.now(UTC))
        return "goes on in a later job"
    await finish(run, result, datetime.now(UTC))
    return result.status


@asynccontextmanager
async def _closed_if_it_breaks(run: TaskRunDocument) -> AsyncGenerator[None]:
    """Close the run as failed when what is inside raises, then let it raise."""
    try:
        yield
    except asyncio.CancelledError:
        # A deploy stopped work that cannot go on elsewhere, or it ran out of time; closing it must land.
        why = RunEndReason.INTERRUPTED if shutdown_requested().is_set() else RunEndReason.TIMED_OUT
        await asyncio.shield(_break_off(run, why))
        raise
    except Exception as error:
        await _break_off(run, RunEndReason.AGENT_ERROR, error)
        log.error("tasks.run_failed", run_id=run.id, error_type=type(error).__name__)
        raise


async def _work_showing_life(
    task: TaskDocument, run: TaskRunDocument, work: Work
) -> RunResult | None:
    """Do the work while renewing the lease; a run closed by something else stops working."""
    events = await task_event_repository.of_run(run.id)
    working = asyncio.ensure_future(work(task, run, events))
    try:
        while True:
            done, _ = await asyncio.wait({working}, timeout=TASK_RUN_HEARTBEAT.total_seconds())
            if done:
                return working.result()
            if not await stay_alive(run.id, datetime.now(UTC)):
                # pragma: no mutate start — whatever closed the run said why; this is not kept
                return _failed(RunEndReason.INTERRUPTED)
                # pragma: no mutate end
    except asyncio.CancelledError:
        # Work the agent can go on with in a later job hands itself on as it is stopped.
        working.cancel()
        await asyncio.wait({working})
        if working.cancelled() or working.exception() is not None:
            raise
        return working.result()
    finally:
        if not working.done():
            working.cancel()
            await asyncio.wait({working})


@unit_of_work
async def _break_off(
    run: TaskRunDocument, reason: RunEndReason, error: Exception | None = None
) -> None:
    """Close a run that broke, to be tried again only when doing it over is known to be safe."""
    stored = await task_run_repository.get_any(run.id)
    if stored is not None:
        result = _failed(reason, error, may_repeat=is_safe_to_repeat(stored))
        await finish(run, result, datetime.now(UTC))


def _failed(
    reason: RunEndReason, error: Exception | None = None, *, may_repeat: bool = False
) -> RunResult:
    """End a run that broke off; what it had already done is not known, unless it may be repeated."""
    return RunResult(
        status="failed",
        end_reason=reason,
        changed_something=not may_repeat,
        summary=why_it_broke(reason, error),
        error_message=type(error).__name__ if error is not None else None,
    )
