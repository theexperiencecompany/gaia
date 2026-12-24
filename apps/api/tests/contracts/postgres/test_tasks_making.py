"""Making what listens to an app: the app is asked first, and let go of when nothing was stored."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterator
from unittest.mock import AsyncMock, call, patch
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.contracts.postgres.task_world import ME

from app.constants.tasks import TriggerSetter
from app.db.repositories.task_triggers import task_trigger_repository
from app.models.task_models import TaskTriggerDocument
from app.schemas.tasks import EventTriggerInput, ScheduleTriggerInput, TaskCreateRequest
from app.services.tasks import listeners, making, writing
from app.services.workflow.trigger_service import TriggerService

KOLKATA = "Asia/Kolkata"
EVENT = "github_pr_event"
PR = EventTriggerInput.model_validate(
    {"kind": "event", "trigger_name": EVENT, "config": {"repos": ["acme/app"]}}
)
DAILY = ScheduleTriggerInput(cron="0 9 * * *")


@pytest.fixture
async def task(pg_engine: AsyncEngine, make_user: MakeUser) -> str:
    """Return a task that listens to nothing yet."""
    await make_user(ME)
    made = await making.make_task(ME, _review(), KOLKATA)
    return made.id


@pytest.fixture
def asked() -> Iterator[AsyncMock]:
    """Stand in for GitHub, which says yes and names what it will send."""
    asked = AsyncMock()
    asked.side_effect = lambda *_: [f"ti_{asked.await_count}"]
    asked.let_go = AsyncMock(return_value=True)
    with (
        patch.object(TriggerService, "register_triggers", asked),
        patch.object(TriggerService, "unregister_triggers", asked.let_go),
        patch.object(listeners, "confirm_disconnected", AsyncMock(return_value=[])),
    ):
        yield asked


def _review(*triggers: EventTriggerInput) -> TaskCreateRequest:
    return TaskCreateRequest.model_validate(
        {"title": "Review", "assignee": "gaia", "triggers": list(triggers)}
    )


async def _triggers(task_id: str) -> list[TaskTriggerDocument]:
    return (await task_trigger_repository.for_tasks(ME, [task_id])).get(task_id, [])


async def test_the_app_is_asked_for_this_user_and_what_it_agreed_to_is_kept(
    task: str, asked: AsyncMock
) -> None:
    new = await making.make_task(ME, _review(PR), KOLKATA)
    added = await making.add_trigger(ME, task, PR, KOLKATA, TriggerSetter.GAIA)
    users = await making.add_trigger(ME, task, PR, KOLKATA)
    await making.replace_trigger(ME, task, users.id, PR, KOLKATA)

    assert [asking.args[:3] for asking in asked.await_args_list] == [
        (ME, "a new task", EVENT),
        *[(ME, task, EVENT)] * 3,
    ]
    assert [trigger.provider_trigger_ids for trigger in await _triggers(new.id)] == [["ti_1"]]
    kept = {trigger.id: trigger for trigger in await _triggers(task)}
    assert (kept[added.id].set_by, kept[added.id].provider_trigger_ids) == ("gaia", ["ti_2"])
    assert (kept[users.id].set_by, kept[users.id].provider_trigger_ids) == ("user", ["ti_4"])
    asked.let_go.assert_not_awaited()


async def test_a_clock_time_is_read_on_the_users_clock(task: str) -> None:
    added = await making.add_trigger(ME, task, DAILY, KOLKATA)
    await making.replace_trigger(
        ME, task, added.id, ScheduleTriggerInput(cron="0 10 * * *"), "Europe/Paris"
    )

    [stored] = await _triggers(task)
    assert added.next_fire_at is not None and stored.next_fire_at is not None
    assert added.next_fire_at.astimezone(ZoneInfo(KOLKATA)).hour == 9
    assert stored.next_fire_at.astimezone(ZoneInfo("Europe/Paris")).hour == 10


async def _make(_task: str) -> None:
    await making.make_task(ME, _review(PR), KOLKATA)


async def _add(task: str) -> None:
    await making.add_trigger(ME, task, PR, KOLKATA)


async def _replace(task: str) -> None:
    await making.replace_trigger(ME, task, "any", PR, KOLKATA)


@pytest.mark.parametrize(
    ("step", "do"), [("create_task", _make), ("add_trigger", _add), ("replace_trigger", _replace)]
)
async def test_what_could_not_be_stored_lets_the_app_go_and_still_fails(
    task: str, asked: AsyncMock, step: str, do: Callable[[str], Awaitable[None]]
) -> None:
    with (
        patch.object(writing, step, AsyncMock(side_effect=ConnectionError("postgres down"))),
        pytest.raises(ConnectionError, match="postgres down"),
    ):
        await do(task)

    assert asked.let_go.await_args_list == [call(ME, EVENT, ["ti_1"])]
