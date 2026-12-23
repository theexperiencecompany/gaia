"""The Inbox desk and the app learner as tasks: opened once, never revived, and never losing their place."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from datetime import UTC, date, datetime
from unittest.mock import AsyncMock, patch

from langchain_core.runnables import RunnableConfig
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeIntegration, MakeUser
from tests.contracts.postgres.task_world import DAY, ME, MINUTE, World

from app.agents.tools.inbox_desk_tools import record_inbox_desk_progress
from app.constants.task_work import InboxDeskAsk
from app.constants.tasks import TaskDocumentKind
from app.constants.triggers import INTEGRATION_CONNECTED_TRIGGER
from app.db.repositories.task_events import task_event_repository
from app.db.repositories.tasks import task_repository
from app.models.app_event_models import AppEvent
from app.models.integration_event_models import IntegrationConnectedPayload
from app.models.task_models import DeskProgress, TaskDocument
from app.services.canvas_markdown import canvas_problems
from app.services.tasks import desk, learner
from app.services.tasks.desk import INBOX_DESK_REF, follow_the_brief, provision_inbox_desk
from app.services.tasks.engine.hearing import hear
from app.services.tasks.engine.prompt import brief_run
from app.services.tasks.learner import APP_LEARNER_REF, provision_app_learner

GITHUB = IntegrationConnectedPayload(
    integration_id="github", integration_name="GitHub", gaia_account_id="acc_1", reconnected=False
)


@pytest.fixture
def pooled_connections() -> bool:
    return True


@pytest.fixture
async def world(
    pg_engine: AsyncEngine, make_user: MakeUser, make_integration: MakeIntegration
) -> World:
    await make_user(ME)
    # The present: provisioning reads the real clock.
    here = World(pg_engine, datetime.now(UTC))
    await here.move_to(here.zone)
    await make_integration("gmail")
    return here


@pytest.fixture(autouse=True)
def paying() -> Iterator[AsyncMock]:
    """Make the user a paying one with Gmail connected."""
    is_paid = AsyncMock(return_value=True)
    with (
        patch.object(desk, "is_paid", is_paid),
        patch.object(learner, "is_paid", is_paid),
        patch.object(desk, "get_connected_integration_ids", AsyncMock(return_value={"gmail"})),
        patch.object(desk, "capture"),
        patch.object(learner, "capture"),
    ):
        yield is_paid


async def _desk() -> TaskDocument:
    found = await task_repository.latest_about(ME, INBOX_DESK_REF)
    assert found is not None
    return found


async def test_ten_provisionings_at_once_open_one_desk_that_runs_each_morning(world: World) -> None:
    await asyncio.gather(*(provision_inbox_desk(ME) for _ in range(10)))
    assert len(await task_repository.list_open(ME, limit=50)) == 1
    opened = await _desk()
    trigger = await world.trigger(opened.id)
    assert trigger.next_fire_at is not None
    assert world.now < trigger.next_fire_at <= world.now + DAY + MINUTE
    notes = {note.kind: note.body for note in await task_repository.notes(opened.id)}
    assert canvas_problems(notes[TaskDocumentKind.CANVAS]) == []
    assert notes[TaskDocumentKind.OBSERVATIONS].startswith("# Observations")


async def test_a_desk_the_user_finished_is_never_opened_again(world: World) -> None:
    await provision_inbox_desk(ME)
    await world.change((await _desk()).id, is_done=True)
    await provision_inbox_desk(ME)
    assert await task_repository.list_open(ME, limit=50) == []


async def test_a_desk_the_user_switched_off_stays_off(world: World) -> None:
    await provision_inbox_desk(ME)
    opened = await _desk()
    await world.change(opened.id, is_paused=True)
    await provision_inbox_desk(ME)
    assert (await _desk()).paused_at is not None
    assert (await world.trigger(opened.id)).next_fire_at is None


async def test_no_plan_means_no_desk(world: World, paying: AsyncMock) -> None:
    paying.return_value = False
    await provision_inbox_desk(ME)
    assert await task_repository.latest_about(ME, INBOX_DESK_REF) is None


async def test_the_desk_moves_with_the_brief_unless_the_user_gave_it_a_time(world: World) -> None:
    await provision_inbox_desk(ME)
    opened = await _desk()
    before = (await world.trigger(opened.id)).cron
    assert before is not None
    await follow_the_brief(ME, before, "0 5 * * *")
    assert (await world.trigger(opened.id)).cron == "0 5 * * *"
    await follow_the_brief(ME, before, "0 11 * * *")
    assert (await world.trigger(opened.id)).cron == "0 5 * * *"


async def test_a_cursor_never_goes_back_and_a_question_keeps_its_first_day(world: World) -> None:
    await provision_inbox_desk(ME)
    opened = await _desk()
    [ask, *_] = InboxDeskAsk
    monday, friday = date(2027, 1, 4), date(2027, 1, 8)
    await asyncio.gather(
        *(
            task_repository.note_desk_progress(opened.id, DeskProgress(processed_at={"a": at}))
            for at in (300, 100, 200)
        )
    )
    await task_repository.note_desk_progress(opened.id, DeskProgress(asked={ask: monday}))
    await task_repository.note_desk_progress(
        opened.id, DeskProgress(asked={ask: friday}, processed_at={"b": 7})
    )
    made = await task_repository.desk_progress(opened.id)
    assert made == DeskProgress(processed_at={"a": 300, "b": 7}, asked={ask: monday})


async def test_the_run_is_told_how_far_it_got_and_only_the_desk_keeps_a_cursor(
    world: World,
) -> None:
    await provision_inbox_desk(ME)
    opened, other = await _desk(), await world.make()
    me = RunnableConfig(configurable={"user_id": ME})
    said = await record_inbox_desk_progress.ainvoke(
        {"task_id": opened.id, "processed_at": {"acc_1": 1234}}, me
    )
    assert said.startswith("Recorded")
    refused = await record_inbox_desk_progress.ainvoke(
        {"task_id": other, "processed_at": {"acc_1": 1234}}, me
    )
    assert refused.startswith("Not recorded")
    trigger = await world.trigger(opened.id)
    assert trigger.next_fire_at is not None
    world.now = trigger.next_fire_at
    await world.tick()
    told = await brief_run(opened, await world.live(opened.id), [])
    assert "INBOX DESK" in told
    assert "acc_1: 1234" in told


async def _connects(connected: IntegrationConnectedPayload, key: str, now: datetime) -> None:
    """Send the connect's own event to whoever listens."""
    await hear(AppEvent(INTEGRATION_CONNECTED_TRIGGER, connected.model_dump(), key, ME), now)


