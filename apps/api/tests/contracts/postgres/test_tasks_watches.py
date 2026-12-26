"""Watches lived through for weeks: prices, sites that block, lists that grow, and every word the user hears."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
import json
from random import Random
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.contracts.postgres.task_world import DAY, HARMLESS, HOUR, ME, MINUTE, World
from tests.helpers import at, present

from app.constants.tasks import TASK_TRIGGERS_MAX, TaskNeed, TriggerStatus
from app.db.repositories.task_events import task_event_repository
from app.db.repositories.task_triggers import task_trigger_repository
from app.db.repositories.tasks import task_repository
from app.models.task_models import (
    RunResult,
    TaskAnswer,
    TaskTriggerDocument,
    TaskTriggerUpdate,
)
from app.models.workflow_execution_models import RunEndReason
from app.schemas.tasks import ScheduleTriggerInput, TaskAskResponse, TaskCreateRequest
from app.services.tasks import making, writing
from app.services.tasks.engine import delivering
from app.services.tasks.reading import get_task
from app.services.tasks.watching import checking, rehoming
from app.services.tasks.watching.checking import check_due
from app.services.tasks.watching.visiting import visit
from app.utils.errors import AppError

SHOP = "https://shop.example/desk"
API = "https://api.example/flight"
FEED = "https://blog.example/feed.xml"
JOBS = "https://jobs.example/open"
SITE = "https://mysite.example/"


@pytest.fixture
def pooled_connections() -> bool:
    return True


@pytest.fixture
async def world(pg_engine: AsyncEngine, make_user: MakeUser) -> World:
    await make_user(ME)
    here = World(pg_engine, datetime(2027, 1, 4, 0, 30, tzinfo=UTC))
    await here.move_to(here.zone)
    return here


def _price(world: World, price: str) -> None:
    world.web.put(SHOP, _shop(f"<b id='p'>{price}</b>"))


def _shop(price: str, title: str = "Desk") -> str:
    return f"<title>{title}</title><h1>{title}</h1><p>Oak, 120 cm</p>{price}<button>Add to bag</button>"


def _below(limit: float, reads: str = "$120", **more: object) -> dict[str, object]:
    return {
        "sentence": f"tell me when the desk is under {limit}",
        "template": "threshold",
        "source": {"rung": "page", "label": "Desk", "url": SHOP, "reads": reads},
        "condition": {"direction": "below", "value": limit},
        "every_minutes": 60,
        **more,
    }


def _status(world: World, status: object) -> None:
    world.web.put(API, json.dumps({"flight": [{"number": "AI 101", "status": status}]}))


def _flight(**condition: object) -> dict[str, object]:
    return {
        "sentence": "tell me what happens to my flight",
        "template": "state",
        "source": {"rung": "api", "label": "AI 101", "url": API, "reads": "On time"},
        "condition": condition,
        "every_minutes": 5,
    }


def _posts(world: World, *names: str) -> None:
    items = "".join(f"<item><guid>{n}</guid><title>Post {n}</title></item>" for n in names)
    world.web.put(FEED, f"<rss><channel>{items}</channel></rss>")


def _jobs(world: World, *jobs: tuple[str, str], path: str = "job") -> None:
    rows = "".join(f"<li><a href='/{path}/{ref}'>{title}</a></li>" for ref, title in jobs)
    world.web.put(JOBS, f"<title>Open jobs</title><h1>Open jobs</h1><ul>{rows}</ul>")


FOLLOW: dict[str, object] = {
    "sentence": "tell me about new posts",
    "template": "new_items",
    "source": {"rung": "feed", "label": "Blog", "url": FEED, "reads": "list"},
    "condition": {},
    "every_minutes": 30,
}
HIRING: dict[str, object] = {
    "sentence": "tell me when a design job opens",
    "template": "new_items",
    "source": {"rung": "page", "label": "Open jobs", "url": JOBS, "reads": "list"},
    "condition": {},
    "every_minutes": 60,
}
UPTIME: dict[str, object] = {
    "sentence": "tell me if my site goes down",
    "template": "uptime",
    "source": {"rung": "page", "label": "My site", "url": SITE},
    "condition": {},
    "every_minutes": 1,
}
BLIND = (
    "I can't see Desk right now: {why}. I'm still trying and will tell you as soon as I can. "
    "Until then, don't count on me for this one."
)


async def _is_done(task: str) -> bool:
    stored = await task_repository.get(task, user_id=ME)
    return stored is not None and stored.completed_at is not None


# ---- a value passing a limit ----


async def test_a_price_that_drops_is_told_once_and_the_task_is_done(world: World) -> None:
    _price(world, "$120")
    task = await world.watch(**_below(100))
    await world.live_through(2 * DAY)
    assert world.told(task) == []
    _price(world, "$95.50")
    await world.live_through(3 * DAY)
    assert world.told(task) == ["Desk: $95.50 (was $120)"]
    [run] = await world.runs(task)
    assert (run.cause.value, run.status, run.run_mode.value) == ("watch", "success", "system")
    assert run.summary == "Desk: $95.50 (was $120)"
    assert await _is_done(task)
    assert world.web.model.asked == []


async def test_a_price_down_for_one_look_only_is_told(world: World) -> None:
    _price(world, "$120")
    task = await world.watch(**_below(100))
    _price(world, "$80")
    await world.live_through(HOUR)
    _price(world, "$120")
    await world.live_through(DAY)
    assert world.told(task) == ["Desk: $80 (was $120)"]


async def test_a_price_already_low_enough_is_told_at_once(world: World) -> None:
    _price(world, "$80")
    task = await world.watch(**_below(100, reads="$80"))
    await world.live_through(MINUTE)
    assert world.told(task) == ["Desk: $80"]


async def test_a_price_exactly_at_the_limit_is_not_under_it(world: World) -> None:
    _price(world, "$120")
    task = await world.watch(**_below(100))
    _price(world, "$100.00")
    await world.live_through(DAY)
    assert world.told(task) == []


async def test_a_price_told_three_times_is_told_on_each_new_crossing_only(world: World) -> None:
    _price(world, "$120")
    task = await world.watch(**_below(100, max_fires=3))
    for price in ("$90", "$85", "$130", "$95", "$140", "$70", "$150", "$60"):
        _price(world, price)
        await world.live_through(3 * HOUR)
    assert world.told(task) == [
        "Desk: $90 (was $120)",
        "Desk: $95 (was $130)",
        "Desk: $70 (was $140)",
    ]
    assert await _is_done(task)


async def test_a_new_build_of_the_page_loses_nothing_and_asks_nobody(world: World) -> None:
    _price(world, "$120")
    task = await world.watch(**_below(100))
    built = "<div class='x9'><span class='zq-1'>{}</span></div>"
    world.web.put(SHOP, _shop(built.format("$118")))
    await world.live_through(DAY)
    world.web.put(SHOP, _shop(built.format("$90")))
    await world.live_through(HOUR)
    assert world.told(task) == ["Desk: $90 (was $118)"]
    assert world.web.model.asked == []


async def test_a_cheaper_thing_promoted_above_it_is_never_taken_for_it(world: World) -> None:
    _price(world, "$120")
    task = await world.watch(**_below(100))
    promo = "<title>Desk</title><h3>Desk lamp</h3><b id='p'>$19</b>"
    world.web.put(SHOP, promo + _shop("<b id='p'>$120</b>"))
    await world.live_through(3 * DAY)
    assert world.told(task) == []
    world.web.put(SHOP, promo + _shop("<b id='p'>$90</b>"))
    await world.live_through(HOUR)
    assert world.told(task) == ["Desk: $90 (was $120)"]


async def test_another_product_at_the_address_is_no_price_drop(world: World) -> None:
    _price(world, "$120")
    task = await world.watch(**_below(100))
    world.web.put(SHOP, _shop("<b id='p'>$30</b>", title="Footstool"))
    await world.live_through(HOUR + 4 * HOUR)
    assert world.told(task) == [BLIND.format(why="it shows something else")]


async def test_a_price_in_another_currency_is_not_compared(world: World) -> None:
    _price(world, "₹9,900")
    task = await world.watch(**_below(8000, reads="₹9,900"))
    world.web.model.says["task_watch_look"] = {
        "same_thing": True,
        "lines": [3],
        "value": "110",
        "happened": "yes",
        "why": "it is 110",
    }
    _price(world, "$110")
    watch = await world.trigger(task)
    assert watch.watch is not None
    await world.live_through(5 * HOUR)
    assert "Desk: $110" not in " ".join(world.told(task))


async def test_a_sale_layout_is_read_by_the_model_once_and_told(world: World) -> None:
    _price(world, "$120")
    task = await world.watch(**_below(100))
    world.web.model.says["task_watch_look"] = {
        "same_thing": True,
        "lines": [2],
        "value": "$90",
        "happened": "yes",
        "why": "it is $90 now",
    }
    world.web.put(SHOP, _shop("<s>$120</s> <b>$90</b>"))
    await world.live_through(DAY)
    assert world.told(task) == ["Desk: $90 (was $120)"]
    assert world.web.model.count("task_watch_look") == 1


async def test_what_the_model_quotes_must_be_on_the_page(world: World) -> None:
    _price(world, "$120")
    task = await world.watch(**_below(100))
    world.web.model.says["task_watch_look"] = {
        "same_thing": True,
        "lines": [2],
        "value": "$45",
        "happened": "yes",
        "why": "it is $45",
    }
    world.web.put(SHOP, _shop("<p>Price on request</p>"))
    await world.live_through(5 * HOUR)
    assert world.told(task) == [BLIND.format(why="it is $45")]


async def test_a_price_new_elsewhere_on_the_page_is_put_to_the_model(world: World) -> None:
    _price(world, "$120")
    task = await world.watch(**_below(100))
    world.web.model.says["task_watch_news"] = {"line": 4, "happened": True, "why": "holiday deal"}
    world.web.put(SHOP, _shop("<b id='p'>$120</b>") + "<div><p>Desk, holiday deal: $85</p></div>")
    await world.live_through(HOUR)
    assert world.told(task) == ["Desk: Desk, holiday deal: $85 (was $120)"]


async def test_a_page_that_changes_all_day_costs_about_a_question_a_day(world: World) -> None:
    _price(world, "$120")
    task = await world.watch(**_below(100))
    for hour in range(5 * 24):
        world.web.put(SHOP, _shop("<b id='p'>$120</b>") + f"<div><p>Lamp ${hour % 90}.99</p></div>")
        await world.live_through(HOUR)
    assert world.told(task) == []
    assert world.web.model.count("task_watch_news") <= 11
    assert world.web.model.count("task_watch_look") == 0


# ---- a status ----


async def test_every_stop_of_a_flight_is_told_until_it_lands(world: World) -> None:
    _status(world, "On time")
    task = await world.watch(**_flight(final_states=["Landed", "Cancelled"]))
    for status in ("On time", "ON  TIME", "Delayed", "Delayed", "Boarding", "Landed", "On time"):
        _status(world, status)
        await world.live_through(HOUR)
    assert world.told(task) == [
        "AI 101: Delayed (was ON TIME)",
        "AI 101: Boarding (was Delayed)",
        "AI 101: Landed (was Boarding)",
    ]
    assert await _is_done(task)


async def test_a_status_said_in_other_words_is_understood_and_asked_about_when_it_changes(
    world: World,
) -> None:
    _status(world, "On time")
    task = await world.watch(**_flight(target="boarding"))
    world.web.model.says["task_watch_look"] = {
        "same_thing": True,
        "lines": [1],
        "happened": "no",
        "why": "still delayed",
    }
    for status in ("Delayed", "On time", "Delayed", "On time", "Delayed"):
        _status(world, status)
        await world.live_through(HOUR)
    assert world.told(task) == []
    assert world.web.model.count("task_watch_look") == 5
    world.web.model.says["task_watch_look"] |= {"happened": "yes", "why": "people are getting on"}
    _status(world, "Gate open, now boarding rows 20-40")
    await world.live_through(HOUR)
    assert world.told(task) == ["AI 101: Gate open, now boarding rows 20-40 (was Delayed)"]


async def test_waiting_for_boarding_hears_of_a_cancelled_flight_too(world: World) -> None:
    _status(world, "On time")
    task = await world.watch(**_flight(target="Boarding", final_states=["Cancelled"]))
    _status(world, "Cancelled")
    await world.live_through(HOUR)
    assert world.told(task) == ["AI 101: Cancelled (was On time)"]
    assert world.web.model.asked == []


async def test_a_page_that_contradicts_itself_is_told_with_the_doubt_and_watched_on(
    world: World,
) -> None:
    _status(world, "On time")
    task = await world.watch(**_flight(target="cancelled"))
    world.web.model.says["task_watch_look"] = {
        "same_thing": True,
        "lines": [1],
        "happened": "mixed",
        "why": "the notice below still says it flies",
    }
    _status(world, "Cncld")
    await world.live_through(3 * HOUR)
    assert world.told(task) == [
        "AI 101: Cncld (was On time)\n\n"
        "Check it yourself, though: the notice below still says it flies."
    ]
    assert (await world.trigger(task)).status is TriggerStatus.ACTIVE


# ---- a list ----


async def test_new_posts_are_told_together_and_old_ones_never(world: World) -> None:
    _posts(world, "1", "2", "3")
    task = await world.watch(**FOLLOW)
    await world.live_through(DAY)
    _posts(world, "5", "4", "3", "2")
    await world.live_through(HOUR)
    # One that drops off and comes back is not new.
    _posts(world, "5", "4", "3", "2", "1")
    await world.live_through(HOUR)
    _posts(world, "6", "5", "4")
    await world.live_through(HOUR)
    assert world.told(task) == ["New on Blog:\n- Post 5\n- Post 4", "New on Blog: Post 6"]
    assert not await _is_done(task)


async def test_a_second_job_with_the_same_title_is_new(world: World) -> None:
    _jobs(world, ("1", "Product Designer"), ("2", "Engineer"), ("3", "Writer"))
    task = await world.watch(**HIRING)
    _jobs(world, ("4", "Product Designer"), ("1", "Product Designer"), ("2", "Engineer"))
    await world.live_through(HOUR)
    assert world.told(task) == ["New on Open jobs: Product Designer"]


async def test_a_site_that_moves_all_its_links_has_nothing_new(world: World) -> None:
    before = [("1", "Product Designer"), ("2", "Engineer"), ("3", "Writer")]
    _jobs(world, *before)
    task = await world.watch(**HIRING)
    _jobs(world, *before, path="careers/v2")
    await world.live_through(DAY)
    assert world.told(task) == []
    _jobs(world, ("4", "Editor"), *before, path="careers/v3")
    await world.live_through(HOUR)
    assert world.told(task) == ["New on Open jobs: Editor"]


async def test_what_a_watch_tells_comes_with_the_page_it_was_seen_on(world: World) -> None:
    _price(world, "$120")
    _jobs(world, ("1", "Cook"), ("2", "Driver"))
    await world.watch(**_below(100))
    await world.watch(**HIRING)
    _price(world, "$95")
    _jobs(world, ("3", "Baker"), ("1", "Cook"), ("2", "Driver"))
    await world.live_through(HOUR)
    async with world.db.connect() as connection:
        owed = await connection.execute(
            text("SELECT payload ->> 'message' FROM outbox WHERE effect = 'task_message'")
        )
        said = {str(message) for (message,) in owed}
    assert said == {
        f"Desk: $95 (was $120)\n{SHOP}",
        "New on Open jobs: Baker\nhttps://jobs.example/job/3",
    }


@pytest.mark.parametrize("delivery", ["silent", "brief"])
async def test_a_task_that_tells_later_or_not_at_all_sends_nothing_by_itself(
    world: World, delivery: str
) -> None:
    _price(world, "$120")
    task = await world.watch(**_below(100))
    await world.change(task, delivery=delivery)
    _price(world, "$95")
    with patch.object(delivering, "brief_carries_today", AsyncMock(return_value=True)):
        await world.live_through(HOUR)
    assert world.told(task) == []
    [run] = await world.runs(task)
    assert run.summary == "Desk: $95 (was $120)"
    async with world.db.connect() as connection:
        held = await connection.execute(text("SELECT text FROM pending_brief_items"))
        texts = [str(row[0]) for row in held]
    assert texts == ([f"Desk: $95 (was $120)\n{SHOP}"] if delivery == "brief" else [])


async def test_only_what_counts_is_told_and_what_may_count_is_told_with_the_doubt(
    world: World,
) -> None:
    _jobs(world, ("1", "Engineer"), ("2", "Writer"), ("3", "Accountant"))
    task = await world.watch(**{**HIRING, "condition": {"counts": "a design job"}})
    model = world.web.model
    model.says["task_watch_count"] = {"counts": [], "maybe": []}
    _jobs(world, ("4", "Plumber"), ("1", "Engineer"), ("2", "Writer"))
    await world.live_through(HOUR)
    assert world.told(task) == []
    model.says["task_watch_count"] = {"counts": [101], "maybe": []}
    _jobs(world, ("5", "Illustrator"), ("6", "Cook"), ("4", "Plumber"), ("1", "Engineer"))
    await world.live_through(HOUR)
    model.says["task_watch_count"] = {"counts": [], "maybe": [101]}
    _jobs(world, ("7", "Creative"), ("5", "Illustrator"), ("6", "Cook"), ("4", "Plumber"))
    await world.live_through(HOUR)
    assert world.told(task) == [
        "New on Open jobs: Illustrator",
        "New on Open jobs: Creative\n\n"
        "Check it yourself, though: it may not be exactly what you meant.",
    ]


async def test_an_answer_that_names_nothing_shown_is_never_silence(world: World) -> None:
    _jobs(world, ("1", "Engineer"), ("2", "Writer"), ("3", "Accountant"))
    task = await world.watch(**{**HIRING, "condition": {"counts": "a design job"}})
    world.web.model.says["task_watch_count"] = {"counts": [1], "maybe": []}
    _jobs(world, ("4", "Illustrator"), ("1", "Engineer"), ("2", "Writer"))
    await world.live_through(HOUR)
    [told] = world.told(task)
    assert "Illustrator" in told
    assert world.web.model.count("task_watch_count") == 2


# ---- a site's uptime ----


async def test_one_missed_answer_is_not_an_outage_and_a_real_one_is_told_with_its_end(
    world: World,
) -> None:
    world.web.put(SITE, "hello")
    task = await world.watch(**UPTIME)
    world.web.cut(SITE)
    world.now += MINUTE
    await world.tick()
    world.web.put(SITE, "hello")
    await world.live_through(HOUR)
    assert world.told(task) == []
    world.web.put(SITE, "oops", status=503)
    await world.live_through(10 * MINUTE)
    world.web.put(SITE, "sign in", status=401)
    await world.live_through(10 * MINUTE)
    world.web.cut(SITE)
    await world.live_through(10 * MINUTE)
    assert world.told(task) == [
        "My site is down: it answers with an error (503).",
        "My site is up again.",
        "My site is down: it doesn't answer.",
    ]


# ---- being out of sight ----


@pytest.mark.parametrize(
    ("status", "body", "why"),
    [
        (403, "no", "it turned me away"),
        (401, "who are you", "it asks for a sign-in"),
        (404, "gone", "the page is gone"),
        (500, "oops", "it answers with an error (500)"),
        (200, "<p>Checking your browser</p>", "it asks visitors to prove they are human"),
        (200, "<h1>We redesigned</h1><p>Come in</p>", "it shows something else"),
    ],
)
async def test_a_source_out_of_sight_is_told_within_hours_and_again_when_it_is_back(
    world: World, status: int, body: str, why: str
) -> None:
    _price(world, "$120")
    task = await world.watch(**_below(100))
    world.web.put(SHOP, body, status=status)
    await world.live_through(3 * HOUR)
    assert world.told(task) == []
    await world.live_through(HOUR + 2 * MINUTE)
    assert world.told(task) == [BLIND.format(why=why)]
    await world.live_through(5 * DAY)
    assert len(world.told(task)) == 1
    _price(world, "$110")
    await world.live_through(4 * HOUR)
    assert world.told(task)[1:] == ["I can see Desk again. It says $110."]


OTHER = "https://other.example/desk"
THERE: dict[str, object] = {
    "kind": "number",
    "lines": [2],
    "value": "120",
    "direction": "below",
    "limit": 100,
}


async def _lost_desk(world: World, *, is_elsewhere: bool) -> str:
    """Return a watch on the user's own page, out of sight since hours, with the same on another page or not."""
    _price(world, "$120")
    task = await world.watch(**_below(100))
    world.web.put(SHOP, "Forbidden", status=403)
    world.web.put(OTHER, _shop("<b>$120</b>"))
    world.web.model.says["task_watch_setup"] = dict(THERE)
    world.web.model.says["task_watch_plan"] = {"urls": [OTHER] if is_elsewhere else []}
    await world.live_through(5 * HOUR)
    return task


