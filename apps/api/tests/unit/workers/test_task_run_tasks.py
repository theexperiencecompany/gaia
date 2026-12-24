"""The jobs a task's run is done by: which run is carried out, and when its playbook is looked at."""

from collections.abc import Iterator
from datetime import UTC, datetime
from functools import partial
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock, patch

import pytest

from app.agents.core.background.todo_run import PausedTodoRun
from app.constants.tasks import RunCause
from app.models.task_models import TaskRunDocument
from app.models.workflow_execution_models import RecordedCall, RunMode
from app.services.tasks.engine.agent import go_on_with_agent
from app.services.tasks.engine.pipelines import do_the_work
from app.workers.tasks import task_run_tasks
from app.workers.tasks.task_run_tasks import continue_task_run, execute_task_run
from shared.py.analytics.catalog.attribution import Actor, Trigger
from shared.py.analytics.context import current_analytics_context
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
    seams = SimpleNamespace(runs={}, look=AsyncMock(), done=[], gone=False)

    async def _get(run_id: str, *, user_id: str) -> TaskRunDocument | None:
        return seams.runs.get((run_id, user_id))

    async def _get_any(run_id: str) -> TaskRunDocument | None:
        return await _get(run_id, user_id=ME)

    async def _do(*told: object) -> str:
        """Carry the run out, keeping what was asked and on whose behalf."""
        at = current_analytics_context()
        assert at is not None
        *who, work = told
        if isinstance(work, partial):
            work = (work.func, *work.args)
        seams.done.append((who, work, at.attribution.actor, at.attribution.trigger))
        if seams.gone:
            seams.runs.clear()
        return "done"

    repository = SimpleNamespace(get_any=_get_any, get=_get)
    with (
        patch.object(task_run_tasks, "task_run_repository", repository),
        patch.object(task_run_tasks, "enqueue_learning", seams.look),
        patch.object(task_run_tasks, "carry_out", _do),
        patch.object(task_run_tasks, "carry_on", _do),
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
    assert world.done == [
        (["r1", ME], (go_on_with_agent, PAUSED), Actor.AGENT, Trigger.SCHEDULE)
        if goes_on
        else (["r1"], do_the_work, Actor.AGENT, Trigger.SCHEDULE)
    ]
    assert [call.args for call in world.look.await_args_list] == ([("r1",)] if is_looked_at else [])


@pytest.mark.parametrize("goes_on", [False, True])
async def test_a_run_that_is_gone_is_not_done(world: SimpleNamespace, goes_on: bool) -> None:
    done = await (continue_task_run({}, PAUSED) if goes_on else execute_task_run({}, "r1"))

    assert done == "run deleted"
    assert world.done == []
    world.look.assert_not_awaited()


async def test_a_run_deleted_while_it_was_done_has_nothing_to_look_at(
    world: SimpleNamespace,
) -> None:
    world.runs[("r1", ME)] = _run()
    world.gone = True

    assert await execute_task_run({}, "r1") == "done"
    world.look.assert_not_awaited()
