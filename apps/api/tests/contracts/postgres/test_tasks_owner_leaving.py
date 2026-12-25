"""Someone deletes their account: their tasks do nothing while it waits, and just carry on if it is restored."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.contracts.postgres.task_world import DAY, HOUR, ME, OK, World
from tests.helpers import present
import time_machine

from app.constants.account_deletion import DeletionSurface
from app.constants.tasks import TaskAssignee
from app.constants.user_activity import ActivityStatus
from app.db.repositories.account_deletions import account_deletion_repository
from app.db.repositories.tasks import task_repository
from app.db.repositories.users import user_repository
from app.db.unit_of_work import unit_of_work
from app.models.account_deletion_models import AccountDeletionDocument
from app.models.app_event_models import AppEvent
from app.models.external_ref_models import ExternalRef, ExternalRefSource
from app.models.outbox_models import TaskReminder
from app.models.payment_models import PlanType
from app.models.task_models import RunResult, TaskExtras
from app.models.workflow_execution_models import RunEndReason
from app.schemas.tasks import TaskCreateRequest
from app.services.tasks import writing
from app.services.tasks.engine import checks, hearing, telling
from app.services.tasks.engine.hearing import hear
from app.services.tasks.engine.running import carry_out
from app.services.tasks.engine.telling import remind

#: Nine on a Monday morning in Kolkata.
NINE = datetime(2027, 1, 4, 3, 30, tzinfo=UTC)
WEEK = timedelta(days=7)
SHOP = "https://shop.example/"


@dataclass
class Seams:
    paid: AsyncMock
    gate: AsyncMock
    notify: AsyncMock
    counted: MagicMock


@pytest.fixture(autouse=True)
def seams() -> Iterator[Seams]:
    """Give the user a plan and usage, and stand in for what would spend or send."""
    seams = Seams(AsyncMock(return_value=True), AsyncMock(), AsyncMock(), MagicMock())
    here = AsyncMock(return_value=ActivityStatus.ACTIVE)
    with (
        patch.object(checks, "is_paid", seams.paid),
        patch.object(checks, "activity_status_of", here),
        patch.object(checks, "enforce_cost_budget", AsyncMock()),
        patch.object(hearing, "decide_gate", seams.gate),
        patch.object(telling, "is_paid", seams.paid),
        patch.object(telling.notification_service, "notify", seams.notify),
        patch.object(telling, "observe_outcome", seams.counted),
    ):
        yield seams


@pytest.fixture
async def world(pg_engine: AsyncEngine, make_user: MakeUser) -> World:
    await make_user(ME)
    here = World(pg_engine, NINE - HOUR)
    await here.move_to(here.zone)
    async with pg_engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO user_onboarding (user_id, completed, overlay_color, overlay_opacity)"
                " VALUES (:me, true, '', 0)"
            ),
            {"me": ME},
        )
    return here


@unit_of_work
async def _delete_the_account() -> None:
    await account_deletion_repository.open(
        AccountDeletionDocument(
            user_id=ME,
            requested_at=NINE - HOUR,
            erase_after=NINE + 2 * WEEK,
            surface=DeletionSurface.WEB,
            plan=PlanType.PRO,
            had_subscription=True,
            connected_apps=[],
        )
    )
    await user_repository.refresh(ME)


@unit_of_work
async def _restore_it() -> None:
    assert await account_deletion_repository.withdraw(ME)
    await user_repository.refresh(ME)


async def _work(world: World) -> dict[str, str]:
    """Have a worker take every run waiting for one; return how each task's ended."""

    async def _done(*_: object) -> RunResult:
        return OK

    with time_machine.travel(world.now, tick=False):
        return {
            task: await carry_out((await world.live(task)).id, _done)
            for task in await world.running()
        }


