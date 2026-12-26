"""What stops a run before it spends anything, what is done about it, and what the run says."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeIntegration, MakeUser
from tests.contracts.postgres.task_world import DAY, ME, World
from tests.helpers import connect_postgres_app, present

from app.api.v1.middleware.tiered_rate_limiter import CostBudgetExceededException
from app.constants.briefing import DAILY_BRIEFING_TASK_KEY
from app.constants.tasks import RunCause
from app.constants.user_activity import ActivityStatus
from app.constants.waits import QUESTION_TTL, WaiterKind
from app.db.repositories.tasks import task_repository
from app.models.agent_config import AgentConfigurableView
from app.models.scheduler_models import DeactivationReason
from app.models.task_models import RunResult, TaskDocument, TaskRunDocument
from app.models.workflow_execution_models import RunEndReason
from app.services.question_service import ask_question, open_question_of
from app.services.tasks import talking
from app.services.tasks.clocks import spread_offset
from app.services.tasks.engine import checks
from app.services.tasks.engine.checks import refusal
from app.services.usage_heads_up import tasks_paused_notice
from app.utils.timezone import Timezone

NOW = datetime(2027, 1, 4, 3, 30, tzinfo=UTC)
BACK_AT = datetime(2027, 2, 1, tzinfo=UTC)


@dataclass
class Seams:
    paid: AsyncMock
    activity: AsyncMock
    budget: AsyncMock


@pytest.fixture(autouse=True)
def seams() -> Iterator[Seams]:
    """Let this user, and nobody else, have a plan, be here and have usage left."""
    seams = Seams(AsyncMock(), AsyncMock(), AsyncMock())
    seams.paid.side_effect = lambda user_id: user_id == ME
    seams.activity.side_effect = lambda user_id: (
        ActivityStatus.ACTIVE if user_id == ME else ActivityStatus.DORMANT
    )
    with (
        patch.object(checks, "is_paid", seams.paid),
        patch.object(checks, "activity_status_of", seams.activity),
        patch.object(checks, "enforce_cost_budget", seams.budget),
    ):
        yield seams


@pytest.fixture
async def world(
    pg_engine: AsyncEngine, make_user: MakeUser, make_integration: MakeIntegration
) -> World:
    await make_user(ME)
    for app in ("gmail", "slack", "notion"):
        await make_integration(app)
    here = World(pg_engine, NOW)
    await here.move_to("Asia/Kolkata")
    async with pg_engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO user_onboarding (user_id, completed, overlay_color, overlay_opacity)"
                " VALUES (:me, true, '', 0)"
            ),
            {"me": ME},
        )
    return here


async def _task(world: World, **fields: object) -> TaskDocument:
    task = await task_repository.get(await world.make(**fields), user_id=ME)
    return present(task)


def _run(task: TaskDocument, cause: RunCause = RunCause.SCHEDULE) -> TaskRunDocument:
    return TaskRunDocument(
        id="run-1",
        user_id=ME,
        task_id=task.id,
        cause=cause,
        status="running",
        started_at=NOW,
        lease_expires_at=NOW + DAY,
    )


def _skipped(reason: RunEndReason, summary: str, again_at: datetime | None = None) -> RunResult:
    return RunResult(
        status="skipped",
        end_reason=reason,
        changed_something=False,
        summary=summary,
        again_at=again_at,
    )


async def _why_off(task: TaskDocument) -> tuple[datetime | None, DeactivationReason | None]:
    stored = present(await task_repository.get(task.id, user_id=ME))
    return stored.paused_at, stored.pause_reason


async def test_nothing_in_the_way_lets_it_run_on_the_metered_allowance(
    world: World, seams: Seams
) -> None:
    task = await _task(world)

    assert await refusal(task, _run(task), NOW) is None

    seams.budget.assert_awaited_once_with(ME, feature_key="chat_messages")
    assert await _why_off(task) == (None, None)


@pytest.mark.parametrize("cause", [RunCause.EVENT, RunCause.WEBHOOK])
async def test_a_run_started_from_outside_spends_the_smaller_allowance(
    world: World, seams: Seams, cause: RunCause
) -> None:
    task = await _task(world)

    await refusal(task, _run(task, cause), NOW)

    seams.budget.assert_awaited_once_with(ME, feature_key="event_task_runs")


async def test_without_a_plan_it_is_switched_off_until_there_is_one(
    world: World, seams: Seams
) -> None:
    task = await _task(world)
    seams.paid.side_effect = lambda _user: False

    assert await refusal(task, _run(task), NOW) == _skipped(
        RunEndReason.UNPAID, "Skipped: tasks need an active subscription"
    )
    assert await _why_off(task) == (NOW, DeactivationReason.SUBSCRIPTION_LAPSED)
    seams.budget.assert_not_awaited()


async def test_for_someone_who_left_it_is_switched_off_but_a_brief_decides_for_itself(
    world: World, seams: Seams
) -> None:
    task, brief = await _task(world), await _task(world)
    seams.activity.side_effect = lambda _user: ActivityStatus.DORMANT

    assert await refusal(task, _run(task), NOW) == _skipped(
        RunEndReason.OWNER_DORMANT, "Skipped: paused while you are away from GAIA"
    )
    assert await _why_off(task) == (NOW, DeactivationReason.USER_DORMANT)
    of_gaia = brief.model_copy(update={"system_key": DAILY_BRIEFING_TASK_KEY})
    assert await refusal(of_gaia, _run(brief), NOW) is None


async def _asked(task: TaskDocument) -> datetime:
    """Leave a question of the task's last run open; return when it was asked."""
    run = AgentConfigurableView(
        execution_mode="background",
        task_run_id="run",
        active_task_id=task.id,
        conversation_id=await talking.open_chat(ME, task.id),
        user_id=ME,
    )
    return present(await ask_question(run, ME, "Which one?", about="the seat")).created_at