async def _asked_of(world: World, task: str) -> TaskAskResponse:
    with world.clock():
        return present((await get_task(ME, task)).ask)


async def _look(world: World, task: str, where: str | None) -> None:
    with world.clock(), world.web.open():
        await rehoming.watch_elsewhere(ME, task, where, world.zone)


async def test_the_same_on_another_page_is_offered_and_read_there_only_once_they_agree(
    world: World,
) -> None:
    task = await _lost_desk(world, is_elsewhere=True)
    ask = await _asked_of(world, task)
    assert ask.prompt == "Watch it on other.example instead?"
    assert ask.elsewhere is not None
    assert (ask.elsewhere.url, ask.elsewhere.reads) == (OTHER, "$120")
    assert world.told(task)[0].endswith(" It's on other.example too. Shall I watch it there?")
    world.web.put(OTHER, _shop("<b>$90</b>"))
    await world.live_through(HOUR)
    assert len(world.told(task)) == 1

    await _look(world, task, None)
    assert await _need(world, task) is None
    await world.live_through(2 * HOUR)
    assert world.told(task)[1:] == ["Desk: $90 (was $120)"]


async def test_they_can_say_where_to_look_and_a_place_that_does_not_show_it_is_refused(
    world: World,
) -> None:
    task = await _lost_desk(world, is_elsewhere=False)
    ask = await _asked_of(world, task)
    assert (ask.prompt, ask.elsewhere) == ("Where should I look?", None)
    with pytest.raises(AppError, match="isn't waiting"):
        await _look(world, task, None)
    world.web.put("https://nothing.example/here", "<h1>Not found</h1>", status=404)
    with pytest.raises(AppError):
        await _look(world, task, "nothing.example/here")
    assert await _need(world, task) is TaskNeed.BLIND

    await _look(world, task, "other.example/desk")
    assert await _need(world, task) is None
    world.web.put(OTHER, _shop("<b>$90</b>"))
    await world.live_through(3 * HOUR)
    assert world.told(task)[-1] == "Desk: $90 (was $120)"
    with pytest.raises(AppError, match="isn't waiting"):
        await _look(world, task, "other.example/desk")


