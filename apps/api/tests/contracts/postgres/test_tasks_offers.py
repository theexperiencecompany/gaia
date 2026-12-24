"""What GAIA offers to take off a to-do: only one its owner wrote, and only while it still says what was read."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import insert, text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.contracts.postgres.task_world import ME, World
from tests.helpers import last_await

from app.agents.prompts.task_prompts import TASK_OFFER_PROMPT
from app.constants.tasks import TASK_OFFER_MAX_CHARS, TaskOrigin
from app.db.repositories.tasks import task_repository
from app.db.tables.integrations import UserIntegrationRow
from app.models.agent_models import get_user_id
from app.models.outbox_models import TaskOffer
from app.models.task_models import TaskExtras
from app.schemas.tasks import TaskCreateRequest
from app.services.tasks import offering, writing
from shared.py.ids import new_object_id

OFFER = "Find three dentists near you"


@pytest.fixture
async def world(pg_engine: AsyncEngine, make_user: MakeUser) -> World:
    await make_user(ME)
    return World(pg_engine, datetime.now(UTC))


async def _owed(world: World) -> list[str]:
    async with world.db.connect() as connection:
        rows = await connection.execute(
            text("SELECT payload ->> 'task_id' FROM outbox WHERE effect = 'task_offer'")
        )
        return [str(task_id) for (task_id,) in rows]


async def _connect(world: World, **apps: str) -> None:
    async with world.db.begin() as connection:
        for app, status in apps.items():
            await connection.execute(
                insert(UserIntegrationRow).values(user_id=ME, integration_id=app, status=status)
            )


async def _offer(
    task_id: str, said: str | None, meanwhile: Callable[[], Awaitable[None]] | None = None
) -> tuple[str | None, AsyncMock]:
    """Have the model say said about the to-do, and return what stands on it after."""

    async def answer(model: type, *_: object, **__: object) -> object:
        if meanwhile is not None:
            await meanwhile()
        return model(offer=said)

    with patch.object(offering, "ainvoke_structured", AsyncMock(side_effect=answer)) as asked:
        await offering.offer_help(TaskOffer(user_id=ME, task_id=task_id))
    task = await task_repository.get(task_id, user_id=ME)
    return (task.suggestion if task is not None else None), asked


async def test_a_to_do_you_write_is_read_once_and_gets_its_offer(world: World) -> None:
    todo = await world.make(title="Find a dentist", assignee="user")

    assert await _owed(world) == [todo]
    offer, asked = await _offer(todo, f"  {OFFER} ")
    assert offer == OFFER
    assert "Find a dentist" in last_await(asked).args[1]
    _, again = await _offer(todo, "Something else")
    again.assert_not_awaited()


async def test_the_model_reads_the_to_do_and_which_apps_could_help_and_the_user_pays(
    world: World,
) -> None:
    await _connect(world, slack="connected", gmail="connected", notion="created")
    todo = await world.make(title="Find a dentist", body="d" * 2001, assignee="user")

    with patch.object(offering, "untrusted_fence", lambda: "FENCE"):
        _, asked = await _offer(todo, None)

    assert last_await(asked).args[1] == TASK_OFFER_PROMPT.format(
        apps="gmail, slack", fence="FENCE", title="Find a dentist", details="d" * 2000
    )
    how = last_await(asked).kwargs
    assert (how["label"], how["options"].schema_held) == ("task_offer", True)
    assert get_user_id(how["config"]) == ME


async def test_with_no_app_connected_and_no_details_the_model_reads_just_that(
    world: World,
) -> None:
    todo = await world.make(title="Find a dentist", assignee="user")

    with patch.object(offering, "untrusted_fence", lambda: "FENCE"):
        _, asked = await _offer(todo, None)

    assert last_await(asked).args[1] == TASK_OFFER_PROMPT.format(
        apps="none", fence="FENCE", title="Find a dentist", details=""
    )


async def test_the_longest_offer_that_fits_is_put_on_and_the_users_pages_hear_of_it(
    world: World,
) -> None:
    todo = await world.make(title="Find a dentist", assignee="user")

    with patch.object(offering, "state_changed") as changed:
        offer, _ = await _offer(todo, "x" * TASK_OFFER_MAX_CHARS)

    assert offer == "x" * TASK_OFFER_MAX_CHARS
    changed.assert_called_once_with(ME)


async def test_nothing_is_offered_on_gaias_own_work_or_what_it_wrote_down_itself(
    world: World,
) -> None:
    await world.make(title="Check the news")
    await writing.create_task(
        ME,
        TaskCreateRequest(title="Buy milk"),
        world.zone,
        extras=TaskExtras(origin=TaskOrigin.CHAT),
    )

    assert await _owed(world) == []


@pytest.mark.parametrize("said", [None, "", "   ", "x" * (TASK_OFFER_MAX_CHARS + 1)])
async def test_no_offer_or_one_that_runs_on_leaves_the_to_do_alone(
    world: World, said: str | None
) -> None:
    todo = await world.make(title="Water the plants", assignee="user")

    assert (await _offer(todo, said))[0] is None


@pytest.mark.parametrize(
    "change",
    [
        {"title": "Cancel the dentist"},
        {"body": "Already booked one"},
        {"is_done": True},
        {"assignee": "gaia"},
        {"is_reminder": True, "due": {"on": "2030-01-01", "time": "09:00"}},
    ],
    ids=["reworded", "explained", "done", "handed over", "made a reminder"],
)
async def test_a_to_do_that_changed_while_it_was_read_keeps_no_stale_offer(
    world: World, change: dict[str, object]
) -> None:
    todo = await world.make(title="Find a dentist", assignee="user")

    offer, asked = await _offer(todo, OFFER, meanwhile=lambda: world.change(todo, **change))

    asked.assert_awaited_once()
    assert offer is None


async def test_a_to_do_deleted_before_it_is_read_asks_the_model_nothing(world: World) -> None:
    todo = await world.make(title="Find a dentist", assignee="user")
    await writing.delete_task(ME, todo)

    offer, asked = await _offer(todo, OFFER)

    asked.assert_not_awaited()
    assert offer is None


async def test_a_to_do_is_read_only_for_the_user_whose_it_is(world: World) -> None:
    todo = await world.make(title="Find a dentist", assignee="user")

    with patch.object(offering, "ainvoke_structured", AsyncMock()) as asked:
        await offering.offer_help(TaskOffer(user_id=new_object_id(), task_id=todo))

    asked.assert_not_awaited()


async def test_results_held_for_the_brief_are_owed_once_you_want_them_at_once(
    world: World,
) -> None:
    task = await world.make(delivery="silent")

    await world.change(task, delivery="now")
    await world.change(task, title="Same way of telling")

    async with world.db.connect() as connection:
        rows = await connection.execute(
            text("SELECT payload ->> 'task_id' FROM outbox WHERE effect = 'task_held_results'")
        )
        assert [str(task_id) for (task_id,) in rows] == [task]
