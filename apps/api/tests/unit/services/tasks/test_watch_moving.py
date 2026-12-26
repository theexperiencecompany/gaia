"""A lost thing is looked for again by itself, and another place is believed only when it says what was last read."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from app.models.task_models import TaskWatch
from app.models.watch_models import WatchMemory
from app.schemas.tasks import WatchReadRequest
from app.services.tasks.watching.beginning import first_look, watch_of
from app.services.tasks.watching.documents import read_page
from app.services.tasks.watching.looked import Proven, Watched
from app.services.tasks.watching.moving import (
    found_again,
    found_elsewhere,
    is_time_to_seek,
)
from app.services.tasks.watching.planning import read_sentence
from tests.watched_web import Web

NOW = datetime(2027, 1, 4, tzinfo=UTC)
SHOP, OTHER = "https://shop.example/desk", "https://other.example/desk"
JOBS, NEW_JOBS = "https://jobs.example/", "https://careers.example/"
DESK = "<title>Desk</title><h1>Desk</h1><p>Oak</p><b>{}</b><p>Add to bag</p>"
PRICE: dict[str, object] = {
    "kind": "number",
    "lines": [2],
    "value": "120",
    "direction": "below",
    "limit": 100,
}


@pytest.fixture
def web() -> Iterator[Web]:
    web = Web()
    web.model.says["task_watch_setup"] = dict(PRICE)
    with web.open():
        yield web


def _jobs(*titles: str) -> str:
    rows = "".join(f"<li><a href='/{title}'>{title}</a></li>" for title in titles)
    return f"<title>Jobs</title><h1>Jobs</h1><ul>{rows}</ul>"


async def _lost(web: Web, url: str, body: str, *, is_found: bool = True) -> Watched:
    """Return a watch made on a page that is gone since."""
    web.put(url, body)
    web.model.says["task_watch_plan"] = {"urls": [url]}
    asked = WatchReadRequest(sentence="tell me", url=None if is_found else url)
    read = await read_sentence("u1", asked, "UTC")
    assert read.watch is not None
    assert read.watch.source.is_found is is_found
    watch = watch_of(read.watch)
    looked = await first_look("u1", watch, read_page(body, url), NOW)
    assert isinstance(looked, Proven)
    web.put(url, "", 404)
    seen_as = watch.model_copy(update={"last_value": looked.value})
    return Watched("u1", seen_as, looked.memory, looked.seen)


@pytest.mark.parametrize(
    ("price", "is_believed"),
    [("$120", True), ("$115", True), ("$96", True), ("$190", False), ("€120", False)],
)
async def test_a_price_is_followed_to_a_place_that_says_about_the_same(
    web: Web, price: str, is_believed: bool
) -> None:
    lost = await _lost(web, SHOP, DESK.format("$120"))
    web.model.says["task_watch_plan"] = {"urls": [SHOP, OTHER]}
    web.put(OTHER, DESK.format(price))
    web.model.says["task_watch_setup"] = {**PRICE, "value": price}
    found = await found_again(lost, NOW)
    assert (found is not None) is is_believed
    if found is not None:
        looked, source = found
        assert (source.url, looked.value) == (OTHER, price)
        assert (looked.finding is None) is (price != "$96")


async def test_another_product_at_the_address_is_not_it_however_near_its_price(web: Web) -> None:
    lost = await _lost(web, SHOP, DESK.format("$120"), is_found=False)
    web.put(SHOP, DESK.replace("Desk", "Lamp").format("$99"))
    web.model.says["task_watch_setup"] = {**PRICE, "value": "99"}
    assert await found_again(lost, NOW) is None


async def test_a_name_left_lying_about_on_another_products_page_is_no_proof(web: Web) -> None:
    lost = await _lost(web, SHOP, DESK.format("$120"), is_found=False)
    web.put(SHOP, DESK.replace("Desk", "Lamp").format("Desk $118"))
    web.model.says["task_watch_setup"] = {**PRICE, "value": "118"}
    assert await found_again(lost, NOW) is None


async def test_an_answer_without_a_title_is_judged_by_what_stands_around_the_value(
    web: Web,
) -> None:
    said = '{"products": {"name": "%s", "price": 120, "currency": "USD"}}'
    lost = await _lost(web, SHOP, DESK.format("$120"))
    web.model.says["task_watch_plan"] = {"urls": [OTHER]}
    web.model.says["task_watch_setup"] = {**PRICE, "lines": [1]}
    web.put(OTHER, said % "Oak desk")
    assert await found_again(lost, NOW) is not None
    web.put(OTHER, said % "Lamp")
    assert await found_again(lost, NOW) is None


async def test_a_thing_that_moved_and_passed_its_limit_at_once_is_told_with_the_doubt(
    web: Web,
) -> None:
    lost = await _lost(web, SHOP, DESK.format("$120"))
    web.model.says["task_watch_plan"] = {"urls": [OTHER]}
    web.put(OTHER, DESK.format("$97"))
    web.model.says["task_watch_setup"] = {**PRICE, "value": "97"}
    found = await found_again(lost, NOW)
    assert found is not None
    finding = found[0].finding
    assert finding is not None
    assert (finding.text, OTHER in (finding.doubt or "")) == ("$97", True)


@pytest.mark.parametrize(
    ("label", "title", "is_it"),
    [
        ("iPhone 15 price", "Apple iPhone 15 (128 GB) | Croma", True),
        ("iPhone 15 price", "Apple iPhone 16 (128 GB) | Croma", False),
        # The number alone names nothing, and a number is all some things have.
        ("iPhone 15 price", "Clip Reading 15 (Lamp, 128 GB)", False),
        ("7741 status", "Order 7741", True),
        ("Stardew Valley Steam price", "Stardew Valley on GOG", True),
        ("Stardew Valley Steam price", "Valley of Gods", False),
        ("Walnut desk price", "Desk by Ikea", True),
        ("Price", "Anything", False),
    ],
)
async def test_a_page_has_to_name_what_was_watched(
    web: Web, label: str, title: str, is_it: bool
) -> None:
    lost = await _lost(web, SHOP, DESK.format("$120"))
    called = lost.watch.source.model_copy(update={"label": label})
    lost = replace(lost, watch=lost.watch.model_copy(update={"source": called}))
    web.model.says["task_watch_plan"] = {"urls": [OTHER]}
    web.put(OTHER, DESK.replace("Desk", title).format("$120"))
    assert (await found_again(lost, NOW) is not None) is is_it


async def test_a_list_is_followed_by_the_entries_it_had_and_what_is_new_there_is_told(
    web: Web,
) -> None:
    web.model.says["task_watch_setup"] = {"kind": "list", "which_list": "A"}
    lost = await _lost(web, JOBS, _jobs("Cook", "Driver", "Baker"))
    web.model.says["task_watch_plan"] = {"urls": [NEW_JOBS]}
    web.put(NEW_JOBS, _jobs("Pilot", "Clerk", "Guard"))
    assert await found_again(lost, NOW) is None
    web.put(NEW_JOBS, _jobs("Nurse", "Cook", "Driver"))
    found = await found_again(lost, NOW)
    assert found is not None
    assert found[0].finding is not None
    assert found[0].finding.text == "Nurse"


async def test_the_users_own_page_is_never_swapped_for_another(web: Web) -> None:
    lost = await _lost(web, SHOP, DESK.format("$120"), is_found=False)
    web.model.says["task_watch_plan"] = {"urls": [OTHER]}
    web.put(OTHER, DESK.format("$120"))
    asked = len(web.model.asked)
    assert await found_again(lost, NOW) is None
    assert len(web.model.asked) == asked


@pytest.mark.parametrize(
    ("price", "is_found", "is_offered"),
    [("$120", False, True), ("$190", False, False), ("$120", True, False)],
    ids=["the same", "something else", "GAIA's own find moves by itself"],
)
async def test_another_place_is_offered_for_the_users_own_page_when_it_shows_the_same(
    web: Web, price: str, is_found: bool, is_offered: bool
) -> None:
    lost = await _lost(web, SHOP, DESK.format("$120"), is_found=is_found)
    web.model.says["task_watch_plan"] = {"urls": [OTHER]}
    web.model.says["task_watch_setup"] = {**PRICE, "value": price}
    web.put(OTHER, DESK.format(price))
    offer = await found_elsewhere(lost, NOW)
    assert (offer is not None) is is_offered
    if offer is not None:
        assert (offer.source.url, offer.source.label, offer.reads) == (OTHER, "Desk", "$120")


async def test_the_users_own_page_is_set_up_anew_when_it_shows_it_somewhere_else(web: Web) -> None:
    lost = await _lost(web, SHOP, DESK.format("$120"), is_found=False)
    web.put(SHOP, "<title>Our shop</title><main><h1>Oak desk</h1><p>Now</p><i>Only $118</i></main>")
    web.model.says["task_watch_setup"] = {**PRICE, "label": "Oak desk price", "value": "118"}
    found = await found_again(lost, NOW)
    assert found is not None
    looked, source = found
    # It stays called what the user knows it as.
    assert (looked.value, source.url, source.label) == ("Only $118", SHOP, "Desk")


STATUS: dict[str, object] = {"kind": "state", "label": "Order 7741", "lines": [2]}
ORDER = "<title>Order 7741</title><h1>Order 7741</h1><p>Status</p><b>{}</b>"


@pytest.mark.parametrize(
    ("says", "is_believed"), [("On its way", True), ("on  its way", True), ("Unpaid", False)]
)
async def test_a_status_is_followed_to_a_place_that_says_the_same(
    web: Web, says: str, is_believed: bool
) -> None:
    web.model.says["task_watch_setup"] = {**STATUS, "every_change": True}
    lost = await _lost(web, SHOP, ORDER.format("On its way"))
    web.model.says["task_watch_plan"] = {"urls": [OTHER]}
    web.put(OTHER, ORDER.format(says))
    assert (await found_again(lost, NOW) is not None) is is_believed


async def test_what_never_said_anything_is_believed_nowhere(web: Web) -> None:
    lost = await _lost(web, SHOP, DESK.format("$120"))
    never = lost.watch.model_copy(update={"last_value": None})
    web.model.says["task_watch_plan"] = {"urls": [OTHER]}
    web.put(OTHER, DESK.format("$120"))
    assert await found_again(replace(lost, watch=never), NOW) is None


async def test_a_number_is_not_followed_to_where_only_a_word_can_be_watched(web: Web) -> None:
    lost = await _lost(web, SHOP, DESK.format("120 left"))
    web.model.says["task_watch_plan"] = {"urls": [OTHER]}
    web.model.says["task_watch_setup"] = {"kind": "state", "lines": [2], "every_change": True}
    web.put(OTHER, DESK.format("120 left"))
    assert await found_again(lost, NOW) is None


def _dark(for_: timedelta, sought: timedelta | None) -> tuple[TaskWatch, WatchMemory]:
    watch = TaskWatch.model_validate(
        {
            "sentence": "x",
            "template": "state",
            "source": {"rung": "page", "label": "x", "url": SHOP},
            "condition": {},
            "every_minutes": 60,
            "blind_since": NOW - for_,
        }
    )
    return watch, WatchMemory(sought_at=None if sought is None else NOW - sought)


@pytest.mark.parametrize(
    ("dark_for", "sought_ago", "is_time"),
    [
        (timedelta(minutes=59), None, False),
        (timedelta(hours=1), None, True),
        (timedelta(hours=9), timedelta(hours=8), False),
        (timedelta(hours=26), timedelta(hours=25), True),
        # Last looked for four days in, so not again before eight.
        (timedelta(days=7), timedelta(days=3), False),
        (timedelta(days=8), timedelta(days=4), True),
        # What was looked for in an earlier loss does not count for this one.
        (timedelta(hours=2), timedelta(hours=5), True),
        # Looked for in the very moment it went dark is looked for in this one.
        (timedelta(hours=2), timedelta(hours=2), False),
    ],
)
def test_it_is_looked_for_an_hour_in_and_then_less_and_less_often(
    dark_for: timedelta, sought_ago: timedelta | None, is_time: bool
) -> None:
    assert is_time_to_seek(*_dark(dark_for, sought_ago), NOW) is is_time


def test_what_is_in_sight_or_has_no_address_is_not_looked_for() -> None:
    watch, memory = _dark(timedelta(days=2), None)
    in_sight = watch.model_copy(update={"blind_since": None})
    searched = watch.model_copy(
        update={"source": watch.source.model_copy(update={"url": None, "query": "x"})}
    )
    assert not is_time_to_seek(in_sight, memory, NOW)
    assert not is_time_to_seek(searched, memory, NOW)