async def test_a_short_loss_of_sight_is_not_told_but_shows_on_the_task(world: World) -> None:
    _price(world, "$120")
    task = await world.watch(**_below(100))
    world.web.put(SHOP, "Forbidden", status=403)
    await world.live_through(HOUR + MINUTE)
    assert await _need(world, task) is None
    await world.live_through(HOUR)
    assert await _need(world, task) is TaskNeed.BLIND
    _price(world, "$110")
    await world.live_through(2 * HOUR)
    assert await _need(world, task) is None
    assert world.told(task) == []


async def test_a_drop_during_a_blackout_is_told_when_sight_returns(world: World) -> None:
    _price(world, "$120")
    task = await world.watch(**_below(100))
    world.web.cut(SHOP)
    await world.live_through(2 * DAY)
    _price(world, "$60")
    await world.live_through(3 * HOUR)
    assert world.told(task) == [BLIND.format(why="it didn't answer"), "Desk: $60 (was $120)"]


async def test_a_site_that_comes_and_goes_is_told_less_and_less_often(world: World) -> None:
    _price(world, "$120")
    task = await world.watch(**_below(100))
    for _ in range(6):
        world.web.put(SHOP, "no", status=403)
        await world.live_through(8 * HOUR)
        _price(world, "$120")
        await world.live_through(8 * HOUR)
    losses = [told for told in world.told(task) if told.startswith("I can't see")]
    assert len(losses) == 2


