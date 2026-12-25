"""When a failed task is told to its user: once for a run of failures, and only when it is news."""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import patch

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.contracts.postgres.task_world import HOUR, ME, MINUTE, OK, World
from tests.helpers import at

from app.constants.briefing import DAILY_BRIEFING_TASK_KEY
from app.constants.tasks import TaskAssignee
from app.db.repositories.task_runs import task_run_repository
from app.db.repositories.tasks import task_repository
from app.models.notification.notification_models import notification_id
from app.models.task_models import RunResult, TaskDocument, TaskRunDocument
from app.models.workflow_execution_models import RunEndReason
from app.services.tasks.engine import failing
from app.services.tasks.engine.failing import owe_the_bad_news
from shared.py.ids import new_object_id

NOW = datetime(2027, 1, 4, 3, 30, tzinfo=UTC)
FAILED = RunResult(status="failed", end_reason=RunEndReason.AGENT_ERROR)


@pytest.fixture
async def world(pg_engine: AsyncEngine, make_user: MakeUser) -> World:
    await make_user(ME)
    return World(pg_engine, NOW)


async def _task(**fields: object) -> TaskDocument:
    return await task_repository.create(
        TaskDocument.model_validate(
            {
                "id": new_object_id(),
                "user_id": ME,
                "title": "Morning mail",
                "assignee": TaskAssignee.GAIA,
                **fields,
            }
        )
    )


async def _ran(world: World, task: TaskDocument, status: str, attempt: int = 1) -> TaskRunDocument:
    """Keep one run of the task that ended with status, a minute after the one before."""
    world.now += MINUTE
    return await task_run_repository.create(
        TaskRunDocument.model_validate(
            {
                "id": new_object_id(),
                "user_id": ME,
                "task_id": task.id,
                "cause": "schedule",
                "status": status,
                "attempt": attempt,
                "started_at": world.now,
                "completed_at": world.now,
                "end_reason": {"failed": "agent_error", "skipped": "unpaid"}.get(status),
            }
        )
    )


async def _told(world: World) -> list[dict[str, object]]:
    """Return the messages owed about failures, oldest first."""
    async with world.db.connect() as connection:
        rows = await connection.execute(
            text("SELECT user_id, payload -> 'tell' FROM outbox WHERE effect = 'tell' ORDER BY seq")
        )
        told = [(str(user), dict(tell)) for user, tell in rows]
    assert {user for user, _ in told} <= {ME}
    return [tell for _, tell in told]


async def test_a_failure_is_told_with_what_failed_and_where_to_look(world: World) -> None:
    task = await _task()
    run = await _ran(world, task, "failed")

    await owe_the_bad_news(task, run, FAILED, runs_again=True)

    [tell] = await _told(world)
    assert (tell["id"], tell["user_id"]) == (notification_id(ME, "task_failed", run.id), ME)
    assert (tell["source"], tell["type"]) == ("background_job", "error")
    assert tell["links"] == [{"purpose": "open_task", "name": None, "url": f"/tasks/{task.id}"}]
    assert tell["details"] == {"kind": "task", "task_id": task.id}
    fact = at(tell, "facts", 0)
    assert (fact["title"], fact["after"], fact["attempts"]) == (
        "Morning mail",
        "next_occurrence",
        1,
    )


@pytest.mark.parametrize(
    ("before", "is_told"),
    [
        ([], True),
        (["success"], True),
        (["failed"], False),
        (["failed", "skipped"], False),
        pytest.param(["failed", *["skipped"] * 25], False, id="failed then skipped 25 times"),
        (["failed", "success"], True),
        (["success", "failed"], False),
    ],
    ids=lambda case: " then ".join(case) if isinstance(case, list) else None,
)
async def test_a_task_that_keeps_failing_says_so_once(
    world: World, before: list[str], is_told: bool
) -> None:
    task = await _task()
    for status in before:
        await _ran(world, task, status)

    await owe_the_bad_news(task, await _ran(world, task, "failed"), FAILED, runs_again=True)

    assert bool(await _told(world)) is is_told


async def test_the_tries_of_one_run_are_one_failure(world: World) -> None:
    task = await _task()
    await _ran(world, task, "success")
    for attempt in (1, 2):
        await _ran(world, task, "failed", attempt)
    last = await _ran(world, task, "failed", 3)

    await owe_the_bad_news(task, last, FAILED, runs_again=False)

    [tell] = await _told(world)
    fact = at(tell, "facts", 0)
    assert (fact["after"], fact["attempts"]) == ("stopped", 3)


async def test_only_so_many_runs_are_read_to_tell(world: World) -> None:
    task = await _task()
    await _ran(world, task, "failed")

    with patch.object(failing, "_LOOK_BACK", 1):
        await owe_the_bad_news(task, await _ran(world, task, "failed"), FAILED, runs_again=True)

    assert len(await _told(world)) == 1


@pytest.mark.parametrize(
    "result",
    [OK, RunResult(status="failed", end_reason=RunEndReason.STOPPED)],
    ids=["it worked", "the user stopped it"],
)
async def test_what_is_no_failure_is_not_told(world: World, result: RunResult) -> None:
    task = await _task()

    await owe_the_bad_news(task, await _ran(world, task, "failed"), result, runs_again=True)

    assert await _told(world) == []


@pytest.mark.parametrize(
    "columns", [{"paused_at": NOW}, {"completed_at": NOW}, {"system_key": DAILY_BRIEFING_TASK_KEY}]
)
async def test_one_nobody_waits_for_or_that_tells_it_itself_is_silent(
    world: World, columns: dict[str, object]
) -> None:
    task = await _task(**columns)

    await owe_the_bad_news(task, await _ran(world, task, "failed"), FAILED, runs_again=True)

    assert await _told(world) == []


async def test_a_failure_with_more_news_already_waiting_is_not_told_yet(world: World) -> None:
    other = await world.make({"kind": "schedule", "cron": "0 9 * * *"})
    waiting = await world.make({"kind": "schedule", "cron": "0 9 * * *"})
    assert await world.mail(await world.listen(waiting), "mail-1", not_before=NOW + HOUR)

    for task_id in (waiting, other):
        task = await task_repository.get(task_id, user_id=ME)
        assert task is not None
        await owe_the_bad_news(task, await _ran(world, task, "failed"), FAILED, runs_again=True)

    assert [tell["details"] for tell in await _told(world)] == [{"kind": "task", "task_id": other}]


async def test_a_run_that_took_over_the_events_of_failed_ones_counts_their_tries(
    world: World,
) -> None:
    task = await _task()
    run = await _ran(world, task, "failed")
    async with world.db.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO task_events (id, user_id, task_id, event_key, payload, received_at,"
                " ready_at, run_id, tries) VALUES (:id, :me, :task, 'k', '{}', :now, :now, :run, 4)"
            ),
            {"id": new_object_id(), "me": ME, "task": task.id, "now": NOW, "run": run.id},
        )

    await owe_the_bad_news(task, run, FAILED, runs_again=False)

    [tell] = await _told(world)
    assert at(tell, "facts", 0, "attempts") == 4
