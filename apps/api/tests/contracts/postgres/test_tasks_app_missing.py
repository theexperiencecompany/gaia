"""An app a task needs that the user would rather not connect: what they say instead changes the task."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeIntegration, MakeUser
from tests.contracts.postgres.task_world import ME, MINUTE, World
from tests.helpers import connect_postgres_app, present

from app.constants.tasks import RunCause, TaskNeed, TaskState
from app.db.repositories.task_events import task_event_repository
from app.db.repositories.tasks import task_repository
from app.models.agent_config import AgentConfigurableView
from app.models.task_ask_models import LinkAnswer
from app.models.task_models import TaskAnswer
from app.schemas.tasks import LinkAnswerRequest
from app.services.question_service import ask_question
from app.services.tasks import reading, talking
from app.services.tasks.ask_cards import answer_card
from app.services.tasks.engine.circumstances import app_lost
from app.utils.errors import AppError
from shared.py.analytics.catalog.attribution import Trigger
from shared.py.analytics.context import analytics_context, worker_context

DAILY = {"kind": "schedule", "cron": "0 9 * * *"}
INSTEAD = LinkAnswerRequest(answer=LinkAnswer.SAY, words="Post it on Slack instead")


@pytest.fixture
async def world(
    pg_engine: AsyncEngine, make_user: MakeUser, make_integration: MakeIntegration
) -> World:
    await make_user(ME)
    for app in ("gmail", "slack"):
        await make_integration(app)
        await connect_postgres_app(pg_engine, ME, app)
    return World(pg_engine, datetime.now(UTC))


@pytest.fixture(autouse=True)
def as_a_user() -> Iterator[None]:
    with analytics_context(worker_context(Trigger.INTERACTIVE)):
        yield


async def _signed_out(world: World) -> str:
    task = await world.make(DAILY, title="Post the numbers", app_ids=["gmail"])
    await connect_postgres_app(world.db, ME, "gmail", "expired")
    await app_lost(ME, "gmail", "acct", is_primary=True, is_last=True)
    return task


async def test_naming_something_else_wakes_the_task_with_those_words(world: World) -> None:
    task = await _signed_out(world)
    shown = await reading.get_task(ME, task)
    assert (shown.state, shown.needs) == (TaskState.PAUSED, TaskNeed.RECONNECT)

    assert await answer_card(ME, task, INSTEAD, "UTC") is False

    going_on = await reading.get_task(ME, task)
    assert (going_on.state, going_on.needs, going_on.ask) == (TaskState.RUNNING, None, None)
    assert present(present(await task_repository.get(task, user_id=ME)).last_answer).words == (
        INSTEAD.words
    )
    world.now = datetime.now(UTC) + MINUTE
    await world.tick()
    run = await world.live(task)
    [event] = await task_event_repository.of_run(run.id)
    told = TaskAnswer.model_validate(event.payload)
    assert run.cause is RunCause.RESUME
    assert present(told.answered).words == INSTEAD.words
    assert present(INSTEAD.words) in told.note


async def test_it_asks_for_the_app_again_when_the_task_still_needs_it(world: World) -> None:
    task = await _signed_out(world)
    await answer_card(ME, task, INSTEAD, "UTC")
    world.now = datetime.now(UTC) + MINUTE
    await world.tick()
    await world.play(task)
    assert (await reading.get_task(ME, task)).needs is TaskNeed.RECONNECT


async def test_only_words_answer_it_and_only_while_an_app_is_missing(world: World) -> None:
    task, fine = await _signed_out(world), await world.make(DAILY, app_ids=["slack"])
    for card, answer in (
        (task, LinkAnswerRequest(answer=LinkAnswer.YES)),
        (task, LinkAnswerRequest(answer=LinkAnswer.DROP)),
        (fine, INSTEAD),
    ):
        with pytest.raises(AppError):
            await answer_card(ME, card, answer, "UTC")


async def test_a_run_that_asked_for_an_app_goes_on_with_the_words(world: World) -> None:
    task = await world.make(title="File the receipts")
    run = AgentConfigurableView(
        execution_mode="background",
        task_run_id="run",
        active_task_id=task,
        conversation_id=await talking.open_chat(ME, task),
        stream_id="stream",
        user_id=ME,
    )
    await ask_question(
        run, ME, "Can you connect Google Drive?", about="Drive", connects_integration="googledrive"
    )
    ask = present((await reading.get_task(ME, task)).ask)
    assert (ask.kind, ask.connects_name) == (TaskNeed.CONNECT, "Google Drive")
    assert ask.ways.buttons[0].label == "Connect Google Drive"
    assert ask.ways.field is not None

    await answer_card(
        ME, task, LinkAnswerRequest(answer=LinkAnswer.SAY, words="They are in Slack"), "UTC"
    )
    assert (await reading.get_task(ME, task)).ask is None