async def test_a_check_that_breaks_on_gaias_side_is_told_as_out_of_sight(world: World) -> None:
    _price(world, "$120")
    task = await world.watch(**_below(100))
    world.web.model.says["task_watch_look"] = RuntimeError("the model is down")
    world.web.put(SHOP, _shop("<s>$120</s> <b>$90</b>"))
    await world.live_through(5 * HOUR)
    assert world.told(task) == [BLIND.format(why="something broke on my side")]


async def test_a_page_its_scripts_write_now_is_drawn_and_read_on(world: World) -> None:
    _price(world, "$120")
    task = await world.watch(**_below(100))
    world.web.put(SHOP, "<title>Desk</title><div id='root'></div>")
    world.web.draws[SHOP] = _shop("<b id='p'>$119</b>")
    await world.live_through(DAY)
    watch = (await world.trigger(task)).watch
    assert watch is not None
    assert (watch.source.rung.value, watch.last_value) == ("browser", "$119")
    world.web.draws[SHOP] = _shop("<b id='p'>$90</b>")
    await world.live_through(3 * HOUR)
    assert world.told(task) == ["Desk: $90 (was $119)"]


# ---- what must not happen, and by when ----


async def test_a_server_that_sends_an_old_copy_is_found_out_within_a_day(world: World) -> None:
    _price(world, "$120")
    task = await world.watch(**_below(100))
    await world.live_through(2 * DAY)
    world.web.draws[SHOP] = _shop("<b id='p'>$85</b>")
    await world.live_through(DAY + HOUR)
    assert world.told(task) == ["Desk: $85 (was $120)"]
    assert world.web.model.asked == []


