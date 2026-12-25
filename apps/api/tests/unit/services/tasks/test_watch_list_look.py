"""One look at a list: how it is known again, what is new on it, and which of that is what was asked about."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest

from app.constants.tasks import BlindReason
from app.models.watch_models import WatchPick
from app.services.tasks.watching import questions
from app.services.tasks.watching.documents import read_page
from app.services.tasks.watching.lists import lists_on
from app.services.tasks.watching.looked import Proven, Unproven
from app.services.tasks.watching.page import Page
from app.services.tasks.watching.spots import Company, spot_at
from tests.watched_web import Watcher, Web, a_watch, line_at, told

NOW = datetime(2027, 1, 4, tzinfo=UTC)
URL = "https://jobs.example/"


@pytest.fixture
def web() -> Iterator[Web]:
    web = Web()
    with web.open():
        yield web


def _jobs(*titles: str, title: str = "Jobs") -> Page:
    rows = "".join(f"<li><a href='/job/{t.replace(' ', '-')}'>{t}</a></li>" for t in titles)
    return read_page(f"<title>{title}</title><h1>{title}</h1><ul>{rows}</ul>", URL)


async def _hiring(web: Web, counts: str | None) -> Watcher:
    page = _jobs("Cook", "Driver", "Baker")
    [found] = lists_on(page)
    pick = WatchPick(title=page.title, list_path=found.path)
    watcher = Watcher(a_watch("new_items", URL, pick, counts=counts), web, NOW)
    await watcher.begin(page)
    return watcher


async def test_a_list_nobody_added_to_costs_nothing(web: Web) -> None:
    jobs = await _hiring(web, "about design")
    for titles in (("Baker", "Cook", "Driver"), ("Cook", "Baker"), ("Cook", "Driver", "Baker")):
        assert told(await jobs.sees(_jobs(*titles))) is None
    assert web.model.asked == []


async def test_a_list_that_moved_to_other_tags_is_known_by_its_entries(web: Web) -> None:
    jobs = await _hiring(web, None)
    cards = "".join(
        f"<div class='c'><h3><a href='/job/{t}'>{t}</a></h3></div>"
        for t in ("Nurse", "Cook", "Driver", "Baker")
    )
    page = read_page(f"<title>Careers</title><h1>Join us</h1>{cards}", URL)
    assert told(await jobs.sees(page)) == "Nurse"


async def test_a_list_that_is_gone_is_not_a_quiet_one(web: Web) -> None:
    jobs = await _hiring(web, None)
    gone = read_page("<title>Jobs</title><h1>Jobs</h1><p>Loading</p>", URL)
    first, second = await jobs.sees(gone), await jobs.sees(gone)
    assert isinstance(first, Unproven)
    assert (first.reason, first.why) == (BlindReason.PAGE_CHANGED, "it shows something else")
    # The same page is not asked about twice a day, and what was made of it stands.
    assert second == Unproven(BlindReason.PAGE_CHANGED, "", first.memory)
    assert web.model.count("task_watch_list") == 1


async def test_a_page_that_says_its_list_is_empty_is_asked_about_once(web: Web) -> None:
    jobs = await _hiring(web, None)
    empty = read_page("<title>Jobs</title><h1>Jobs</h1><p>No open jobs</p>", URL)
    web.model.says["task_watch_list"] = {
        "same_thing": True,
        "empty_line": line_at(empty, "No open"),
    }
    for _ in range(3):
        looked = await jobs.sees(empty)
        assert isinstance(looked, Proven)
        assert (looked.value, looked.finding) == ("0 there now", None)
    assert web.model.count("task_watch_list") == 1
    assert told(await jobs.sees(_jobs("Nurse"))) == "Nurse"
    assert web.model.count("task_watch_list") == 1


async def test_a_list_down_to_its_last_entry_is_still_that_list(web: Web) -> None:
    jobs = await _hiring(web, None)
    assert told(await jobs.sees(_jobs("Baker"))) is None
    assert told(await jobs.sees(_jobs("Nurse", "Baker"))) == "Nurse"
    assert web.model.asked == []


@pytest.mark.parametrize("entry_line", [None, -1, 2])
async def test_an_emptiness_the_page_does_not_show_is_not_believed(
    web: Web, entry_line: int | None
) -> None:
    jobs = await _hiring(web, None)
    web.model.says["task_watch_list"] = {"same_thing": True, "empty_line": entry_line}
    looked = await jobs.sees(read_page("<title>Jobs</title><h1>Jobs</h1><p>Hm</p>", URL))
    assert isinstance(looked, Unproven)


async def test_when_every_entry_is_new_some_may_have_come_and_gone(web: Web) -> None:
    jobs = await _hiring(web, None)
    web.model.says["task_watch_list"] = {"same_thing": True, "which_list": "A"}
    some, all_new = ("Nurse", "Cook", "Driver"), ("Pilot", "Clerk", "Guard")
    looks = [await jobs.sees(_jobs(*titles)) for titles in (some, all_new, ("Vet", "Chef"))]
    assert [isinstance(x, Proven) and x.is_outrun for x in looks] == [False, True, False]
    # The same name at the same place is no proof when nothing on it is known.
    assert web.model.count("task_watch_list") == 2


async def test_two_known_entries_are_the_list_whatever_the_page_is_called_now(web: Web) -> None:
    jobs = await _hiring(web, None)
    assert told(await jobs.sees(_jobs("Cook", "Driver", "Nurse", title="Careers"))) == "Nurse"
    assert web.model.asked == []
    assert jobs.memory.pick.title == "Careers"


async def test_one_known_link_is_enough_at_the_same_place_on_the_same_page(web: Web) -> None:
    jobs = await _hiring(web, None)
    rows = "<li><a href='/job/Cook'>Chef</a></li><li><a href='/job/Vet'>Vet</a></li>"
    page = read_page(f"<title>Jobs</title><h1>Jobs</h1><ul>{rows}</ul>", URL)
    assert told(await jobs.sees(page)) == "Vet"
    assert web.model.asked == []


async def test_a_list_that_starts_empty_is_read_where_the_page_says_so(web: Web) -> None:
    empty = read_page("<p>No open jobs</p><h1>Jobs</h1>", URL)
    spots = [spot_at(Company(empty), 0)]
    jobs = Watcher(a_watch("new_items", URL, WatchPick(spots=spots)), web, NOW)
    await jobs.begin(empty)
    assert isinstance(await jobs.sees(empty), Proven)
    assert (jobs.memory.pick.spots, jobs.memory.pick.list_path) == (spots, None)
    assert web.model.asked == []
    web.model.says["task_watch_list"] = {"same_thing": True, "empty_line": 0}
    looked = await jobs.sees(read_page("<p>We are not hiring</p><h1>Jobs</h1>", URL))
    assert isinstance(looked, Proven)
    assert jobs.memory.pick.spots[0].text == "We are not hiring"
    assert jobs.memory.pick.list_path is None


@pytest.mark.parametrize(
    ("says", "is_told", "doubt"),
    [
        ({"counts": [102]}, "Pilot", None),
        ({"counts": [102], "maybe": [101]}, "Pilot; Nurse", None),
        ({"maybe": [101, 102]}, "Nurse; Pilot", "it may not be exactly what you meant"),
        ({}, None, None),
    ],
)
async def test_of_what_is_new_only_what_counts_is_told_and_a_maybe_with_the_doubt(
    web: Web, says: dict[str, object], is_told: str | None, doubt: str | None
) -> None:
    jobs = await _hiring(web, "a job outdoors")
    web.model.says["task_watch_count"] = says
    looked = await jobs.sees(_jobs("Nurse", "Pilot", "Cook", "Driver", "Baker"))
    assert told(looked) == is_told
    assert isinstance(looked, Proven)
    assert looked.value == "5 there now"
    if looked.finding is not None:
        assert looked.finding.doubt == doubt
        assert "; ".join(entry.title for entry in looked.finding.entries) == is_told
    assert told(await jobs.sees(_jobs("Nurse", "Pilot", "Cook", "Driver", "Baker"))) is None
    assert web.model.count("task_watch_count") == 1


async def test_a_long_list_of_new_things_is_asked_about_in_parts_and_none_is_left_out(
    web: Web,
) -> None:
    jobs = await _hiring(web, "a job outdoors")
    new = [f"Job {at:02}" for at in range(questions.ENTRIES_ASKED + 2)]
    web.model.says["task_watch_count"] = {"counts": [101], "maybe": [102]}
    page = _jobs(*new, "Cook", "Driver")
    assert told(await jobs.sees(page)) == "Job 00; Job 60; Job 01; Job 61"
    assert web.model.count("task_watch_count") == 2


def _with_notice(*notices: str) -> Page:
    beside = "Night shifts in a small team by the river. " * 5
    return read_page(
        "<title>Jobs</title><h1>Jobs</h1>"
        f"<ul><li><a href='/job/Vet'>Vet</a><p>{beside}</p></li>"
        "<li><a href='/job/Cook'>Cook</a></li><li><a href='/job/Driver'>Driver</a></li></ul>"
        + "".join(f"<p>{notice}</p>" for notice in notices),
        URL,
    )


async def test_what_was_asked_about_as_an_entry_is_not_asked_about_again_as_a_line(
    web: Web,
) -> None:
    jobs = await _hiring(web, "a job outdoors")
    page = _with_notice("We moved")
    assert told(await jobs.sees(page)) is None
    [_, (label, prompt)] = web.model.asked
    assert label == "task_watch_news"
    assert f"{line_at(page, 'We moved')}: " in prompt
    assert f"{line_at(page, 'Vet')}: " not in prompt
    assert f"{line_at(page, 'Night shifts')}: " not in prompt


async def test_news_beside_a_list_is_told_and_what_has_to_wait_is_not_forgotten(web: Web) -> None:
    jobs = await _hiring(web, "a job outdoors")
    for notices in (("One",), ("One", "Two")):
        assert told(await jobs.sees(_with_notice(*notices))) is None
    page = _with_notice("One", "Two", "Rangers wanted")
    web.model.says["task_watch_news"] = {"line": line_at(page, "Rangers"), "happened": True}
    assert told(await jobs.sees(page, after=timedelta(minutes=30))) is None
    assert web.model.count("task_watch_news") == 2
    assert told(await jobs.sees(page)) == "Rangers wanted"
    assert "At its usual place it reads '3 there now'." in web.model.asked[-1][1]


async def test_a_new_entry_is_known_by_its_title_too_when_all_links_move_later(web: Web) -> None:
    jobs = await _hiring(web, None)
    assert told(await jobs.sees(_jobs("Nurse", "Cook", "Driver", "Baker"))) == "Nurse"
    moved = "".join(
        f"<li><a href='/v2/{title}'>{title}</a></li>"
        for title in ("Nurse", "Cook", "Driver", "Baker")
    )
    page = read_page(f"<title>Jobs</title><h1>Jobs</h1><ul>{moved}</ul>", URL)
    assert told(await jobs.sees(page)) is None
