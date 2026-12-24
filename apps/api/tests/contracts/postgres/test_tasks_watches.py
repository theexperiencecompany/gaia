"""Watches lived through for weeks: prices that flicker, sites that block, lists that grow, and what the user hears."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
import json
from random import Random

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.contracts.postgres.task_world import DAY, HARMLESS, HOUR, ME, MINUTE, World
from tests.helpers import at

from app.constants.tasks import TASK_TRIGGERS_MAX, TaskNeed, TriggerStatus
from app.db.repositories.task_triggers import task_trigger_repository
from app.db.repositories.tasks import task_repository
from app.models.task_models import RunResult, TaskTriggerDocument
from app.models.workflow_execution_models import RunEndReason
from app.schemas.tasks import ScheduleTriggerInput, TaskCreateRequest
from app.services.tasks import making, writing
from app.services.tasks.reading import get_task
from app.services.tasks.watching.checking import check_due
from app.utils.errors import AppError

SHOP = "https://shop.example/desk"
API = "https://api.example/flight"
FEED = "https://blog.example/feed.xml"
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
    world.web.put(SHOP, f"<html><body><h1>Desk</h1><b id='p'>{price}</b></body></html>")


def _below(limit: float, **more: object) -> dict[str, object]:
    return {
        "sentence": f"tell me when the desk is under {limit}",
        "template": "threshold",
        "source": {
            "rung": "page",
            "label": "Desk",
            "url": SHOP,
            "pick": {"kind": "css", "at": "#p"},
        },
        "condition": {"direction": "below", "value": limit},
        "every_minutes": 60,
        **more,
    }


def _status(world: World, status: object) -> None:
    world.web.put(API, json.dumps({"flight": [{"status": status}]}))


def _flight(**condition: object) -> dict[str, object]:
    return {
        "sentence": "tell me what happens to my flight",
        "template": "state",
        "source": {
            "rung": "api",
            "label": "AI 101",
            "url": API,
            "pick": {"kind": "json", "at": "flight[0].status"},
        },
        "condition": condition,
        "every_minutes": 5,
    }


def _posts(world: World, *names: str) -> None:
    items = "".join(f"<item><guid>{n}</guid><title>Post {n}</title></item>" for n in names)
    world.web.put(FEED, f"<rss><channel>{items}</channel></rss>")


FOLLOW = {
    "sentence": "tell me about new posts",
    "template": "new_items",
    "source": {"rung": "feed", "label": "Blog", "url": FEED},
    "condition": {},
    "every_minutes": 30,
}
UPTIME = {
    "sentence": "tell me if my site goes down",
    "template": "uptime",
    "source": {"rung": "page", "label": "My site", "url": SITE},
    "condition": {},
    "every_minutes": 1,
    "max_fires": 10,
}


async def _is_done(task: str) -> bool:
    stored = await task_repository.get(task, user_id=ME)
    return stored is not None and stored.completed_at is not None


async def test_a_price_that_drops_is_told_once_and_the_task_is_done(world: World) -> None:
    _price(world, "₹12,499.00")
    task = await world.watch(**_below(10_000))
    await world.live_through(2 * DAY)
    assert world.told(task) == []
    _price(world, "₹9,999.00")
    await world.live_through(3 * DAY)
    assert world.told(task) == ["Desk: ₹9,999.00 (was ₹12,499.00)"]
    [run] = await world.runs(task)
    assert run.cause.value == "watch"
    assert await _is_done(task)


async def test_a_wrong_price_shown_for_a_moment_is_never_told(world: World) -> None:
    _price(world, "$120")
    task = await world.watch(**_below(100))
    _price(world, "$1")
    world.now += HOUR
    await world.tick()
    _price(world, "$120")
    await world.live_through(DAY)
    assert world.told(task) == []
    watch = (await world.trigger(task)).watch
    assert watch is not None
    assert watch.last_value == "$120"


async def test_a_real_drop_is_told_within_two_minutes_of_the_first_read(world: World) -> None:
    _price(world, "$120")
    task = await world.watch(**_below(100))
    _price(world, "$80")
    await world.live_through(HOUR + 2 * MINUTE)
    assert len(world.told(task)) == 1


async def test_a_price_already_low_enough_is_told_at_the_first_check(world: World) -> None:
    _price(world, "$80")
    task = await world.watch(**_below(100))
    await world.live_through(2 * HOUR)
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


async def test_sold_out_is_not_a_price_and_back_in_stock_below_is(world: World) -> None:
    _price(world, "$120")
    task = await world.watch(**_below(100))
    _price(world, "Sold out")
    await world.live_through(DAY)
    assert world.told(task) == []
    _price(world, "$75")
    await world.live_through(DAY)
    assert world.told(task) == ["Desk: $75 (was Sold out)"]


async def test_every_stop_of_a_flight_is_told_until_it_lands(world: World) -> None:
    _status(world, "On time")
    task = await world.watch(**_flight(final_states=["Landed", "Cancelled"]), max_fires=20)
    for status in ("On time", "ON  TIME", "Delayed", "Delayed", "Boarding", "Landed", "On time"):
        _status(world, status)
        await world.live_through(HOUR)
    assert world.told(task) == [
        "AI 101: Delayed (was ON TIME)",
        "AI 101: Boarding (was Delayed)",
        "AI 101: Landed (was Boarding)",
    ]
    assert await _is_done(task)


async def test_waiting_for_boarding_hears_of_a_cancelled_flight_too(world: World) -> None:
    _status(world, "On time")
    task = await world.watch(**_flight(target="Boarding", final_states=["Cancelled"]))
    _status(world, "Delayed")
    await world.live_through(HOUR)
    assert world.told(task) == []
    _status(world, "Cancelled")
    await world.live_through(HOUR)
    assert world.told(task) == ["AI 101: Cancelled (was Delayed)"]


async def test_on_a_busy_list_only_what_was_asked_about_is_told(world: World) -> None:
    _posts(world, "1", "2")
    task = await world.watch(
        **{**FOLLOW, "condition": {"about": ["postgres", "pgvector"]}, "max_fires": 9}
    )
    _posts(world, "Rust 2.0", "Why PostgreSQL won", "1", "2")
    await world.live_through(2 * HOUR)
    _posts(world, "A new CSS trick", "Rust 2.0", "Why PostgreSQL won", "1")
    await world.live_through(DAY)
    _posts(world, "pgvector at scale", "Postgres on a phone", "A new CSS trick")
    await world.live_through(DAY)
    assert world.told(task) == [
        "Blog: Post Why PostgreSQL won",
        "Blog: Post pgvector at scale; Post Postgres on a phone",
    ]


async def test_new_posts_are_told_together_and_old_ones_never(world: World) -> None:
    _posts(world, "1", "2")
    task = await world.watch(**FOLLOW)
    await world.live_through(DAY)
    _posts(world, "4", "3", "2")
    await world.live_through(HOUR)
    # One that drops off and comes back is not new.
    _posts(world, "4", "3", "2", "1")
    await world.live_through(HOUR)
    _posts(world)
    await world.live_through(HOUR)
    _posts(world, "5", "4", "3")
    await world.live_through(HOUR)
    assert world.told(task) == ["Blog: Post 4; Post 3", "Blog: Post 5"]
    assert not await _is_done(task)


async def test_a_feed_that_begins_empty_tells_its_first_post(world: World) -> None:
    _posts(world)
    task = await world.watch(**FOLLOW)
    _posts(world, "1")
    await world.live_through(HOUR)
    assert world.told(task) == ["Blog: Post 1"]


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
    assert world.told(task) == ["My site: down (was up)", "My site: up (was down)"]


async def test_a_source_out_of_sight_asks_nothing_for_an_hour_then_shows_it_needs_help(
    world: World,
) -> None:
    _price(world, "$120")
    task = await world.watch(**_below(100))
    world.web.put(SHOP, "Forbidden", status=403)
    await world.live_through(HOUR + MINUTE)
    assert await _need(world, task) is None
    await world.live_through(2 * HOUR)
    assert await _need(world, task) is TaskNeed.BLIND
    _price(world, "$110")
    await world.live_through(2 * HOUR)
    assert await _need(world, task) is None
    assert world.told(task) == []


async def test_after_three_blind_days_gaia_is_told_once_and_the_watch_stops(world: World) -> None:
    _price(world, "$120")
    task = await world.watch(**_below(100))
    world.web.put(SHOP, "<html><body>We redesigned</body></html>")
    await world.live_through(6 * DAY)
    assert world.told(task) == ["cannot read: page_changed"]
    assert (await world.trigger(task)).status is TriggerStatus.PAUSED
    asked = len(world.web.asked)
    await world.live_through(3 * DAY)
    assert len(world.web.asked) == asked
    assert not await _is_done(task)


async def test_a_drop_during_a_blackout_is_told_when_sight_returns(world: World) -> None:
    _price(world, "$120")
    task = await world.watch(**_below(100))
    world.web.cut(SHOP)
    await world.live_through(2 * DAY)
    _price(world, "$60")
    await world.live_through(3 * HOUR)
    assert world.told(task) == ["Desk: $60 (was $120)"]


async def test_many_schedulers_checking_at_once_read_once_and_tell_once(world: World) -> None:
    _price(world, "$120")
    task = await world.watch(**_below(100))
    _price(world, "$60")
    asked = len(world.web.asked)
    world.now += HOUR
    await world.tick(schedulers=5)
    assert len(world.web.asked) == asked + 1
    world.now += MINUTE
    await world.tick(schedulers=5)
    assert len(world.web.asked) == asked + 2
    assert len(world.told(task)) == 1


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
    await world.tick()
    world.now += MINUTE
    # The off switch and the confirming check race; whichever wins, an off task has no run.
    await asyncio.gather(world.change(task, is_paused=True), world.tick())
    stored = await task_repository.get(task, user_id=ME)
    assert stored is not None
    assert stored.paused_at is not None
    before = len(await world.runs(task))
    await world.live_through(DAY)
    assert len(await world.runs(task)) == before


async def test_a_run_that_breaks_harmlessly_is_given_its_change_again(world: World) -> None:
    _price(world, "$120")
    task = await world.watch(**_below(100))
    _price(world, "$60")
    await world.live_through(3 * HOUR, result=HARMLESS)
    runs = await world.runs(task)
    assert len(runs) > 1
    assert len(world.told(task)) == 1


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
    assert world.told(task) == ["look"]
    [ran] = await world.ran_at(task)
    assert timedelta() <= ran - due <= MINUTE


async def test_a_busy_moment_gives_the_change_back_and_the_watch_goes_on(world: World) -> None:
    _price(world, "$120")
    task = await world.watch(**_below(100, max_fires=5))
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


async def test_a_watch_nobody_ends_stops_after_its_ninety_days(world: World) -> None:
    _price(world, "$120")
    task = await world.watch(**_below(100, every_minutes=1440))
    await world.live_through(95 * DAY)
    asked = len(world.web.asked)
    assert (await world.trigger(task)).status is TriggerStatus.ENDED
    await world.live_through(5 * DAY)
    assert len(world.web.asked) == asked


async def test_a_look_counts_the_watches_that_had_something_to_tell(world: World) -> None:
    _price(world, "$120")
    _posts(world, "1")
    await world.watch(**_below(100))
    await world.watch(**FOLLOW)
    _posts(world, "2", "1")
    with world.web.open():
        assert await check_due(world.now) == 0
        assert await check_due(world.now + 2 * HOUR) == 1


async def test_one_broken_watch_does_not_hold_up_the_others(world: World) -> None:
    _price(world, "$120")
    _posts(world, "1")
    broken = await world.watch(**_below(100))
    fine = await world.watch(**FOLLOW)
    del world.web.says[SHOP]
    _posts(world, "2", "1")
    await world.live_through(3 * HOUR)
    assert world.told(fine) == ["Blog: Post 2"]
    assert world.told(broken) == []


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
        ((404, "gone"), "isn't where GAIA looked"),
        ((403, "no"), "turned GAIA away"),
        ((401, "who are you"), "asks for a sign-in"),
        ((500, "oops"), "didn't answer"),
        ((200, "<p>Checking your browser before you go on</p>"), "turned GAIA away"),
        ((200, "<p>nothing here</p>"), "isn't where GAIA looked"),
        ((200, "<b id='p'>Call us</b>"), "doesn't read as a number"),
    ],
)
async def test_a_page_that_cannot_be_watched_is_refused_and_nothing_is_kept(
    world: World, page: tuple[int, str], why: str
) -> None:
    world.web.says[SHOP] = page
    with pytest.raises(AppError, match=why):
        await world.watch(**_below(100))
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
    asked["source"] = {**at(asked, "source"), "url": url}
    request = TaskCreateRequest.model_validate(
        {"title": "x", "assignee": "gaia", "triggers": [{"kind": "watch", **asked}]}
    )
    with pytest.raises(AppError):
        await making.make_task(ME, request, world.zone)


@pytest.mark.parametrize("seed", range(6))
async def test_a_month_of_random_prices_tells_each_crossing_exactly_once(
    world: World, seed: int
) -> None:
    dice = Random(seed)
    _price(world, "$120")
    task = await world.watch(**_below(100, max_fires=500, every_minutes=360))
    expected, was_low = 0, False
    for _ in range(40):
        event = dice.random()
        if event < 0.2:
            world.web.says[SHOP] = dice.choice([(403, "no"), (200, "<p>x</p>"), (502, "bad")])
        else:
            number = dice.randint(50, 150)
            _price(world, dice.choice(["${:.2f}", "USD {}", "₹{}.00", "{} kr"]).format(number))
            is_low = number < 100
            expected += is_low and not was_low
            was_low = is_low
        await world.live_through(timedelta(hours=dice.randint(7, 20)))
    assert len(world.told(task)) == expected


async def _need(world: World, task: str) -> TaskNeed | None:
    with world.clock():
        return (await get_task(ME, task)).needs
