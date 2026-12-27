"""Several tasks in one call: each is done on its own, answered in order, and shown in one card."""

from __future__ import annotations

from collections.abc import Iterator, Mapping

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.contracts.postgres.task_chat import cards_shown, chat_world, says, shown_in
from tests.contracts.postgres.task_world import ME, World
from tests.helpers import at, present
import time_machine

from app.agents.tools import task_tools
from app.agents.tools.task_tools import complete_tasks, create_tasks, update_tasks
from app.db.repositories.tasks import task_repository
from app.models.task_models import TaskDocument

SAVED_NOTHING = " Nothing was saved."
EVERY_DAY = {"kind": "schedule", "cron": "0 9 * * *"}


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


def _theirs(*titles: str) -> list[dict[str, str]]:
    return [{"title": title, "who": "user"} for title in titles]


async def _titles() -> list[str]:
    return sorted(task.title for task in await task_repository.list_open(ME))


async def _task(task_id: str) -> TaskDocument:
    return present(await task_repository.get(task_id, user_id=ME))


def _results(said: dict[str, object]) -> list[dict[str, object]]:
    return [dict(each) for each in at(said, "results")]


async def test_every_task_asked_for_is_made_and_they_share_one_card(
    cards: list[Mapping[str, object]],
) -> None:
    said = await says(create_tasks, tasks=_theirs("Call Ana", "Call Bo", "Call Cy"))
    assert [(each["result"], at(each, "task", "title")) for each in _results(said)] == [
        ("Created.", "Call Ana"),
        ("Created.", "Call Bo"),
        ("Created.", "Call Cy"),
    ]
    assert shown_in(cards) == [("created", ["Call Ana", "Call Bo", "Call Cy"])]


async def test_a_refused_task_is_answered_in_its_place_and_the_others_are_made(
    cards: list[Mapping[str, object]],
) -> None:
    asked = [*_theirs("Buy milk"), {"title": "Chase the rent", "who": "gaia"}, *_theirs("Buy eggs")]
    made, refused, also_made = _results(await says(create_tasks, tasks=asked))
    assert (made["result"], also_made["result"]) == ("Created.", "Created.")
    assert refused == {
        "title": "Chase the rent",
        "error": "A task of yours needs a next step or it is forgotten: starts, or check_again "
        "with waits_on. If only the user starts it, set only_when_asked." + SAVED_NOTHING,
    }
    assert await _titles() == ["Buy eggs", "Buy milk"]
    assert shown_in(cards) == [("created", ["Buy milk", "Buy eggs"])]


async def test_a_value_a_task_cannot_hold_refuses_that_task_alone() -> None:
    asked = _theirs("Buy milk", "x" * 1000, "Buy eggs")
    _, refused, _ = _results(await says(create_tasks, tasks=asked))
    assert str(refused["error"]).startswith("title: String should have at most")
    assert str(refused["error"]).endswith(SAVED_NOTHING)
    assert await _titles() == ["Buy eggs", "Buy milk"]


async def test_the_same_to_do_twice_in_one_call_is_made_once(
    cards: list[Mapping[str, object]],
) -> None:
    first, again = _results(await says(create_tasks, tasks=_theirs("Buy milk", "buy milk")))
    assert again["result"] == "They already have this one; nothing was added."
    assert at(again, "task", "id") == at(first, "task", "id")
    assert await _titles() == ["Buy milk"]
    assert shown_in(cards) == [("created", ["Buy milk"])]


async def test_a_task_that_builds_on_one_that_is_not_there_is_not_made() -> None:
    asked = [{"title": "Plan the trip", "who": "user", "builds_on": ["nowhere"]}]
    [refused] = _results(await says(create_tasks, tasks=asked))
    assert refused["error"] == "No other task has the id nowhere." + SAVED_NOTHING
    assert await _titles() == []


async def test_more_tasks_than_one_call_takes_are_all_refused(world: World) -> None:
    most = task_tools.TASKS_PER_CALL_MAX
    too_many = f"One call takes at most {most} tasks; send the rest in another." + SAVED_NOTHING
    titles = [f"Task {number}" for number in range(most + 1)]
    assert await says(create_tasks, tasks=_theirs(*titles)) == {"error": too_many}
    assert await _titles() == []

    task_id = await world.make(title="Hotel")
    changes = [{"task_ids": [task_id] * most, "priority": "high"}, {"task_ids": [task_id]}]
    assert await says(update_tasks, changes=changes) == {"error": too_many}
    finished = [{"task_id": task_id, "outcome": "Booked"}] * (most + 1)
    assert await says(complete_tasks, tasks=finished) == {"error": too_many}
    task = await _task(task_id)
    assert (task.priority.value, task.completed_at) == ("none", None)


async def test_one_change_reaches_many_tasks_and_another_its_own(
    world: World, cards: list[Mapping[str, object]]
) -> None:
    ana, bo, cy = [await world.make(title=title, assignee="user") for title in ("Ana", "Bo", "Cy")]
    said = await says(
        update_tasks,
        changes=[
            {"task_ids": [ana, "nowhere", bo], "due": "2027-01-11"},
            {"task_ids": [cy], "title": "Cy at noon"},
        ],
    )
    assert [
        (each["task_id"], each.get("result", each.get("error"))) for each in _results(said)
    ] == [
        (ana, "Saved."),
        ("nowhere", "That task doesn't exist." + SAVED_NOTHING),
        (bo, "Saved."),
        (cy, "Saved."),
    ]
    assert [str((await _task(each)).due_on) for each in (ana, bo, cy)] == [
        "2027-01-11",
        "2027-01-11",
        "None",
    ]
    assert (await _task(cy)).title == "Cy at noon"
    assert shown_in(cards) == [("updated", ["Ana", "Bo", "Cy at noon"])]


async def test_a_change_refused_for_one_task_leaves_it_whole_and_saves_the_rest(
    world: World,
) -> None:
    theirs = await world.make(title="Theirs", assignee="user")
    gaias = await world.make(title="GAIA's")
    change = {"task_ids": [theirs, gaias], "priority": "high", "add_rule": "organic only"}
    refused, saved = _results(await says(update_tasks, changes=[change]))
    assert str(refused["error"]).startswith("Only a task GAIA does has notes and rules")
    assert saved["result"] == "Saved."
    assert (await _task(theirs)).priority.value == "none"
    assert (await _task(gaias)).priority.value == "high"


async def test_several_are_finished_and_the_one_that_cannot_be_says_why(
    world: World, cards: list[Mapping[str, object]]
) -> None:
    ana = await world.make(title="Call Ana", assignee="user")
    news = await world.make(EVERY_DAY, title="Send the news")
    bo = await world.make(title="Call Bo", assignee="user")
    asked = [{"task_id": each, "outcome": "Done"} for each in (ana, news, bo)]
    first, repeats, last = _results(await says(complete_tasks, tasks=asked))
    assert (first["result"], last["result"]) == ("Ticked.", "Ticked.")
    assert str(repeats["error"]).startswith("This one repeats")
    assert [(await _task(each)).completed_at is not None for each in (ana, news, bo)] == [
        True,
        False,
        True,
    ]
    assert shown_in(cards) == [("finished", ["Call Ana", "Call Bo"])]