async def test_one_that_asked_waits_for_the_answer_until_the_question_lapses(world: World) -> None:
    task = await _task(world)
    asked_at = await _asked(task)

    assert await refusal(task, _run(task), asked_at) == _skipped(
        RunEndReason.AWAITING_ANSWER,
        "Skipped: the last run is waiting for your answer",
        again_at=asked_at + QUESTION_TTL + spread_offset(task.id),
    )
    assert await refusal(task, _run(task, RunCause.RESUME), asked_at) is None
    assert await open_question_of(ME, WaiterKind.TASK, task.id) is not None


async def test_a_question_that_held_it_long_enough_gives_way_to_its_next_run(world: World) -> None:
    task = await _task(world)
    asked_at = await _asked(task)

    assert await refusal(task, _run(task), asked_at + QUESTION_TTL) is None
    assert await open_question_of(ME, WaiterKind.TASK, task.id) is None


async def test_starting_it_yourself_moves_past_its_own_question_only(world: World) -> None:
    task, other = await _task(world), await _task(world)
    for asker in (task, other):
        await _asked(asker)

    assert await refusal(task, _run(task, RunCause.MANUAL), NOW) is None

    assert await open_question_of(ME, WaiterKind.TASK, task.id) is None
    assert await open_question_of(ME, WaiterKind.TASK, other.id) is not None


async def test_it_waits_for_a_user_still_setting_up_unless_they_started_it(world: World) -> None:
    task = await _task(world)
    async with world.db.begin() as connection:
        await connection.execute(text("UPDATE user_onboarding SET completed = false"))

    assert await refusal(task, _run(task), NOW) == _skipped(
        RunEndReason.ONBOARDING_INCOMPLETE,
        "Skipped: waiting for you to finish setting up GAIA",
    )
    assert await refusal(task, _run(task, RunCause.MANUAL), NOW) is None


@pytest.mark.parametrize(
    ("gmail", "why"),
    [
        ("expired", DeactivationReason.INTEGRATION_EXPIRED),
        (None, DeactivationReason.INTEGRATION_NEVER_CONNECTED),
    ],
)
async def test_an_app_it_needs_that_is_gone_switches_it_off_and_is_named(
    world: World, gmail: str | None, why: DeactivationReason
) -> None:
    task = await _task(world, app_ids=["gmail", "slack", "notion"])
    await connect_postgres_app(world.db, ME, "slack")
    if gmail is not None:
        await connect_postgres_app(world.db, ME, "gmail", gmail)

    assert await refusal(task, _run(task), NOW) == _skipped(
        RunEndReason.NOT_CONNECTED, "Skipped: gmail, notion is not connected"
    )
    assert await _why_off(task) == (NOW, why)


async def _notices(world: World) -> list[tuple[str, str]]:
    async with world.db.connect() as connection:
        rows = await connection.execute(
            text("SELECT user_id, payload -> 'tell' ->> 'id' FROM outbox WHERE effect = 'tell'")
        )
        return [(str(user), str(tell)) for user, tell in rows]


async def test_out_of_usage_it_waits_for_the_reset_and_the_user_is_told_once(
    world: World, seams: Seams
) -> None:
    first, second = await _task(world), await _task(world)
    seams.budget.side_effect = CostBudgetExceededException("chat_messages", reset_time=BACK_AT)

    refused = [await refusal(task, _run(task), NOW) for task in (first, second)]

    assert refused == [
        _skipped(
            RunEndReason.COST_BUDGET,
            "Skipped: you are out of AI usage for now",
            again_at=BACK_AT + spread_offset(task.id),
        )
        for task in (first, second)
    ]
    said = tasks_paused_notice(ME, BACK_AT, Timezone.parse("Asia/Kolkata"))
    assert await _notices(world) == [(ME, said.id)]


async def test_the_reset_is_named_on_the_users_own_calendar(world: World, seams: Seams) -> None:
    task = await _task(world)
    late = datetime(2027, 1, 31, 20, tzinfo=UTC)
    seams.budget.side_effect = CostBudgetExceededException("chat_messages", reset_time=late)

    await refusal(task, _run(task), NOW)

    async with world.db.connect() as connection:
        day = await connection.scalar(
            text("SELECT payload #>> '{tell,facts,0,resets_on}' FROM outbox WHERE effect = 'tell'")
        )
    assert day == "February 1"


async def test_a_brief_out_of_usage_says_nothing(world: World, seams: Seams) -> None:
    task = await _task(world)
    seams.budget.side_effect = CostBudgetExceededException("chat_messages", reset_time=BACK_AT)
    brief = task.model_copy(update={"system_key": DAILY_BRIEFING_TASK_KEY})

    refused = present(await refusal(brief, _run(task), NOW))

    assert refused.end_reason is RunEndReason.COST_BUDGET
    assert await _notices(world) == []


async def test_a_wall_with_no_end_fails_by_the_tasks_id(world: World, seams: Seams) -> None:
    task = await _task(world)
    seams.budget.side_effect = CostBudgetExceededException("chat_messages")

    with pytest.raises(
        ValueError, match=f"^usage ran out for {task.id} without saying when it is back$"
    ):
        await refusal(task, _run(task), NOW + DAY)


async def test_a_user_deleted_meanwhile_fails_by_their_id(world: World, seams: Seams) -> None:
    task = await _task(world)
    seams.budget.side_effect = CostBudgetExceededException("chat_messages", reset_time=BACK_AT)

    with (
        patch.object(checks.user_repository, "get", AsyncMock(return_value=None)),
        pytest.raises(LookupError, match=f"^user {ME} is gone$"),
    ):
        await refusal(task, _run(task, RunCause.MANUAL), NOW)
