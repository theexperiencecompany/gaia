"""What GAIA made for the user waits to be read, on the task it finished, and not for ever."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.contracts.postgres.task_world import DAY, HOUR, ME, OK, World
import time_machine

from app.constants.tasks import AskGroup, TaskNeed, TaskState
from app.models.task_models import RunResult
from app.models.task_record_models import RunRecord
from app.schemas.tasks import TaskResponse
from app.services.tasks import asks, reading, writing
from app.utils.errors import AppError

NINE = datetime(2027, 1, 4, 9, 0, tzinfo=UTC)
AT_NINE = {"kind": "at", "run_at": NINE.isoformat()}
READY = "The five venues are compared."
TOLD = "Riverside is the cheapest at **$2,400**.\n\nThe Loft has a stage."


@pytest.fixture
async def world(pg_engine: AsyncEngine, make_user: MakeUser) -> World:
    await make_user(ME)
    here = World(pg_engine, datetime(2027, 1, 4, 0, 30, tzinfo=UTC))
    await here.move_to("UTC")
    return here


def _finished(*, told: str | None = TOLD, **said: object) -> RunResult:
    left: dict[str, object] = {
        "log": "Compared them",
        "now_true": "Compared.",
        "done": "All five are in it",
        "leaves": "reading",
        "ready": READY,
    }
    record = RunRecord.model_validate({**left, **said})
    return OK.model_copy(update={"record": record, "told": told})


async def _ran(world: World, task_id: str, result: RunResult) -> None:
    world.now = NINE
    await world.tick()
    await world.play(task_id, result)


async def _listed(world: World, *, later: timedelta = timedelta(0)) -> dict[str, TaskResponse]:
    with time_machine.travel(world.now + later, tick=False):
        page = await reading.list_tasks(ME, "UTC")
    assert len({task.id for task in page.tasks}) == len(page.tasks)
    return {task.id: task for task in page.tasks}


async def test_finished_work_waits_to_be_read_and_the_task_is_done(world: World) -> None:
    task_id = await world.make(AT_NINE)
    await _ran(world, task_id, _finished())
    row = (await _listed(world))[task_id]
    assert (row.state, row.needs) == (TaskState.DONE, TaskNeed.READ)
    assert row.ask is not None
    assert (row.ask.group, row.ask.happened, row.ask.prompt, row.ask.result) == (
        AskGroup.LOOK,
        READY,
        "Take a look?",
        TOLD,
    )


async def test_once_read_it_is_only_a_done_task(world: World) -> None:
    task_id = await world.make(AT_NINE)
    await _ran(world, task_id, _finished())
    for _ in range(2):
        await writing.mark_read(ME, task_id)
        row = (await _listed(world))[task_id]
        assert (row.state, row.needs, row.ask) == (TaskState.DONE, None, None)


async def test_it_waits_three_days_and_is_listed_that_long(world: World) -> None:
    task_id = await world.make(AT_NINE)
    await _ran(world, task_id, _finished())
    still = await _listed(world, later=3 * DAY - HOUR)
    assert still[task_id].needs is TaskNeed.READ
    assert await _listed(world, later=3 * DAY + HOUR) == {}
    done_at = (await reading.require_task(ME, task_id)).completed_at
    assert done_at is not None
    (last,) = (await asks.asks_of(ME, done_at + 3 * DAY)).values()
    assert (last.task_id, last.id, last.kind) == (task_id, task_id, TaskNeed.READ)
    assert await asks.asks_of(ME, done_at + 3 * DAY + timedelta(microseconds=1)) == {}


@pytest.mark.parametrize(
    "result",
    [
        _finished(leaves="deed"),
        _finished(leaves="nothing", ready=None),
        _finished(ready=None),
        _finished(told=None),
        _finished(done=None, check_again="1d"),
    ],
    ids=["a-deed", "nothing", "no-line-for-it", "nobody-was-told", "not-done-yet"],
)
async def test_work_with_nothing_to_read_asks_nothing(world: World, result: RunResult) -> None:
    task_id = await world.make(AT_NINE)
    await _ran(world, task_id, result)
    assert (await _listed(world))[task_id].ask is None


async def test_a_subtasks_result_is_its_parents_to_use(world: World) -> None:
    parent = await world.make()
    task_id = await world.make(AT_NINE, parent_id=parent)
    await _ran(world, task_id, _finished())
    assert (await _listed(world))[task_id].ask is None


async def test_a_task_taken_up_again_has_nothing_to_read(world: World) -> None:
    task_id = await world.make(AT_NINE)
    await _ran(world, task_id, _finished())
    await world.change(task_id, is_done=False)
    assert (await _listed(world))[task_id].ask is None
    await world.change(task_id, is_done=True)
    assert (await _listed(world))[task_id].ask is None


async def test_nobody_reads_away_another_users_result(world: World, make_user: MakeUser) -> None:
    task_id = await world.make(AT_NINE)
    await _ran(world, task_id, _finished())
    other = "6812f0b3c9a14e2b7d5a9b02"
    await make_user(other)
    with pytest.raises(AppError, match="exist"):
        await writing.mark_read(other, task_id)
    assert (await _listed(world))[task_id].needs is TaskNeed.READ


async def test_the_page_says_when_gaia_goes_on_once_usage_is_used_up(world: World) -> None:
    back = world.now + timedelta(hours=5)
    held = AsyncMock(return_value=back)
    with patch.object(reading, "usage_back_at", held):
        assert (await reading.list_tasks(ME, "UTC")).usage_back_at == back
        older = await reading.list_tasks(ME, "UTC", done_before=world.now)
    assert older.usage_back_at is None
    held.assert_awaited_once_with(ME)
