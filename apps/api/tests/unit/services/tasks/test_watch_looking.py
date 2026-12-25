"""One look at a page: what code settles by itself, what it asks the model, and that neither ends in a guess."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from app.constants.tasks import BlindReason
from app.models.task_models import TaskWatch
from app.models.watch_models import WatchMemory, WatchPick
from app.services.tasks.watching.beginning import first_look
from app.services.tasks.watching.documents import read_page
from app.services.tasks.watching.lists import lists_on
from app.services.tasks.watching.looked import Look, Proven, Unproven, Watched
from app.services.tasks.watching.looking import look
from app.services.tasks.watching.page import Page
from app.services.tasks.watching.value_look import currency_at, spots_for
from tests.watched_web import Web

NOW = datetime(2027, 1, 4, tzinfo=UTC)
URL = "https://shop.example/desk"


def _page(price: str, *, title: str = "Desk", more: str = "") -> Page:
    return read_page(
        f"<title>{title} | Shop</title><h1>{title}</h1><p>Oak</p><b>{price}</b><p>Add to bag</p>{more}",
        URL,
    )


def _at(page: Page, words: str) -> int:
    return next(at for at, line in enumerate(page.lines) if words in line.text)


def _watch(template: str, pick: WatchPick, **condition: Any) -> TaskWatch:
    return TaskWatch.model_validate(
        {
            "sentence": "tell me when it happens",
            "template": template,
            "source": {"rung": "page", "label": "Desk", "url": URL, "pick": pick.model_dump()},
            "condition": condition,
            "every_minutes": 60,
        }
    )


class Watcher:
    """A watch living from one look to the next, as its stored memory would have it."""

    def __init__(self, watch: TaskWatch, web: Web) -> None:
        self.watch, self.web, self.now = watch, web, NOW
        self._memory, self._seen = WatchMemory(), None

    async def begin(self, page: Page) -> None:
        looked = await first_look("u1", self.watch, page, self.now)
        assert isinstance(looked, Proven)
        self._memory, self._seen = looked.memory, looked.seen

    async def sees(self, page: Page, after: timedelta = timedelta(hours=1)) -> Look:
        assert self._seen is not None
        self.now += after
        looked = await look(Watched("u1", self.watch, self._memory, self._seen), page, self.now)
        self._memory = looked.memory
        if isinstance(looked, Proven):
            self._seen = looked.seen
        return looked


@pytest.fixture
def web() -> Iterator[Web]:
    web = Web()
    with web.open():
        yield web


@pytest.fixture
async def desk(web: Web) -> Watcher:
    page = _page("$120")
    pick = WatchPick(title=page.title, spots=spots_for(page, [_at(page, "$120")], 0))
    watcher = Watcher(_watch("threshold", pick, direction="below", value=100, unit="$"), web)
    await watcher.begin(page)
    return watcher


def _told(looked: Look) -> str | None:
    assert isinstance(looked, Proven), looked
    return None if looked.finding is None else looked.finding.text


def _see(web: Web, page: Page, words: str, value: str, happened: str, **more: Any) -> None:
    web.model.says["task_watch_look"] = {
        "same_thing": True,
        "lines": [_at(page, words)],
        "value": value,
        "happened": happened,
        "why": "as seen",
        **more,
    }


async def test_a_price_that_only_moves_costs_no_question(desk: Watcher) -> None:
    for price, told in (("$130", None), ("$100.00", None), ("$99.99", "$99.99"), ("$90", None)):
        assert _told(await desk.sees(_page(price))) == told
    assert desk.web.model.asked == []


async def test_it_is_told_again_only_after_it_was_over(desk: Watcher) -> None:
    prices = ["$90", "$80", "$120", "$70"]
    assert [_told(await desk.sees(_page(price))) for price in prices] == ["$90", None, None, "$70"]


async def test_a_name_that_says_more_in_both_places_may_be_another_thing(desk: Watcher) -> None:
    looked = await desk.sees(_page("$30", title="Desk lamp"))
    assert isinstance(looked, Unproven)
    assert looked.reason is BlindReason.PAGE_CHANGED
    assert desk.web.model.count("task_watch_look") == 1


async def test_the_same_puzzling_page_is_asked_about_once_a_day(desk: Watcher) -> None:
    lamp = _page("$30", title="Desk lamp")
    for _ in range(20):
        assert isinstance(await desk.sees(lamp), Unproven)
    assert desk.web.model.count("task_watch_look") == 1
    await desk.sees(lamp, after=timedelta(hours=5))
    assert desk.web.model.count("task_watch_look") == 2


async def test_what_the_model_finds_is_read_by_code_from_then_on(desk: Watcher) -> None:
    moved = "<p>Members pay less</p><i>Today {}</i>"
    page = _page("", more=moved.format("$110"))
    _see(desk.web, page, "Today", "110", "no")
    assert _told(await desk.sees(page)) is None
    assert _told(await desk.sees(_page("", more=moved.format("$95")))) == "Today $95"
    assert desk.web.model.count("task_watch_look") == 1


@pytest.mark.parametrize(
    ("value", "happened"),
    [
        # A number the page does not have; one that contradicts what is said of it; none at all.
        ("85", "yes"),
        ("130", "yes"),
        ("", "yes"),
    ],
)
async def test_an_answer_the_page_does_not_bear_out_is_not_believed(
    desk: Watcher, value: str, happened: str
) -> None:
    page = _page("", more="<i>Was $130, now $90 today</i>")
    _see(desk.web, page, "Was", value, happened)
    assert isinstance(await desk.sees(page), Unproven)


async def test_a_price_that_passes_though_the_model_says_no_is_theirs_to_judge(
    desk: Watcher,
) -> None:
    page = _page("", more="<i>Member price $90</i>")
    _see(desk.web, page, "Member", "90", "no", why="only for members")
    looked = await desk.sees(page)
    assert isinstance(looked, Proven)
    assert looked.finding is not None
    assert (looked.finding.text, looked.finding.doubt) == ("Member price $90", "only for members")


async def test_a_price_in_another_currency_is_not_compared(desk: Watcher) -> None:
    page = _page("€90")
    _see(desk.web, page, "€90", "90", "yes")
    looked = await desk.sees(page)
    assert isinstance(looked, Unproven)
    assert looked.why == "it shows the price in € now, not in $"


async def test_a_rate_turned_round_is_another_currency_though_the_first_is_the_same(
    web: Web,
) -> None:
    page = _page("1.00 USD = 92.87 INR")
    pick = WatchPick(title=page.title, spots=spots_for(page, [_at(page, "92.87")], 1))
    unit = currency_at(pick.spots[0])
    assert unit == "₹"
    rate = Watcher(_watch("threshold", pick, direction="below", value=90, unit=unit), web)
    await rate.begin(page)
    turned = _page("1.00 USD = 1.09 EUR")
    _see(web, turned, "1.09", "1.09", "yes")
    assert isinstance(await rate.sees(turned), Unproven)


@pytest.mark.parametrize("value", ["", "0", "Free"])
async def test_what_happened_in_words_is_told_with_the_doubt_and_only_once(
    desk: Watcher, value: str
) -> None:
    page = _page("Free this week")
    _see(desk.web, page, "Free", value, "yes")
    looked = await desk.sees(page)
    assert isinstance(looked, Proven)
    assert looked.finding is not None
    assert (looked.finding.text, looked.finding.doubt) == ("Free this week", "as seen")
    assert _told(await desk.sees(page)) is None
    assert desk.web.model.count("task_watch_look") == 1


@pytest.mark.parametrize(("value", "happened"), [("", "no"), ("85", "yes")])
async def test_words_do_not_stand_for_a_price_that_is_only_missing(
    desk: Watcher, value: str, happened: str
) -> None:
    page = _page("Sold out")
    _see(desk.web, page, "Sold out", value, happened)
    assert isinstance(await desk.sees(page), Unproven)


async def test_a_page_that_contradicts_itself_is_told_with_the_doubt(desk: Watcher) -> None:
    page = _page("", more="<i>Price $130</i><p>Today only $90</p>")
    _see(
        desk.web, page, "Price $130", "130", "mixed", lines=[_at(page, "Price"), _at(page, "Today")]
    )
    looked = await desk.sees(page)
    assert isinstance(looked, Proven)
    assert looked.finding is not None
    assert (looked.finding.text, looked.finding.doubt) == ("Today only $90", "as seen")


async def test_a_passing_price_new_elsewhere_is_asked_about_and_others_are_not(
    desk: Watcher,
) -> None:
    assert _told(await desk.sees(_page("$120", more="<p>Chair $150</p><p>Lamp €20</p>"))) is None
    assert desk.web.model.asked == []
    deal = _page("$120", more="<p>With code OAK: $95</p>")
    desk.web.model.says["task_watch_news"] = {"line": _at(deal, "code"), "happened": True}
    assert _told(await desk.sees(deal)) == "With code OAK: $95"


async def test_news_from_a_line_nobody_can_find_is_told_with_the_doubt(desk: Watcher) -> None:
    deal = _page("$120", more="<p>Deal of the day $95</p>")
    desk.web.model.says["task_watch_news"] = {"line": 999, "happened": True, "why": "a deal"}
    looked = await desk.sees(deal)
    assert isinstance(looked, Proven)
    assert looked.finding is not None
    assert (looked.finding.text, looked.finding.doubt) == ("Deal of the day $95", "a deal")


async def test_a_line_that_waited_to_be_asked_about_is_asked_about_later(desk: Watcher) -> None:
    for n in range(1, 5):
        await desk.sees(_page("$120", more=f"<p>Deal {'x' * n} $9{n}</p>"))
    assert desk.web.model.count("task_watch_news") == 3
    last = _page("$120", more="<p>Deal xxxx $94</p>")
    desk.web.model.says["task_watch_news"] = {"line": _at(last, "Deal"), "happened": True}
    assert _told(await desk.sees(last)) == "Deal xxxx $94"


async def test_two_places_that_said_the_same_and_no_longer_do_are_looked_into(web: Web) -> None:
    said = '<script type="application/ld+json">{{"name":"Desk","offers":{{"price":{}}}}}</script>'
    page = _page("$120", more=said.format(120))
    lines = [_at(page, "$120"), next(at for at, x in enumerate(page.lines) if x.text == "120")]
    pick = WatchPick(title=page.title, spots=spots_for(page, lines, 0))
    desk = Watcher(_watch("threshold", pick, direction="below", value=100, unit="$"), web)
    await desk.begin(page)
    assert _told(await desk.sees(_page("$115", more=said.format(115)))) is None
    assert web.model.asked == []
    await desk.sees(_page("$115", more=said.format(90)))
    assert web.model.count("task_watch_look") == 1


async def _follow(web: Web, target: str | None, final: list[str]) -> Watcher:
    page = _page("On time", title="AI 101")
    pick = WatchPick(title=page.title, spots=spots_for(page, [_at(page, "On time")], None))
    flight = Watcher(_watch("state", pick, target=target, final_states=final), web)
    await flight.begin(page)
    return flight


async def test_every_change_of_a_state_is_told_until_the_last(web: Web) -> None:
    flight = await _follow(web, None, ["Landed"])
    told = []
    for state in ("Delayed", "delayed", "Boarding", "Landed"):
        looked = await flight.sees(_page(state, title="AI 101"))
        assert isinstance(looked, Proven)
        told.append(looked.finding and (looked.finding.text, looked.finding.is_over))
    assert told == [("Delayed", False), None, ("Boarding", False), ("Landed", True)]
    assert web.model.asked == []


async def test_a_state_that_is_not_the_one_is_asked_about_when_it_comes_and_not_again(
    web: Web,
) -> None:
    flight = await _follow(web, "boarding", [])
    late, back = _page("Delayed", title="AI 101"), _page("On time", title="AI 101")
    _see(web, late, "Delayed", "", "no")
    pages = (late, late, late, back, back)
    assert [_told(await flight.sees(page)) for page in pages] == [None] * 5
    assert web.model.count("task_watch_look") == 2
    assert _told(await flight.sees(_page("Boarding", title="AI 101"))) == "Boarding"


async def test_two_things_that_have_to_be_true_together_are_judged_together(web: Web) -> None:
    def shop(price: str, stock: str) -> Page:
        return _page(price, more=f"<div class='stock'><p>{stock}</p></div><p>Ships in May</p>")

    page = shop("$600", "Sold out")
    lines = [_at(page, "$600"), _at(page, "Sold out")]
    pick = WatchPick(title=page.title, spots=spots_for(page, lines, None))
    desk = Watcher(_watch("state", pick, target="in stock and under $500"), web)
    await desk.begin(page)
    for price, stock in (("$450", "Sold out"), ("$600", "In stock"), ("$600", "Sold out")):
        _see(web, page, "$600", "", "no", lines=lines)
        assert _told(await desk.sees(shop(price, stock))) is None
    _see(web, page, "$600", "", "yes", lines=lines)
    assert _told(await desk.sees(shop("$450", "In stock"))) == "$450"


async def test_a_line_that_meant_nothing_before_is_asked_about_again_once_the_state_changed(
    web: Web,
) -> None:
    def shop(price: str, stock: str) -> Page:
        return _page(stock, more=f"<div class='buy'><p>{price}</p></div>")

    page = shop("$600", "Sold out")
    pick = WatchPick(title=page.title, spots=spots_for(page, [_at(page, "Sold out")], None))
    desk = Watcher(_watch("state", pick, target="in stock and under $500"), web)
    await desk.begin(page)
    assert _told(await desk.sees(shop("$450", "Sold out"))) is None
    assert _told(await desk.sees(shop("$600", "Sold out"))) is None
    _see(web, page, "Sold out", "", "no")
    assert _told(await desk.sees(shop("$600", "In stock"))) is None
    both = shop("$450", "In stock")
    web.model.says["task_watch_news"] = {"line": _at(both, "$450"), "happened": True}
    assert _told(await desk.sees(both, after=timedelta(days=1))) == "$450"


def _jobs(*titles: str, title: str = "Jobs") -> Page:
    rows = "".join(f"<li><a href='/job/{t.replace(' ', '-')}'>{t}</a></li>" for t in titles)
    return read_page(f"<title>{title}</title><h1>{title}</h1><ul>{rows}</ul>", URL)


async def _hiring(web: Web, counts: str | None) -> Watcher:
    page = _jobs("Cook", "Driver", "Baker")
    [found] = lists_on(page)
    pick = WatchPick(title=page.title, list_path=found.path)
    watcher = Watcher(_watch("new_items", pick, counts=counts), web)
    await watcher.begin(page)
    return watcher


async def test_a_list_nobody_added_to_costs_nothing(web: Web) -> None:
    jobs = await _hiring(web, "about design")
    for titles in (("Baker", "Cook", "Driver"), ("Cook", "Baker"), ("Cook", "Driver", "Baker")):
        assert _told(await jobs.sees(_jobs(*titles))) is None
    assert web.model.asked == []


async def test_a_list_that_moved_to_other_tags_is_known_by_its_entries(web: Web) -> None:
    jobs = await _hiring(web, None)
    cards = "".join(
        f"<div class='c'><h3><a href='/job/{t}'>{t}</a></h3></div>"
        for t in ("Nurse", "Cook", "Driver", "Baker")
    )
    page = read_page(f"<title>Careers</title><h1>Join us</h1>{cards}", URL)
    assert _told(await jobs.sees(page)) == "Nurse"


async def test_a_list_that_is_gone_is_not_a_quiet_one(web: Web) -> None:
    jobs = await _hiring(web, None)
    looked = await jobs.sees(read_page("<title>Jobs</title><h1>Jobs</h1><p>Loading</p>", URL))
    assert isinstance(looked, Unproven)


async def test_a_page_that_says_its_list_is_empty_is_asked_about_once(web: Web) -> None:
    jobs = await _hiring(web, None)
    empty = read_page("<title>Jobs</title><h1>Jobs</h1><p>No open jobs</p>", URL)
    web.model.says["task_watch_list"] = {"same_thing": True, "empty_line": _at(empty, "No open")}
    for _ in range(3):
        looked = await jobs.sees(empty)
        assert isinstance(looked, Proven)
        assert (looked.value, looked.finding) == ("0 there now", None)
    assert web.model.count("task_watch_list") == 1
    assert _told(await jobs.sees(_jobs("Nurse"))) == "Nurse"
    assert web.model.count("task_watch_list") == 1


async def test_a_list_down_to_its_last_entry_is_still_that_list(web: Web) -> None:
    jobs = await _hiring(web, None)
    assert _told(await jobs.sees(_jobs("Baker"))) is None
    assert _told(await jobs.sees(_jobs("Nurse", "Baker"))) == "Nurse"
    assert web.model.asked == []


@pytest.mark.parametrize("entry_line", [None, 99])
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
    outrun = [await jobs.sees(_jobs(*titles)) for titles in (some, all_new)]
    assert [isinstance(x, Proven) and x.is_outrun for x in outrun] == [False, True]
