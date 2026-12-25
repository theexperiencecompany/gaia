"""What GAIA finds on the Tasks page: each filter narrows it by what it says, on the user's clock."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeIntegration, MakeUser
from tests.contracts.postgres.task_chat import (
    AS_ME,
    cards_shown,
    chat_world,
    says,
    says_by_default,
    shown_in,
)
from tests.contracts.postgres.task_world import ME, World
from tests.helpers import at
import time_machine

from app.agents.tools import task_tools
from app.agents.tools.task_tools import (
    event_fields,
    find_events,
    get_task,
    list_tasks,
    search_tasks,
)
from app.agents.tools.trigger_fields import render_catalog
from app.constants.tasks import TaskFlag
from app.models.external_ref_models import ExternalRef, ExternalRefSource
from app.models.task_models import TaskExtras
from app.models.trigger_config import TriggerSearchResult
from app.schemas.tasks import TaskCreateRequest
from app.services.tasks.making import make_task

THREAD = ExternalRef(source=ExternalRefSource.GMAIL_THREAD, id="t-1")
#: Ten past midnight today where the user is, and still yesterday in UTC.
EARLY_TODAY = datetime(2027, 1, 3, 18, 40, tzinfo=UTC)


@pytest.fixture(autouse=True)
def cards() -> Iterator[list[Mapping[str, object]]]:
    with cards_shown() as shown:
        yield shown


@pytest.fixture
async def world(pg_engine: AsyncEngine, make_user: MakeUser) -> World:
    return await chat_world(pg_engine, make_user)


@pytest.fixture(autouse=True)
def _now(world: World) -> Iterator[None]:
    with time_machine.travel(world.now, tick=False):
        yield


async def _about_a_thread(title: str, **fields: object) -> str:
    """Make a task about the one mail thread and return its id."""
    request = TaskCreateRequest.model_validate({"title": title, "assignee": "gaia", **fields})
    extras = TaskExtras(external_ref=THREAD, flags=[TaskFlag.ACTION_NEEDED])
    return (await make_task(ME, request, "UTC", extras)).id


async def _finish(world: World, task_id: str, moment: datetime) -> None:
    async with world.db.begin() as connection:
        await connection.execute(
            text("UPDATE tasks SET completed_at = :moment, flags = '{}' WHERE id = :id"),
            {"moment": moment, "id": task_id},
        )


@pytest.fixture
async def page(world: World, make_integration: MakeIntegration) -> dict[str, str]:
    """Fill the page with one task of each sort; return their ids by title."""
    await make_integration("gmail")
    await _finish(world, await _about_a_thread("Visa last year"), datetime(2026, 1, 3, tzinfo=UTC))
    trip = await world.make(title="Trip")
    ids = {
        "Trip": trip,
        "Visa": await _about_a_thread("Visa", due={"on": "2027-01-05"}),
        "Rent": await world.make(title="Rent", app_ids=["gmail"]),
        "Hotel": await world.make(title="Hotel", parent_id=trip),
        "Milk": await world.make(title="Milk", assignee="user", due={"on": "2027-01-06"}),
        "Stretch": await world.make(title="Stretch", assignee="user"),
        "Swim": await world.make(title="Swim", assignee="user"),
    }
    await _finish(world, ids["Stretch"], EARLY_TODAY)
    await _finish(world, ids["Swim"], EARLY_TODAY - timedelta(hours=1))
    return ids


@pytest.mark.parametrize(
    ("asked", "finds"),
    [
        ({}, ["Hotel", "Milk", "Rent", "Stretch", "Trip", "Visa"]),
        ({"who": "user"}, ["Milk", "Stretch"]),
        ({"who": "gaia"}, ["Hotel", "Rent", "Trip", "Visa"]),
        ({"states": ["open"]}, ["Milk"]),
        ({"states": ["done"]}, ["Stretch", "Swim", "Visa last year"]),
        ({"states": ["open", "done"], "who": "user"}, ["Milk", "Stretch", "Swim"]),
        ({"due_by": "2027-01-05"}, ["Visa"]),
        ({"due_by": "2027-01-06"}, ["Milk", "Visa"]),
        # Tomorrow where they are, still today in UTC.
        ({"due_by": "20h"}, ["Visa"]),
        ({"needs_user": True}, ["Rent"]),
        ({"flags": ["action_needed"]}, ["Visa"]),
        ({"email_thread": "t-1"}, ["Visa", "Visa last year"]),
        ({"email_thread": "t-2"}, []),
        ({"title_has": "vis"}, ["Visa", "Visa last year"]),
        ({"who": "gaia", "due_by": "2027-01-06", "needs_user": True}, []),
    ],
    ids=str,
)
@pytest.mark.usefixtures("page")
async def test_each_filter_narrows_the_page_by_what_it_says(
    asked: dict[str, object], finds: list[str], cards: list[Mapping[str, object]]
) -> None:
    listed = await says(list_tasks, **asked)

    assert sorted(row["title"] for row in at(listed, "tasks")) == finds
    assert listed["total"] == len(finds)
    assert [sorted(titles) for _, titles in shown_in(cards)] == ([finds] if finds else [])
    assert "note" not in listed


async def test_the_pieces_of_one_task_are_found_by_it(page: dict[str, str]) -> None:
    listed = await says(list_tasks, part_of=page["Trip"])

    assert [row["title"] for row in at(listed, "tasks")] == ["Hotel"]


@pytest.mark.usefixtures("page")
async def test_a_list_asked_for_with_nothing_said_is_the_whole_page() -> None:
    assert (await says_by_default(list_tasks))["total"] == 6


async def test_when_something_was_done_is_told_on_their_clock(page: dict[str, str]) -> None:
    [row] = at(await says(list_tasks, states=["done"], title_has="stretch"), "tasks")
    alone = await says(get_task, task_id=page["Stretch"])

    assert row["completed_at"] == "2027-01-04T00:10+05:30"
    assert at(alone, "task", "completed_at") == "2027-01-04T00:10+05:30"


async def test_a_long_list_says_how_much_of_it_is_left_out(
    world: World, cards: list[Mapping[str, object]]
) -> None:
    for each in range(50):
        await world.make(title=f"Task {each}")
    just_fits = await says(list_tasks)
    await world.make(title="One more")
    too_long = await says(list_tasks)

    assert (just_fits["total"], "note" in just_fits) == (50, False)
    assert (too_long["total"], len(at(too_long, "tasks"))) == (51, 50)
    assert too_long["note"] == "Only the first 50; narrow it"
    assert [len(titles) for _, titles in shown_in(cards)] == [50, 50]


@pytest.mark.usefixtures("world")
@pytest.mark.parametrize("include_done", [True, False])
async def test_a_search_says_where_the_notes_of_what_it_finds_are(include_done: bool) -> None:
    found = {"task_id": "a" * 24, "title": "Visa", "score": 0.9, "snippet": "4411", "is_done": True}
    with patch.object(task_tools, "search_task_vectors", AsyncMock(return_value=[found])) as look:
        said = await says(search_tasks, query="the visa", include_done=include_done)

    assert said == {"tasks": [{**found, "folder": "/workspace/gaia-tasks/visa-aaaaaaaa"}]}
    look.assert_awaited_once_with(ME, "the visa", limit=10, include_done=include_done)


@pytest.mark.usefixtures("world")
async def test_a_search_covers_finished_tasks_unless_told_otherwise() -> None:
    with patch.object(task_tools, "search_task_vectors", AsyncMock(return_value=[])) as look:
        await says_by_default(search_tasks, query="the visa")

    assert look.await_args is not None
    assert look.await_args.kwargs["include_done"] is True


@pytest.mark.usefixtures("world")
async def test_an_event_is_found_with_whether_its_app_is_connected() -> None:
    event = TriggerSearchResult(
        event="gmail_new_message",
        name="New mail",
        description=None,
        integration_id="gmail",
        integration_name="Gmail",
        is_connected=False,
    )
    look = AsyncMock(return_value=[event])
    with patch.object(task_tools.TriggerSearchService, "search", look):
        said = await says(find_events, query="a mail comes in")

    assert said == {"events": [event.model_dump()]}
    look.assert_awaited_once_with(query="a mail comes in", user_id=ME, limit=15)


async def test_an_event_shows_what_its_tests_can_read() -> None:
    said = await event_fields.ainvoke({"event": "gmail_new_message"}, AS_ME)

    assert said == render_catalog("gmail_new_message")