async def _lessons() -> int:
    found = await task_repository.latest_about(ME, APP_LEARNER_REF)
    assert found is not None
    return len(await _events(found.id))


async def _events(task_id: str) -> list[object]:
    return list(
        await task_event_repository._scalars(
            text("SELECT event_key FROM task_events WHERE task_id = :id").bindparams(id=task_id)
        )
    )


async def test_the_first_connect_is_learned_from_once_whichever_way_it_arrives(
    world: World,
) -> None:
    await _connects(GITHUB, "c1", world.now)
    await asyncio.gather(*(provision_app_learner(ME, GITHUB) for _ in range(5)))
    await _connects(GITHUB, "c1", world.now)
    assert len(await task_repository.list_open(ME, limit=50)) == 1
    assert await _lessons() == 1


async def test_another_account_is_learned_and_the_same_one_again_only_after_days(
    world: World,
) -> None:
    await provision_app_learner(ME, GITHUB)
    second = GITHUB.model_copy(update={"gaia_account_id": "acc_2"})
    await _connects(second, "c2", world.now)
    await _connects(GITHUB, "c3", world.now + DAY)
    assert await _lessons() == 2
    await _connects(GITHUB, "c4", world.now + 6 * DAY)
    assert await _lessons() == 3


async def test_a_learner_the_user_finished_stays_finished(world: World) -> None:
    await provision_app_learner(ME, GITHUB)
    found = await task_repository.latest_about(ME, APP_LEARNER_REF)
    assert found is not None
    await world.change(found.id, is_done=True)
    await provision_app_learner(ME, GITHUB.model_copy(update={"gaia_account_id": "acc_9"}))
    assert await task_repository.list_open(ME, limit=50) == []
    assert await _lessons() == 1