async def test_what_only_a_browser_shows_from_the_start_is_no_news(world: World) -> None:
    _jobs(world, ("1", "Job 1"), ("2", "Job 2"))
    task = await world.watch(**HIRING)
    sent = "<title>Open jobs</title><h1>Open jobs</h1><ul>{}</ul>"
    entries = "".join(f"<li><a href='/job/{n}'>Job {n}</a></li>" for n in range(1, 6))
    world.web.draws[JOBS] = sent.format(entries)
    await world.live_through(3 * DAY)
    assert world.told(task) == []
    assert world.web.model.asked == []


@pytest.mark.parametrize("is_checked", [True, False])
async def test_a_watch_whose_check_was_lost_is_checked_late_or_told_of(
    world: World, is_checked: bool
) -> None:
    _price(world, "$120")
    task = await world.watch(**_below(100))
    await world.live_through(2 * HOUR)
    [trigger] = (await task_trigger_repository.for_tasks(ME, [task]))[task]
    await task_trigger_repository.update(
        trigger.id, user_id=ME, update=TaskTriggerUpdate(next_fire_at=world.now + 900 * DAY)
    )
    _price(world, "$90")
    if is_checked:
        await world.live_through(4 * HOUR + 10 * MINUTE)
        assert world.told(task) == ["Desk: $90 (was $120)"]
        return
    with patch.object(task_trigger_repository, "due_watches", AsyncMock(return_value=[])):
        await world.live_through(4 * HOUR + 20 * MINUTE)
    assert world.told(task) == [BLIND.format(why="something on my side kept me from looking")]


