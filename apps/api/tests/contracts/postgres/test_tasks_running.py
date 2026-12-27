"""Carrying out one run: what the worker is told, and what is left behind however the work ends."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterator
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine
from tests._harness.waits import until
from tests.contracts.postgres.conftest import MakeUser
from tests.contracts.postgres.task_world import ME, MINUTE, OK, World
from tests.helpers import captured_wide_event, last_await, present
import time_machine

from app.constants.tasks import TASK_RUN_LEASE, TASK_RUN_PICKUP
from app.db.repositories.task_runs import task_run_repository
from app.models.task_models import RunResult, TaskDocument, TaskEventDocument, TaskRunDocument
from app.models.workflow_execution_models import RunEndReason
from app.services.tasks import writing
from app.services.tasks.engine import running
from app.services.tasks.engine.running import carry_on, carry_out

NOW = datetime(2027, 1, 4, 3, 30, tzinfo=UTC)
REFUSED = RunResult(
    status="skipped",
    end_reason=RunEndReason.UNPAID,
    changed_something=False,
    summary="Skipped: tasks need an active subscription",
)
Work = Callable[..., Awaitable[RunResult | None]]


@pytest.fixture(autouse=True)
def now() -> Iterator[None]:
    with time_machine.travel(NOW, tick=False):
        yield


@pytest.fixture(autouse=True)
def refusal() -> Iterator[AsyncMock]:
    """Let every run go ahead until a test refuses it."""
    with patch.object(running, "refusal", AsyncMock(return_value=None)) as refusal:
        yield refusal


@pytest.fixture(autouse=True)
def stopping() -> Iterator[asyncio.Event]:
    """Return the sign that this process is being stopped, which a test sets for a deploy."""
    asked = asyncio.Event()
    with patch.object(running, "shutdown_requested", return_value=asked):
        yield asked


@pytest.fixture
async def world(pg_engine: AsyncEngine, make_user: MakeUser) -> World:
    await make_user(ME)
    return World(pg_engine, NOW)


async def _started(world: World) -> TaskRunDocument:
    """Return the run an email started, waiting for a worker."""
    task = await world.make()
    await world.mail(await world.listen(task), "mail-1", is_urgent=True)
    assert await world.tick() == 1
    return await world.live(task)


async def _closed(run: TaskRunDocument) -> TaskRunDocument:
    return present(await task_run_repository.get(run.id, user_id=ME))


async def test_the_work_is_handed_its_task_and_email_and_its_result_is_kept(world: World) -> None:
    run = await _started(world)
    work = AsyncMock(return_value=OK)

    async with captured_wide_event() as event:
        assert await carry_out(run.id, work) == "success"

    task, taken, events = last_await(work).args
    assert isinstance(task, TaskDocument) and isinstance(taken, TaskRunDocument)
    assert (task.id, taken.id) == (run.task_id, run.id)
    assert [mail.event_key for mail in events] == ["mail-1"]
    done = await _closed(run)
    assert (done.status, done.summary, done.completed_at) == ("success", "Done", NOW)
    assert event["task_run"] == {"id": run.id, "task_id": run.task_id, "cause": "event"}


async def test_a_run_that_may_not_go_ahead_is_closed_with_why_and_never_worked_on(
    world: World, refusal: AsyncMock
) -> None:
    run = await _started(world)
    refusal.return_value = REFUSED
    work = AsyncMock()

    assert await carry_out(run.id, work) == "skipped"

    work.assert_not_awaited()
    task, asked, at = last_await(refusal).args
    assert (task.id, asked.id, at) == (run.task_id, run.id, NOW)
    skipped = await _closed(run)
    assert (skipped.end_reason, skipped.summary) == (REFUSED.end_reason, REFUSED.summary)


@pytest.mark.parametrize("go", [carry_out, None], ids=["taken", "gone on with"])
async def test_a_run_whose_task_was_deleted_meanwhile_is_left_alone(
    world: World, go: Callable[[str, Work], Awaitable[str]] | None
) -> None:
    run = await _started(world)
    work = AsyncMock()
    with patch.object(running.task_repository, "get", AsyncMock(return_value=None)):
        said = await (go(run.id, work) if go is not None else carry_on(run.id, ME, work))

    assert said == "task deleted"
    work.assert_not_awaited()


async def test_a_run_another_worker_has_is_left_to_it(world: World) -> None:
    run = await _started(world)
    await carry_out(run.id, AsyncMock(return_value=OK))
    work = AsyncMock()

    assert await carry_out(run.id, work) == "already taken"
    assert await carry_on(run.id, ME, work) == "already over"
    assert await carry_on("no-such-run", ME, work) == "already over"
    work.assert_not_awaited()


async def test_work_that_goes_on_in_a_later_job_stays_open_until_that_job_ends_it(
    world: World,
) -> None:
    run = await _started(world)

    assert await carry_out(run.id, AsyncMock(return_value=None)) == "goes on in a later job"
    handed = await _closed(run)
    assert (handed.status, handed.lease_expires_at) == ("running", NOW + TASK_RUN_PICKUP)

    async def _finish(_task: object, going: TaskRunDocument, _events: object) -> RunResult:
        assert (await _closed(going)).lease_expires_at == NOW + TASK_RUN_LEASE
        return OK

    assert await carry_on(run.id, ME, _finish) == "success"
    assert (await _closed(run)).status == "success"


async def test_nobody_elses_run_is_gone_on_with(world: World) -> None:
    run = await _started(world)

    assert await carry_on(run.id, "someone-else", AsyncMock(return_value=OK)) == "already over"


async def test_work_that_breaks_is_closed_as_failed_said_so_and_raised(world: World) -> None:
    run = await _started(world)

    async with captured_wide_event() as event:
        with pytest.raises(KeyError):
            await carry_out(run.id, AsyncMock(side_effect=KeyError("boom")))

    broken = await _closed(run)
    assert (broken.status, broken.end_reason) == ("failed", RunEndReason.AGENT_ERROR)
    assert (broken.error_message, broken.completed_at) == ("KeyError", NOW)
    assert broken.summary is None
    [failure] = [error for error in event["errors"] if error["msg"] == "tasks.run_failed"]
    assert (failure["run_id"], failure["error_type"]) == (run.id, "KeyError")


@pytest.mark.parametrize(
    ("is_deploy", "why"), [(False, RunEndReason.TIMED_OUT), (True, RunEndReason.INTERRUPTED)]
)
async def test_a_worker_told_to_stop_closes_its_run_first(
    world: World, stopping: asyncio.Event, is_deploy: bool, why: RunEndReason
) -> None:
    run = await _started(world)
    if is_deploy:
        stopping.set()
    begun, stopped = asyncio.Event(), asyncio.Event()

    async def _forever(*_: object) -> RunResult:
        begun.set()
        try:
            await asyncio.Event().wait()
        finally:
            stopped.set()
        return OK

    job = asyncio.create_task(carry_out(run.id, _forever))
    await begun.wait()
    job.cancel()
    with pytest.raises(asyncio.CancelledError):
        await job

    assert stopped.is_set()
    cut = await _closed(run)
    assert (cut.status, cut.end_reason, cut.completed_at) == ("failed", why, NOW)


async def test_work_a_deploy_stops_goes_on_when_it_could_hand_itself_on(world: World) -> None:
    """A deploy closed the run as failed though the next server had already been given it."""
    run = await _started(world)
    begun = asyncio.Event()

    async def _hands_itself_on(*_: object) -> None:
        begun.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            return

    job = asyncio.create_task(carry_out(run.id, _hands_itself_on))
    await begun.wait()
    job.cancel()

    assert await job == "goes on in a later job"
    handed = await _closed(run)
    assert (handed.status, handed.lease_expires_at) == ("running", NOW + TASK_RUN_PICKUP)


async def test_work_that_breaks_while_it_is_stopped_is_closed_too(world: World) -> None:
    run = await _started(world)
    begun = asyncio.Event()

    async def _breaks_as_it_stops(*_: object) -> None:
        begun.set()
        try:
            await asyncio.Event().wait()
        finally:
            raise ConnectionError("the queue is gone")

    job = asyncio.create_task(carry_out(run.id, _breaks_as_it_stops))
    await begun.wait()
    job.cancel()
    with pytest.raises(asyncio.CancelledError):
        await job

    assert (await _closed(run)).status == "failed"


async def test_long_work_keeps_its_run_alive_and_stops_when_it_is_closed_without_it(
    world: World,
) -> None:
    run = await _started(world)
    leases: list[datetime | None] = []
    was_stopped = asyncio.Event()

    async def _is_kept() -> bool:
        lease = (await _closed(run)).lease_expires_at
        if not leases or lease != leases[-1]:
            leases.append(lease)
        return len(leases) == 2

    async def _slow(
        _task: TaskDocument, going: TaskRunDocument, _events: list[TaskEventDocument]
    ) -> RunResult:
        try:
            with time_machine.travel(NOW + MINUTE, tick=False):
                await until(_is_kept, "a longer lease", every=0.005)
            await writing.delete_task(ME, going.task_id)
            await asyncio.Event().wait()
        finally:
            was_stopped.set()
        return OK

    with patch.object(running, "TASK_RUN_HEARTBEAT", timedelta(milliseconds=10)):
        said = await asyncio.wait_for(carry_out(run.id, _slow), 10)

    assert was_stopped.is_set()
    assert leases == [NOW + TASK_RUN_LEASE, NOW + MINUTE + TASK_RUN_LEASE]
    assert said == "failed"
    assert await task_run_repository.get(run.id, user_id=ME) is None
