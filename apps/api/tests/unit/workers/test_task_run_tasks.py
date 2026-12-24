"""The jobs a task's run is done by: which run is carried out, and when its playbook is looked at."""

from collections.abc import Iterator
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock, patch

import pytest

from app.agents.core.background.todo_run import PausedTodoRun
from app.constants.tasks import RunCause
from app.models.task_models import TaskRunDocument
from app.models.workflow_execution_models import RecordedCall, RunMode
from app.workers.tasks import task_run_tasks
from app.workers.tasks.task_run_tasks import continue_task_run, execute_task_run
from tests.factories import make_user_id

ME = make_user_id()
AT = datetime(2026, 12, 1, 9, tzinfo=UTC)
PAUSED = cast(PausedTodoRun, SimpleNamespace(todo_run=SimpleNamespace(run_id="r1"), user_id=ME))


def _run(**changed: object) -> TaskRunDocument:
    return TaskRunDocument.model_validate(
        {
            "id": "r1",
            "user_id": ME,
            "task_id": "t1",
            "cause": RunCause.SCHEDULE,
            "status": "success",
            "started_at": AT,
            "completed_at": AT,
            "trace": [RecordedCall(tool_name="t")],
            "task_hash": "words",
            **changed,
        }
    )


@pytest.fixture
def world() -> Iterator[SimpleNamespace]:
    seams = SimpleNamespace(runs={}, look=AsyncMock(), do=AsyncMock(return_value="done"))

    async def _get(run_id: str, *, user_id: str = ME) -> TaskRunDocument | None:
        return seams.runs.get((run_id, user_id))

    with (
        patch.object(
            task_run_tasks, "task_run_repository", SimpleNamespace(get_any=_get, get=_get)
        ),
        patch.object(task_run_tasks, "enqueue_learning", seams.look),
        patch.object(task_run_tasks, "carry_out", seams.do),
        patch.object(task_run_tasks, "carry_on", seams.do),
    ):
        yield seams


@pytest.mark.parametrize("goes_on", [False, True])
@pytest.mark.parametrize(
    ("changed", "is_looked_at"),
    [({}, True), ({"run_mode": RunMode.REPLAY}, False), ({"task_hash": None}, False)],
    ids=["the agent did it", "a replay did it", "it does not repeat"],
)
async def test_a_run_that_shows_how_a_task_is_done_has_its_playbook_looked_at(
    world: SimpleNamespace, goes_on: bool, changed: dict[str, object], is_looked_at: bool
) -> None:
    world.runs[("r1", ME)] = _run(**changed)

    done = await (continue_task_run({}, PAUSED) if goes_on else execute_task_run({}, "r1"))

    assert done == "done"
    assert [call.args for call in world.look.await_args_list] == ([("r1",)] if is_looked_at else [])


@pytest.mark.parametrize("goes_on", [False, True])
async def test_a_run_that_is_gone_is_not_done(world: SimpleNamespace, goes_on: bool) -> None:
    done = await (continue_task_run({}, PAUSED) if goes_on else execute_task_run({}, "r1"))

    assert done == "run deleted"
    world.do.assert_not_awaited()
    world.look.assert_not_awaited()


async def test_a_run_deleted_while_it_was_done_has_nothing_to_look_at(
    world: SimpleNamespace,
) -> None:
    world.runs[("r1", ME)] = _run()
    world.do.side_effect = lambda *_: world.runs.clear() or "done"

    assert await execute_task_run({}, "r1") == "done"
    world.look.assert_not_awaited()
