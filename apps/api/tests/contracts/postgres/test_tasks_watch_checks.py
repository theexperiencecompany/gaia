"""One look at each watch that is due: what it notes, what it tells its task, and when it looks again."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import patch

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.contracts.postgres.task_world import DAY, HOUR, ME, MINUTE, World
from tests.helpers import captured_wide_event

from app.constants.tasks import (
    WATCH_BLIND_LIMIT,
    WATCH_SECOND_READ,
    BlindReason,
    TriggerStatus,
)
from app.db.repositories.task_triggers import task_trigger_repository
from app.models.task_models import TaskTriggerDocument, TaskTriggerUpdate, TaskWatch
from app.services.tasks.watching import checking
from app.services.tasks.watching.checking import check_due
from app.services.tasks.watching.sources import Reading

START = datetime(2027, 1, 4, 0, 30, tzinfo=UTC)
SHOP, FEED, SITE = (f"https://{name}.example/" for name in ("shop", "blog", "mysite"))
Watched = dict[str, Any]


@pytest.fixture
def pooled_connections() -> bool:
    return True


@pytest.fixture
async def world(pg_engine: AsyncEngine, make_user: MakeUser) -> World:
    await make_user(ME)
    here = World(pg_engine, START)
    await here.move_to(here.zone)
    return here


def _price(world: World, price: str) -> None:
    world.web.put(SHOP, f"<b id='p'>{price}</b>")


def _posts(world: World, *names: str) -> None:
    items = "".join(
        f"<item><guid>{n}</guid><title>Post {n}</title><link>{FEED}{n}</link></item>" for n in names
    )
    world.web.put(FEED, f"<rss><channel>{items}</channel></rss>")


def _watch(template: str, url: str | None, rung: str, **more: Any) -> Watched:
    pick = {"kind": "css", "at": "#p"} if rung == "page" and url == SHOP else None
    return {
        "sentence": "tell me",
        "template": template,
        "source": {"rung": rung, "label": "Desk", "url": url, "pick": pick},
        "condition": {},
        "every_minutes": 60,
        **more,
    }


UNDER_100 = _watch("threshold", SHOP, "page", condition={"direction": "below", "value": 100})
STATUS = _watch("state", SHOP, "page", max_fires=2)
POSTS = _watch("new_items", FEED, "feed")
OPEN = _watch("open", None, "agent", every_minutes=1440)


async def _look(world: World, after: timedelta) -> int:
    """Look at every watch due by then, and return how many had something to tell."""
    world.now += after
    with world.web.open():
        return await check_due(world.now)


async def _seen(world: World, task: str) -> tuple[TaskTriggerDocument, TaskWatch]:
    trigger = await world.trigger(task)
    assert trigger.watch is not None
    return trigger, trigger.watch


async def _told(world: World, task: str) -> list[dict[str, Any]]:
    async with world.db.connect() as connection:
        rows = await connection.execute(
            text(
                "SELECT event_key, payload, received_at, ready_at, trigger_id FROM task_events"
                " WHERE task_id = :task ORDER BY received_at"
            ),
            {"task": task},
        )
        return [dict(row) for row in rows.mappings()]


async def test_a_look_that_finds_nothing_new_notes_it_looked_and_plans_the_next(
    world: World,
) -> None:
    _price(world, "$120")
    task = await world.watch(**UNDER_100)
    _price(world, "$110")
    assert await _look(world, HOUR) == 0
    trigger, watch = await _seen(world, task)
    assert (watch.last_value, watch.last_checked_at) == ("$110", world.now)
    assert (trigger.next_fire_at, trigger.fire_count) == (world.now + HOUR, 0)
    assert await _told(world, task) == []
    assert await _look(world, HOUR - MINUTE) == 0
    assert (await _seen(world, task))[1].last_checked_at == world.now - HOUR + MINUTE


async def test_a_page_that_changed_is_read_again_in_a_minute_before_anyone_hears(
    world: World,
) -> None:
    _price(world, "$120")
    task = await world.watch(**UNDER_100)
    _price(world, "$60")
    assert await _look(world, HOUR) == 0
    trigger, watch = await _seen(world, task)
    assert (watch.last_value, watch.unconfirmed_value) == ("$120", "$60")
    assert (watch.unconfirmed_since, trigger.next_fire_at) == (
        world.now,
        world.now + WATCH_SECOND_READ,
    )

    assert await _look(world, WATCH_SECOND_READ) == 1
    trigger, watch = await _seen(world, task)
    assert (watch.last_value, watch.unconfirmed_value, watch.unconfirmed_since) == (
        "$60",
        None,
        None,
    )
    assert (trigger.status, trigger.fire_count, trigger.next_fire_at) == (
        TriggerStatus.ENDED,
        1,
        None,
    )
    assert await _told(world, task) == [
        {
            "event_key": f"change:{world.now.isoformat()}",
            "payload": {"watch": "tell me", "change": "Desk: $60 (was $120)"},
            "received_at": world.now,
            "ready_at": world.now,
            "trigger_id": trigger.id,
        }
    ]


async def test_a_change_that_was_gone_a_minute_later_is_forgotten(world: World) -> None:
    _price(world, "$120")
    task = await world.watch(**UNDER_100)
    _price(world, "$6")
    await _look(world, HOUR)
    _price(world, "$120")
    assert await _look(world, WATCH_SECOND_READ) == 0
    _, watch = await _seen(world, task)
    assert (watch.unconfirmed_value, watch.unconfirmed_since) == (None, None)


async def test_a_watch_goes_on_until_it_has_told_as_often_as_asked(world: World) -> None:
    _price(world, "Open")
    task = await world.watch(**STATUS)
    for told, status in ((1, "Closed"), (2, "Open")):
        _price(world, status)
        await _look(world, HOUR)
        assert await _look(world, WATCH_SECOND_READ) == 1
        trigger, _ = await _seen(world, task)
        assert trigger.fire_count == told
        assert trigger.status is (TriggerStatus.ACTIVE if told == 1 else TriggerStatus.ENDED)


async def test_the_last_state_there_is_ends_a_watch_whatever_is_left_of_it(world: World) -> None:
    _price(world, "Open")
    task = await world.watch(**{**STATUS, "condition": {"final_states": ["sold"]}})
    _price(world, "Sold")
    await _look(world, HOUR)
    await _look(world, WATCH_SECOND_READ)
    assert (await _seen(world, task))[0].status is TriggerStatus.ENDED


async def test_new_entries_are_told_with_their_links_and_only_once(world: World) -> None:
    _posts(world, "1")
    task = await world.watch(**POSTS)
    _posts(world, "3", "2", "1")
    assert await _look(world, HOUR) == 1
    (told,) = await _told(world, task)
    assert told["payload"] == {
        "watch": "tell me",
        "change": "Desk: Post 3; Post 2",
        "items": [
            {"title": "Post 3", "url": f"{FEED}3"},
            {"title": "Post 2", "url": f"{FEED}2"},
        ],
    }
    assert await _look(world, HOUR) == 0
    trigger, _ = await _seen(world, task)
    assert (trigger.status, trigger.fire_count) == (TriggerStatus.ACTIVE, 1)
    assert await task_trigger_repository.known_items(trigger.id) == {"1", "2", "3"}


async def test_a_source_out_of_sight_is_given_up_after_days_and_told_why(world: World) -> None:
    _price(world, "$120")
    task = await world.watch(**UNDER_100)
    world.web.put(SHOP, "no", status=403)
    assert await _look(world, HOUR) == 0
    blind_from = world.now
    _, watch = await _seen(world, task)
    assert (watch.blind_reason, watch.blind_since) == (BlindReason.BLOCKED, blind_from)
    assert watch.last_value == "$120"

    assert await _look(world, WATCH_BLIND_LIMIT - MINUTE) == 0
    await _look_due_now(world, task)
    assert await _look(world, MINUTE) == 1
    trigger, watch = await _seen(world, task)
    assert (trigger.status, trigger.next_fire_at) == (TriggerStatus.PAUSED, None)
    assert watch.blind_since == blind_from
    (told,) = await _told(world, task)
    assert told["event_key"] == f"blind:{blind_from.isoformat()}"
    assert told["payload"] == {
        "watch": "tell me",
        "cannot_read": SHOP,
        "why": "blocked",
        "since": blind_from.isoformat(),
    }


async def _look_due_now(world: World, task: str) -> None:
    trigger = await world.trigger(task)
    await task_trigger_repository.update(
        trigger.id, user_id=ME, update=TaskTriggerUpdate(next_fire_at=world.now)
    )


async def test_seeing_again_starts_the_count_of_blind_days_over(world: World) -> None:
    _price(world, "$120")
    task = await world.watch(**UNDER_100)
    world.web.cut(SHOP)
    await _look(world, HOUR)
    _price(world, "$120")
    await _look(world, HOUR)
    _, watch = await _seen(world, task)
    assert (watch.blind_reason, watch.blind_since) == (None, None)


@pytest.mark.parametrize(
    ("asked", "is_over"),
    [
        (OPEN, False),
        (_watch("open", SHOP, "page", every_minutes=1440), False),
        (_watch("state", None, "agent", every_minutes=1440, max_fires=5), False),
        (
            _watch(
                "reply_by",
                None,
                "agent",
                condition={"reply_by": (START + DAY).isoformat(), "reply_from": "Sam"},
                max_fires=5,
            ),
            True,
        ),
    ],
    ids=["an open question", "one about a page", "behind a sign-in", "a deadline"],
)
async def test_what_only_gaia_can_look_at_starts_a_run_that_looks(
    world: World, asked: Watched, is_over: bool
) -> None:
    task = await world.watch(**asked)
    assert await _look(world, DAY) == 1
    assert world.web.asked == []
    (told,) = await _told(world, task)
    assert (told["event_key"], told["payload"]) == (
        f"look:{world.now.isoformat()}",
        {"look_for": "tell me"},
    )
    trigger, _ = await _seen(world, task)
    assert trigger.status is (TriggerStatus.ENDED if is_over else TriggerStatus.ACTIVE)
    assert trigger.next_fire_at == (None if is_over else world.now + DAY)


async def test_a_watch_switched_off_while_its_page_was_read_says_nothing(world: World) -> None:
    _posts(world, "1")
    task = await world.watch(**POSTS)
    _posts(world, "2", "1")
    real_read = checking.read

    async def _read_as_it_is_switched_off(watch: TaskWatch) -> Reading:
        reading = await real_read(watch)
        await world.change(task, is_paused=True)
        return reading

    with patch.object(checking, "read", _read_as_it_is_switched_off):
        async with captured_wide_event() as event:
            assert await _look(world, HOUR) == 0
    assert "errors" not in event
    assert await _told(world, task) == []
    assert (await _seen(world, task))[1].last_checked_at == START


async def test_a_look_of_gaias_at_a_task_just_switched_off_starts_nothing(
    world: World,
) -> None:
    """The look takes the task first, as the switch does, and then sees it is off."""
    task = await world.watch(**OPEN)
    real_due = task_trigger_repository.due_watches

    async def _due_as_it_is_switched_off(*given: Any, **more: Any) -> list[TaskTriggerDocument]:
        due = await real_due(*given, **more)
        await world.change(task, is_paused=True)
        return due

    with patch.object(task_trigger_repository, "due_watches", _due_as_it_is_switched_off):
        assert await _look(world, DAY) == 0
    assert await _told(world, task) == []


async def test_a_look_takes_only_so_many_and_the_longest_due_first(world: World) -> None:
    _posts(world, "1")
    late = await world.watch(**POSTS)
    world.now += MINUTE
    later = await world.watch(**POSTS)
    _posts(world, "2", "1")
    with patch.object(checking, "WATCH_BATCH", 1):
        assert await _look(world, HOUR) == 1
    assert (len(await _told(world, late)), len(await _told(world, later))) == (1, 0)


async def test_several_workers_looking_at_once_look_once(world: World) -> None:
    _posts(world, "1")
    task = await world.watch(**POSTS)
    _posts(world, "2", "1")
    asked = len(world.web.asked)
    world.now += HOUR
    with world.web.open():
        told = await asyncio.gather(*(check_due(world.now) for _ in range(4)))
    assert (sum(told), len(world.web.asked) - asked) == (1, 1)
    assert len(await _told(world, task)) == 1


async def test_one_that_breaks_is_reported_and_the_others_are_still_looked_at(
    world: World,
) -> None:
    _price(world, "$120")
    _posts(world, "1")
    broken, fine = await world.watch(**UNDER_100), await world.watch(**POSTS)
    del world.web.says[SHOP]
    _posts(world, "2", "1")
    async with captured_wide_event() as event:
        assert await _look(world, HOUR) == 1
    (error,) = event["errors"]
    assert (error["msg"], error["trigger_id"], error["error_type"]) == (
        "tasks.watch_check_failed",
        (await world.trigger(broken)).id,
        "KeyError",
    )
    assert SHOP in error["error"]
    assert len(await _told(world, fine)) == 1
    # It comes up again at its next time.
    assert (await world.trigger(broken)).next_fire_at == world.now + HOUR


async def test_a_watch_with_nothing_to_read_is_a_mistake_in_the_code(world: World) -> None:
    _price(world, "$120")
    task = await world.watch(**UNDER_100)
    async with world.db.begin() as connection:
        await connection.execute(text("DELETE FROM task_watches"))
    async with captured_wide_event() as event:
        assert await _look(world, HOUR) == 0
    trigger = await world.trigger(task)
    assert event["errors"][0]["error"] == f"watch {trigger.id} has nothing to read"
