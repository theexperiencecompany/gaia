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
from app.services.tasks.watching.moving import found_again, is_time_to_seek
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
    [("$120", True), ("$115", True), ("$101", True), ("$190", False), ("€120", False)],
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
        assert (source.url, looked.value, looked.finding) == (OTHER, price, None)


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
        ("Stardew Valley Steam price", "Stardew Valley on GOG", True),
        ("Stardew Valley Steam price", "Valley of Gods", False),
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


async def test_the_users_own_page_is_set_up_anew_when_it_shows_it_somewhere_else(web: Web) -> None:
    lost = await _lost(web, SHOP, DESK.format("$120"), is_found=False)
    web.put(SHOP, "<title>Our shop</title><h1>Oak desk</h1><p>Now</p><i>Only $118</i>")
    web.model.says["task_watch_setup"] = {**PRICE, "value": "118"}
    found = await found_again(lost, NOW)
    assert found is not None
    assert (found[0].value, found[1].url) == ("Only $118", SHOP)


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
    ],
)
def test_it_is_looked_for_an_hour_in_and_then_less_and_less_often(
    dark_for: timedelta, sought_ago: timedelta | None, is_time: bool
) -> None:
    assert is_time_to_seek(*_dark(dark_for, sought_ago), NOW) is is_time