async def test_a_list_that_runs_empty_is_watched_on_and_its_next_entry_told(world: World) -> None:
    _jobs(world, ("1", "Cook"), ("2", "Driver"))
    task = await world.watch(**HIRING)
    world.web.put(JOBS, "<title>Open jobs</title><h1>Open jobs</h1><p>No open jobs right now</p>")
    world.web.model.says["task_watch_list"] = {"same_thing": True, "empty_line": 1}
    await world.live_through(5 * DAY)
    assert world.told(task) == []
    assert world.web.model.count("task_watch_list") == 1
    _jobs(world, ("3", "Designer"))
    await world.live_through(HOUR)
    assert world.told(task) == ["New on Open jobs: Designer"]


async def test_a_page_gaia_found_itself_is_replaced_before_anyone_hears_of_it(world: World) -> None:
    _price(world, "$120")
    asked = _below(100)
    task = await world.watch(
        **{**asked, "source": {**at(asked, "source"), "site": "shop.example", "is_found": True}}
    )
    world.web.put(SHOP, "", 404)
    other = "https://other.example/desk"
    world.web.put(other, _shop("<b>$118</b>"))
    world.web.model.says["task_watch_plan"] = {"urls": [other]}
    world.web.model.says["task_watch_setup"] = {
        "kind": "number",
        "lines": [2],
        "value": "118",
        "direction": "below",
        "limit": 100,
    }
    await world.live_through(DAY)
    assert world.told(task) == []
    [moved] = await world.runs(task)
    assert moved.summary == f"shop.example doesn't show Desk any more, so I read it at {other} now."
    world.web.put(other, _shop("<b>$95</b>"))
    await world.live_through(HOUR)
    assert world.told(task) == ["Desk: $95 (was $118)"]


async def test_a_check_that_took_too_long_leaves_it_to_the_one_made_meanwhile(world: World) -> None:
    _price(world, "$120")
    task = await world.watch(**_below(100))
    _price(world, "$90")
    [trigger] = (await task_trigger_repository.for_tasks(ME, [task]))[task]
    assert trigger.next_fire_at is not None
    world.now = trigger.next_fire_at

    async def _slow(*asked: Any) -> Any:
        with patch.object(checking, "visit", visit):
            await check_due(world.now + 6 * MINUTE)
        return await visit(*asked)

    with world.web.open(), patch.object(checking, "visit", _slow):
        await check_due(world.now)
    await world.tick()
    assert world.told(task) == ["Desk: $90 (was $120)"]
    assert await _is_done(task)


async def test_what_has_not_happened_by_its_time_is_told_then(world: World) -> None:
    _status(world, "On time")
    by = world.now + 6 * HOUR
    task = await world.watch(**_flight(target="landed", reply_by=by.isoformat()))
    await world.live_through(6 * HOUR - MINUTE)
    assert world.told(task) == []
    await world.live_through(2 * MINUTE)
    [told] = world.told(task)
    assert told.startswith("It's Monday 04 January, 12:00")
    assert "this hasn't happened: tell me what happens to my flight" in told
    assert await _is_done(task)


async def test_what_does_happen_in_time_ends_the_watch_without_a_word(world: World) -> None:
    _status(world, "On time")
    by = world.now + 6 * HOUR
    task = await world.watch(**_flight(target="landed", reply_by=by.isoformat()))
    _status(world, "Landed")
    await world.live_through(8 * HOUR)
    assert world.told(task) == []
    assert await _is_done(task)


async def test_a_watch_that_ends_on_a_day_says_it_never_happened(world: World) -> None:
    _price(world, "$120")
    until = world.now + 3 * DAY
    task = await world.watch(**_below(100, expires_at=until.isoformat()))
    await world.live_through(4 * DAY)
    [told] = world.told(task)
    assert told.endswith("this hasn't happened: tell me when the desk is under 100")
    assert (await world.trigger(task)).status is TriggerStatus.ENDED
    assert await _is_done(task)


async def test_a_watch_nobody_ends_goes_on(world: World) -> None:
    _price(world, "$120")
    task = await world.watch(**_below(100, every_minutes=1440))
    await world.live_through(100 * DAY)
    _price(world, "$90")
    await world.live_through(2 * DAY)
    assert world.told(task) == ["Desk: $90 (was $120)"]


