"""GAIA's own tasks (the briefs), and what the user hears when a task cannot be done."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.contracts.postgres.task_world import DAY, HARMFUL, HARMLESS, HOUR, ME, MINUTE, OK, World
from tests.helpers import at, present, unchecked

from app.constants.brief_slots import BRIEF_QUEUE, SCOUT_QUEUE
from app.constants.briefing import DAILY_BRIEFING_TASK_KEY, WEEKLY_DIGEST_TASK_KEY
from app.constants.scouts import REFRESH_SCOUTS_TASK, SCOUT_REFRESH_LEAD
from app.db.repositories.task_triggers import task_trigger_repository
from app.db.repositories.tasks import task_repository
from app.models.scheduler_models import DeactivationReason
from app.models.task_models import RunResult, TaskTriggerDocument
from app.models.workflow_execution_models import RunEndReason, RunMode
from app.services.system_workflows import registry
from app.services.system_workflows.behaviour import RunAhead, SystemWorkflowBehaviour
from app.services.system_workflows.registry import RUNS_AHEAD
from app.services.system_workflows.runs import SYSTEM_RUNS
from app.services.tasks.engine import pipelines
from app.services.tasks.engine.pausing import pause_for
from app.services.tasks.engine.pipelines import do_the_work, start_ahead
from app.utils.occurrence import occurrence_stamp
from app.utils.redis_utils import RedisPoolManager

DAILY = {"kind": "schedule", "cron": "0 9 * * *"}
HOURLY = {"kind": "schedule", "cron": "0 * * * *"}


@pytest.fixture
def pooled_connections() -> bool:
    return True


@pytest.fixture
async def world(pg_engine: AsyncEngine, make_user: MakeUser) -> World:
    await make_user(ME)
    here = World(pg_engine, datetime(2027, 1, 4, 0, 30, tzinfo=UTC))
    await here.move_to(here.zone)
    return here


async def _brief(world: World, key: str = DAILY_BRIEFING_TASK_KEY) -> str:
    task = await world.make(DAILY, title="Daily briefing", delivery="silent")
    async with world.db.begin() as connection:
        await connection.execute(
            text("UPDATE tasks SET system_key = :key, origin = 'system' WHERE id = :id"),
            {"key": key, "id": task},
        )
    return task


async def _owed(world: World, effect: str) -> list[dict[str, object]]:
    async with world.db.connect() as connection:
        rows = await connection.execute(
            text("SELECT payload FROM outbox WHERE effect = :effect ORDER BY created_at, id"),
            {"effect": effect},
        )
        return [dict(row[0]) for row in rows]


async def _due_briefs(world: World) -> list[TaskTriggerDocument]:
    return [await world.trigger(await _brief(world))]


async def _bad_news(world: World) -> list[dict[str, object]]:
    return [at(owed, "tell", "facts", 0) for owed in await _owed(world, "tell")]


async def test_a_brief_runs_its_pipeline_and_not_the_agent(world: World) -> None:
    task = await task_repository.get(await _brief(world), user_id=ME)
    write_it = AsyncMock(return_value="Sent your brief")
    agent = AsyncMock()
    assert task is not None
    with (
        patch.dict(SYSTEM_RUNS, {DAILY_BRIEFING_TASK_KEY: write_it}),
        patch.object(pipelines, "do_with_agent", agent),
    ):
        result = await do_the_work(task, unchecked(None), [])
    write_it.assert_awaited_once_with(ME)
    agent.assert_not_awaited()
    assert result is not None
    assert (result.status, result.summary, present(result.run_mode).value) == (
        "success",
        "Sent your brief",
        "system",
    )


async def test_a_users_task_is_done_by_the_agent_with_its_run_and_what_started_it(
    world: World,
) -> None:
    task = await task_repository.get(await world.make(), user_id=ME)
    assert task is not None
    done = AsyncMock(return_value=OK)

    with patch.object(pipelines, "do_with_agent", done):
        result = await do_the_work(task, unchecked("the run"), unchecked(["an email"]))

    assert result is OK
    done.assert_awaited_once_with(task, "the run", ["an email"])


async def test_a_brief_waits_in_its_own_line_and_a_users_task_in_the_shared_one(
    world: World,
) -> None:
    await _brief(world)
    await world.make(DAILY)
    await world.live_through(DAY)
    assert sorted(str(owed["queue"]) for owed in await _owed(world, "task_run")) == sorted(
        [BRIEF_QUEUE, "None"]
    )


async def test_the_work_before_a_brief_is_queued_for_a_quarter_hour_before_it(world: World) -> None:
    task = await _brief(world)
    due = (await world.trigger(task)).next_fire_at
    assert due is not None
    queued = AsyncMock()
    with (
        patch.object(pipelines, "enqueue_worker_job", queued),
        patch.object(RedisPoolManager, "get_pool", AsyncMock()) as pool,
    ):
        assert await start_ahead(due - SCOUT_REFRESH_LEAD - 2 * HOUR) == 0
        assert await start_ahead(due - SCOUT_REFRESH_LEAD - 30 * MINUTE) == 1
        assert await start_ahead(due - SCOUT_REFRESH_LEAD) == 0
        await world.change(task, is_paused=True)
        assert await start_ahead(due - SCOUT_REFRESH_LEAD - 30 * MINUTE) == 0
    [call] = queued.await_args_list
    trigger, stamp = (await world.trigger(task)).id, occurrence_stamp(due)
    assert call.args == (pool.return_value, REFRESH_SCOUTS_TASK, ME, trigger, stamp)
    assert call.kwargs["_job_id"] == f"{REFRESH_SCOUTS_TASK}:{trigger}:{stamp}"
    assert call.kwargs["_queue_name"] == SCOUT_QUEUE
    assert call.kwargs["_defer_until"] == due - SCOUT_REFRESH_LEAD


async def test_a_look_counts_what_it_queued_and_not_what_was_queued_before(world: World) -> None:
    [first] = await _due_briefs(world)
    second = first.model_copy(update={"id": "another", "user_id": "someone"})
    with (
        patch.object(
            task_trigger_repository, "due_between", AsyncMock(return_value=[first, second])
        ),
        patch.object(RedisPoolManager, "get_pool", AsyncMock()),
        patch.object(pipelines, "enqueue_worker_job", AsyncMock()) as queued,
        patch.dict(RUNS_AHEAD, clear=True) as ahead,
    ):
        ahead[DAILY_BRIEFING_TASK_KEY] = RunAhead("refresh", "queue", HOUR)
        assert await start_ahead(world.now) == 2
        queued.side_effect = [None, AsyncMock()]
        assert await start_ahead(world.now) == 1


async def test_a_brief_due_at_no_time_fails_by_its_triggers_id(world: World) -> None:
    [due] = await _due_briefs(world)
    broken = due.model_copy(update={"next_fire_at": None})
    with (
        patch.object(task_trigger_repository, "due_between", AsyncMock(return_value=[broken])),
        pytest.raises(ValueError, match=f"^trigger {due.id} came back as due with no time$"),
    ):
        await start_ahead(world.now)


@pytest.mark.parametrize(
    ("key", "lets_go"), [(DAILY_BRIEFING_TASK_KEY, True), (WEEKLY_DIGEST_TASK_KEY, False)]
)
async def test_switching_the_daily_brief_off_sends_what_it_was_holding(
    world: World, key: str, lets_go: bool
) -> None:
    task = await task_repository.get(await _brief(world, key), user_id=ME)
    assert task is not None
    release = AsyncMock()
    behaviour = registry.behaviour_of(key)
    held = behaviour.on_switched_off is not None
    assert held is lets_go
    changed = SystemWorkflowBehaviour(on_switched_off=release if held else None)
    with patch.dict(registry._BEHAVIOURS, {key: changed}):
        await pause_for(task, DeactivationReason.SUBSCRIPTION_LAPSED, world.now)
    assert release.await_count == int(lets_go)


async def test_a_task_that_fails_after_all_its_tries_says_so_once(world: World) -> None:
    task = await world.make(
        {"kind": "at", "run_at": (world.now + HOUR).isoformat()}, title="Book it"
    )
    await world.live_through(DAY, result=HARMLESS)
    assert len(await world.runs(task)) == 3
    [news] = await _bad_news(world)
    assert (news["title"], news["after"], news["attempts"]) == ("Book it", "stopped", 3)


async def test_an_hourly_task_that_stays_broken_says_so_once_until_it_works_again(
    world: World,
) -> None:
    await world.make(HOURLY)
    await world.live_through(6 * HOUR, result=HARMFUL)
    [news] = await _bad_news(world)
    assert news["after"] == "next_occurrence"
    await world.live_through(2 * HOUR, result=OK)
    await world.live_through(3 * HOUR, result=HARMFUL)
    assert len(await _bad_news(world)) == 2


@pytest.mark.parametrize(
    "ending",
    [
        OK,
        RunResult(status="stopped", end_reason=RunEndReason.STOPPED_BY_USER),
        RunResult(status="skipped", end_reason=RunEndReason.UNPAID, changed_something=False),
    ],
)
async def test_nothing_is_said_when_it_worked_or_the_user_stopped_it(
    world: World, ending: RunResult
) -> None:
    await world.make(DAILY)
    await world.live_through(2 * DAY, result=ending)
    assert await _bad_news(world) == []


async def test_a_brief_that_fails_is_not_told_as_a_broken_task(world: World) -> None:
    await _brief(world)
    await world.live_through(2 * DAY, result=HARMFUL)
    assert await _bad_news(world) == []


async def test_a_change_that_will_be_tried_again_is_not_bad_news_yet(world: World) -> None:
    world.web.put("https://shop.example/", "<b>$120</b>")
    task = await world.watch(
        sentence="tell me when it is under $100",
        template="threshold",
        source={
            "rung": "page",
            "label": "Desk",
            "url": "https://shop.example/",
            "reads": "$120",
        },
        condition={"direction": "below", "value": 100},
        every_minutes=60,
        body="Then draft a message to my flatmate about it",
    )
    world.web.put("https://shop.example/", "<b>$80</b>")
    await world.live_through(HOUR + timedelta(minutes=5), result=HARMLESS)
    runs = {run.run_mode: run for run in await world.runs(task)}
    assert runs.keys() == {RunMode.SYSTEM, RunMode.AGENT}
    assert runs[RunMode.SYSTEM].summary == "Desk: $80 (was $120)"
    assert runs[RunMode.AGENT].status == "failed"
    assert await _bad_news(world) == []
    async with world.db.begin() as connection:
        # Here both have one timestamp; in real life the check is over seconds before the work starts.
        await connection.execute(
            text(
                "UPDATE task_runs SET started_at = started_at - interval '5 seconds'"
                " WHERE run_mode = 'system'"
            )
        )
    await world.live_through(12 * HOUR, result=HARMLESS)
    assert len(await _bad_news(world)) == 1
