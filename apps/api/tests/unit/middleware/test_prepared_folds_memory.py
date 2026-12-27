"""A finished run is freed while its prepared summary still waits to be used.

A task and a timer keep the context they were made in, and a run's context holds the run:
twelve waiting summaries kept twelve whole runs, with every streamed chunk, for 15 minutes.
"""

import asyncio
from contextvars import ContextVar, copy_context
import gc
import weakref

from langchain_core.messages import AnyMessage, HumanMessage
import pytest

from app.agents.middleware.prepared_folds import PreparedFold, PreparedFolds, outcome_of
from app.constants.summarization import PREPARED_FOLD_TTL_SECONDS
from tests._harness.loop_clock import LoopClock

FOLDED: list[AnyMessage] = [HumanMessage(content="old", id="m1")]


class _Run:
    """What a run's context carries."""


_current: ContextVar[_Run] = ContextVar("_current")


async def _summary(text: str | None = "SUMMARY") -> str | None:
    await asyncio.sleep(0)
    return text


@pytest.mark.unit
async def test_a_waiting_fold_does_not_keep_the_run_that_made_it() -> None:
    folds = PreparedFolds()

    def run() -> weakref.ref[_Run]:
        _current.set(_Run())
        folds.add("t1", PreparedFold(FOLDED, outcome_of(asyncio.create_task(_summary()))))
        return weakref.ref(_current.get())

    made_by = copy_context().run(run)
    fold = folds.get("t1")
    assert fold is not None
    assert await fold.summary == "SUMMARY"
    await asyncio.sleep(0)
    gc.collect()

    assert folds.get("t1") is fold
    assert made_by() is None


@pytest.mark.unit
async def test_a_taken_fold_leaves_no_timer_behind(monkeypatch: pytest.MonkeyPatch) -> None:
    clock, folds = LoopClock(monkeypatch), PreparedFolds()
    first, second = (
        PreparedFold(FOLDED, outcome_of(asyncio.create_task(_summary()))) for _ in range(2)
    )
    folds.add("t1", first)
    clock.move(PREPARED_FOLD_TTL_SECONDS / 2)
    assert folds.take("t1") is first
    folds.add("t1", second)

    clock.move(PREPARED_FOLD_TTL_SECONDS / 2)
    await asyncio.sleep(0)
    await asyncio.sleep(0)

    assert folds.take("t1") is second
    assert folds.take("t1") is None


@pytest.mark.unit
async def test_a_newer_fold_outlives_the_timer_of_the_one_it_replaced(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock, folds = LoopClock(monkeypatch), PreparedFolds()
    first, second = (
        PreparedFold(FOLDED, outcome_of(asyncio.create_task(_summary()))) for _ in range(2)
    )
    folds.add("t1", first)
    clock.move(PREPARED_FOLD_TTL_SECONDS / 2)
    folds.add("t1", second)

    clock.move(PREPARED_FOLD_TTL_SECONDS / 2)
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert folds.get("t1") is second

    clock.move(PREPARED_FOLD_TTL_SECONDS / 2)
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert folds.get("t1") is None


@pytest.mark.unit
async def test_the_outcome_carries_a_failure_and_a_cancel() -> None:
    async def fails() -> str | None:
        raise ValueError("no summary")

    with pytest.raises(ValueError, match="^no summary$"):
        await outcome_of(asyncio.create_task(fails()))

    stopped = asyncio.create_task(_summary())
    outcome = outcome_of(stopped)
    stopped.cancel()
    with pytest.raises(asyncio.CancelledError):
        await outcome


@pytest.mark.unit
async def test_cancelling_the_outcome_stops_the_summary() -> None:
    task = asyncio.create_task(_summary())

    outcome_of(task).cancel()
    await asyncio.wait({task})

    assert task.cancelled()