async def test_a_reply_that_is_due_is_looked_at_once_at_its_time(world: World) -> None:
    due = world.now + 2 * DAY
    task = await world.watch(
        sentence="tell me if Sam has not replied by Wednesday",
        template="reply_by",
        source={"rung": "agent", "label": "Sam's reply"},
        condition={"reply_from": "Sam", "reply_by": due.isoformat()},
        every_minutes=60,
    )
    await world.live_through(2 * DAY - MINUTE)
    assert await world.runs(task) == []
    await world.live_through(5 * DAY)
    assert world.worked_on(task) == ["look"]
    [ran] = await world.ran_at(task)
    assert timedelta() <= ran - due <= MINUTE


async def test_an_open_question_is_looked_at_again_until_the_task_is_completed(
    world: World,
) -> None:
    task = await world.watch(
        sentence="tell me when they announce the tour",
        template="open",
        source={"rung": "agent", "label": "The tour"},
        condition={},
        every_minutes=1440,
    )
    await world.live_through(3 * DAY + HOUR)
    assert len(await world.runs(task)) == 3
    await world.change(task, is_done=True)
    await world.live_through(3 * DAY)
    assert len(await world.runs(task)) == 3


# ---- work beyond telling ----


async def test_a_task_with_more_to_do_tells_at_once_and_then_works(world: World) -> None:
    _price(world, "$120")
    task = await world.watch(**_below(100), body="Then draft a message to my flatmate about it")
    _price(world, "$60")
    await world.live_through(3 * HOUR, result=HARMLESS)
    assert world.told(task) == ["Desk: $60 (was $120)"]
    assert set(world.worked_on(task)) == {"Desk: $60 (was $120)"}
    assert len([run for run in await world.runs(task) if run.run_mode.value != "system"]) > 1


async def test_a_finding_does_not_close_a_task_whose_answer_nobody_read_yet(world: World) -> None:
    _price(world, "$120")
    task = await world.watch(**_below(100))
    _price(world, "$95")
    world.now += HOUR
    await task_event_repository.answer(
        ME, task, "a1", TaskAnswer(note="and find a chair"), world.now
    )
    with world.web.open():
        await check_due(world.now)
    assert not await _is_done(task)
    await world.live_through(HOUR)
    assert "a1" in {key for keys in world.read.values() for key in keys}


async def test_a_busy_moment_gives_the_work_back_and_the_watch_goes_on(world: World) -> None:
    _price(world, "$120")
    task = await world.watch(**_below(100, max_fires=5), body="Then draft a message about it")
    _price(world, "$60")
    await world.live_through(
        HOUR + 2 * MINUTE,
        result=RunResult(
            status="skipped",
            end_reason=RunEndReason.OVERLAPPED,
            again_at=world.now + 2 * HOUR,
        ),
    )
    assert (await world.trigger(task)).next_fire_at is not None
    await world.live_through(3 * HOUR)
    assert [run.status for run in await world.runs(task)][-1] == "success"
    _price(world, "$130")
    await world.live_through(2 * HOUR)
    _price(world, "$70")
    await world.live_through(2 * HOUR)
    assert world.told(task) == ["Desk: $60 (was $120)", "Desk: $70 (was $130)"]


# ---- on time, whatever breaks ----


async def test_many_schedulers_checking_at_once_read_once_and_tell_once(world: World) -> None:
    _price(world, "$120")
    task = await world.watch(**_below(100))
    _price(world, "$60")
    asked = len(world.web.asked)
    world.now += HOUR
    await world.tick(schedulers=5)
    assert len(world.web.asked) == asked + 1
    assert len(world.told(task)) == 1


async def test_a_worker_that_dies_mid_check_costs_minutes_and_not_the_look(world: World) -> None:
    _price(world, "$120")
    task = await world.watch(**_below(100, every_minutes=1440))
    _price(world, "$60")
    world.now += DAY
    due = await world.trigger(task)
    assert await task_trigger_repository.claim_check(due, world.now + 5 * MINUTE)
    await world.live_through(6 * MINUTE)
    assert world.told(task) == ["Desk: $60 (was $120)"]


async def test_a_crowd_at_one_moment_is_checked_in_one_round_and_a_shared_page_read_once(
    world: World,
) -> None:
    _price(world, "$120")
    tasks = [await world.watch(**_below(100)) for _ in range(30)]
    _price(world, "$60")
    asked = len(world.web.asked)
    world.now += HOUR
    with world.web.open():
        assert await check_due(world.now) == len(tasks)
    assert len(world.web.asked) == asked + 1


async def test_a_task_switched_off_reads_nothing_and_looks_again_when_switched_on(
    world: World,
) -> None:
    _price(world, "$120")
    task = await world.watch(**_below(100))
    await world.change(task, is_paused=True)
    asked = len(world.web.asked)
    _price(world, "$60")
    await world.live_through(5 * DAY)
    assert len(world.web.asked) == asked
    await world.change(task, is_paused=False)
    await world.live_through(5 * MINUTE)
    assert world.told(task) == ["Desk: $60 (was $120)"]


async def test_switched_off_while_the_page_was_being_read_nothing_is_told(world: World) -> None:
    _price(world, "$120")
    task = await world.watch(**_below(100), max_fires=5)
    _price(world, "$60")
    world.now += HOUR
    # The off switch and the check race; whichever wins, an off task tells nothing afterwards.
    await asyncio.gather(world.change(task, is_paused=True), world.tick())
    stored = await task_repository.get(task, user_id=ME)
    assert stored is not None
    assert stored.paused_at is not None
    before = len(world.told(task))
    await world.live_through(DAY)
    assert len(world.told(task)) == before