async def test_a_run_that_comes_due_is_skipped_and_the_task_stays_on(
    world: World, seams: Seams
) -> None:
    weekly = await world.make({"kind": "schedule", "cron": "0 9 * * 1"})
    once = await world.make({"kind": "at", "run_at": NINE.isoformat()})
    await _delete_the_account()

    world.now = NINE
    await world.tick()
    assert await _work(world) == {weekly: "skipped", once: "skipped"}

    seams.paid.assert_not_awaited()
    for task in (weekly, once):
        (run,) = await world.runs(task)
        assert run.end_reason is RunEndReason.OWNER_LEAVING
        assert run.summary == "Skipped: this account is being deleted"
        assert present(await task_repository.get(task, user_id=ME)).is_live
    # The repeat waits for its own next time; the other has none, so it asks again tomorrow.
    assert (await world.trigger(weekly)).next_fire_at == NINE + WEEK
    assert (await world.trigger(once)).next_fire_at == NINE + DAY


async def test_once_restored_what_never_ran_runs_and_a_repeat_waits_for_its_time(
    world: World,
) -> None:
    weekly = await world.make({"kind": "schedule", "cron": "0 9 * * 1"})
    once = await world.make({"kind": "at", "run_at": NINE.isoformat()})
    heard = await world.make()
    listener = await world.listen(heard)
    await world.mail(listener, "m1", is_urgent=True)
    await _delete_the_account()
    world.now = NINE
    await world.tick()
    assert set((await _work(world)).values()) == {"skipped"}

    await _restore_it()
    world.now = NINE + DAY
    await world.tick()
    waiting = await world.live(heard)
    assert await _work(world) == {once: "success", heard: "success"}
    # The email that had already come is read after all.
    async with world.db.connect() as connection:
        read = await connection.scalar(
            text("SELECT run_id FROM task_events WHERE event_key = 'm1'")
        )
    assert read == waiting.id
    assert len(await world.runs(weekly)) == 1


async def test_what_an_app_sends_meanwhile_is_not_even_read(world: World, seams: Seams) -> None:
    task = await world.make()
    await world.listen(task)
    mail = AppEvent(trigger_name="gmail_new_message", payload={"id": "m1"}, key="m1", user_id=ME)
    await _delete_the_account()

    assert await hear(mail, world.now) == 0

    seams.gate.assert_not_awaited()


async def test_a_watch_is_not_looked_at_until_the_account_is_back(world: World) -> None:
    world.web.put(SHOP, "<title>Desk</title><h1>Desk</h1><p>Oak</p><b>$120</b>")
    desk = await world.watch(
        sentence="tell me",
        template="threshold",
        source={"rung": "page", "label": "Desk", "url": SHOP, "reads": "$120"},
        condition={"direction": "below", "value": 100},
        every_minutes=60,
    )
    await _delete_the_account()
    world.web.asked.clear()

    for _ in range(2):
        world.now += DAY
        await world.tick()
    # Nor is somebody who left told that their page is out of sight.
    assert (world.web.asked, world.told(desk)) == ([], [])

    await _restore_it()
    await world.tick()
    assert (world.web.asked, world.told(desk)) == ([SHOP], [])


async def test_a_reminder_due_meanwhile_is_never_sent(world: World, seams: Seams) -> None:
    task = await world.make(
        title="Call mum",
        assignee="user",
        is_reminder=True,
        due={"on": "2027-01-04", "time": "09:00"},
    )
    await _delete_the_account()
    world.now = NINE
    await world.tick()

    await remind(TaskReminder(user_id=ME, task_id=task, rang_at=NINE))

    seams.paid.assert_not_awaited()
    seams.notify.assert_not_awaited()
    # Neither sent nor failed: a leaving owner must not read as a reminder that worked.
    seams.counted.assert_not_called()
    assert present(await task_repository.get(task, user_id=ME)).is_live


async def test_followed_mail_is_not_read_so_no_thread_is_let_go_as_gone(world: World) -> None:
    """Deleting an account disconnects its apps; a thread that cannot be read would be closed."""
    followed = ExternalRef(source=ExternalRefSource.GMAIL_THREAD, id="t-1")
    request = TaskCreateRequest(title="Floor plan", assignee=TaskAssignee.GAIA)
    await writing.create_task(ME, request, world.zone, extras=TaskExtras(external_ref=followed))
    assert await task_repository.followers_of_mail() == {ME: world.zone}

    await _delete_the_account()
    assert await task_repository.followers_of_mail() == {}

    await _restore_it()
    assert await task_repository.followers_of_mail() == {ME: world.zone}