async def test_a_look_of_gaias_at_a_task_just_switched_off_starts_nothing(world: World) -> None:
    task = await world.watch(
        sentence="tell me when the visa rules change",
        template="open",
        source={"rung": "agent", "label": "Visa rules"},
        condition={},
        every_minutes=1440,
    )
    real_due = task_trigger_repository.due_watches

    async def _due_as_it_is_switched_off(*given: Any, **more: Any) -> Any:
        due = await real_due(*given, **more)
        await world.change(task, is_paused=True)
        return due

    world.now += DAY
    with patch.object(task_trigger_repository, "due_watches", _due_as_it_is_switched_off):
        assert await check_due(world.now) == 0
    await world.live_through(DAY)
    assert await world.runs(task) == []


async def test_one_broken_watch_does_not_hold_up_the_others(world: World) -> None:
    _price(world, "$120")
    _posts(world, "1")
    await world.watch(**_below(100))
    fine = await world.watch(**FOLLOW)
    del world.web.says[SHOP]
    _posts(world, "2", "1")
    await world.live_through(3 * HOUR)
    assert world.told(fine) == ["New on Blog: Post 2"]


# ---- what is refused ----


@pytest.mark.parametrize(("free", "kept"), [(2, 2), (1, 1)], ids=["room for both", "for one"])
async def test_two_triggers_added_at_once_are_both_kept_up_to_the_limit(
    world: World, free: int, kept: int
) -> None:
    """Regression for the to-dos tasks replaced: the second of two watches overwrote the first."""
    daily = ({"kind": "schedule", "cron": f"0 {n} * * *"} for n in range(TASK_TRIGGERS_MAX - free))
    task = await world.make(*daily)
    more = [ScheduleTriggerInput(cron=f"30 {hour} * * *") for hour in (22, 23)]

    ended = await asyncio.gather(
        *(writing.add_trigger(ME, task, each, "UTC") for each in more),
        return_exceptions=True,
    )

    added = {each.id for each in ended if isinstance(each, TaskTriggerDocument)}
    refused = [each for each in ended if isinstance(each, AppError)]
    assert (len(added), len(refused)) == (kept, 2 - kept)
    stored = (await task_trigger_repository.for_tasks(ME, [task]))[task]
    assert len(stored) == TASK_TRIGGERS_MAX - free + kept
    assert added <= {trigger.id for trigger in stored}


@pytest.mark.parametrize(
    ("page", "why"),
    [
        ((404, "gone"), "the page is gone"),
        ((403, "no"), "it turned me away"),
        ((401, "who are you"), "it asks for a sign-in"),
        ((500, "oops"), "it answers with an error"),
        ((200, "<p>Checking your browser before you go on</p>"), "prove they are human"),
        ((200, "<p>nothing here</p>"), "it shows something else"),
    ],
)
async def test_a_page_that_cannot_be_watched_is_refused_and_nothing_is_kept(
    world: World, page: tuple[int, str], why: str
) -> None:
    _price(world, "$120")
    asked = _below(100)
    asked["source"] = world.pointed_at(dict(at(asked, "source")))
    world.web.says[SHOP] = page
    with pytest.raises(AppError, match=why):
        await world.watch(**asked)
    assert await task_repository.list_open(ME, limit=10) == []


@pytest.mark.parametrize(
    "url",
    [
        "http://169.254.169.254/latest/meta-data",
        "http://127.0.0.1:8000/admin",
        "http://localhost/admin",
        "http://[::1]/",
        "file:///etc/passwd",
        "ftp://shop.example/x",
        "not a url",
    ],
)
async def test_an_address_inside_the_house_is_never_read(world: World, url: str) -> None:
    asked = _below(100)
    asked["source"] = {"rung": "page", "label": "Desk", "url": url, "pick": {"list_path": "ul"}}
    request = TaskCreateRequest.model_validate(
        {"title": "x", "assignee": "gaia", "triggers": [{"kind": "watch", **asked}]}
    )
    with pytest.raises(AppError):
        await making.make_task(ME, request, world.zone)


@pytest.mark.parametrize("seed", range(3))
async def test_a_month_of_random_prices_tells_each_crossing_exactly_once_and_every_long_loss(
    world: World, seed: int
) -> None:
    dice = Random(seed)
    _price(world, "$120")
    task = await world.watch(**_below(100, max_fires=500, every_minutes=360))
    crossings, was_low = 0, False
    for _ in range(40):
        if dice.random() < 0.2:
            world.web.says[SHOP] = dice.choice([(403, "no"), (200, "<p>x</p>"), (502, "bad")])
        else:
            number = dice.randint(50, 150)
            _price(world, f"${number:.2f}" if dice.random() < 0.5 else f"${number}")
            crossings += number < 100 and not was_low
            was_low = number < 100
        await world.live_through(timedelta(hours=dice.randint(13, 30)))
    told = world.told(task)
    assert sum(said.startswith("Desk: ") for said in told) == crossings
    lost, back = (sum(said.startswith(x) for said in told) for x in ("I can't", "I can see"))
    assert 0 <= lost - back <= crossings


async def _need(world: World, task: str) -> TaskNeed | None:
    with world.clock():
        return (await get_task(ME, task)).needs
