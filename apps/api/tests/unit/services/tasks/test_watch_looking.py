"""One look at a page: what code settles by itself, what it asks the model, and that neither ends in a guess."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from itertools import takewhile
from typing import Any

import pytest

from app.constants.tasks import BlindReason
from app.models.task_models import WatchCondition
from app.models.watch_models import WatchPick
from app.services.tasks.watching import value_look
from app.services.tasks.watching.documents import read_page
from app.services.tasks.watching.looked import Finding, Proven, Unproven, shown_value
from app.services.tasks.watching.page import Page
from app.services.tasks.watching.spots import Company, find
from app.services.tasks.watching.value_look import (
    currency_at,
    has_number,
    number_at,
    passes,
    spots_for,
)
from tests.watched_web import Watcher, Web, a_watch, line_at, told

NOW = datetime(2027, 1, 4, tzinfo=UTC)
URL = "https://shop.example/desk"


def _page(price: str, *, title: str = "Desk", more: str = "") -> Page:
    return read_page(
        f"<title>{title} | Shop</title><h1>{title}</h1><p>Oak</p><b>{price}</b><p>Add to bag</p>{more}",
        URL,
    )


@pytest.fixture
def web() -> Iterator[Web]:
    web = Web()
    with web.open():
        yield web


@pytest.fixture
async def desk(web: Web) -> Watcher:
    page = _page("$120")
    pick = WatchPick(title=page.title, spots=spots_for(page, [line_at(page, "$120")], 0))
    watcher = Watcher(
        a_watch("threshold", URL, pick, direction="below", value=100, unit="$"), web, NOW
    )
    await watcher.begin(page)
    return watcher


def _see(web: Web, page: Page, words: str, value: str, happened: str, **more: Any) -> None:
    web.model.says["task_watch_look"] = {
        "same_thing": True,
        "lines": [line_at(page, words)],
        "value": value,
        "happened": happened,
        "why": "as seen",
        **more,
    }


def _doubt(watcher: Watcher) -> tuple[str, ...]:
    """Return what the model was last told to look into: the doubt, and the likeliest lines."""
    [*_, (_, prompt)] = [each for each in watcher.web.model.asked if each[0] == "task_watch_look"]
    [_, _, _, *rest] = prompt.split("\n")
    return tuple(takewhile(lambda line: not line.startswith("The page as it is now"), rest))


async def test_a_price_that_only_moves_costs_no_question(desk: Watcher) -> None:
    for price, says in (("$130", None), ("$100.00", None), ("$99.99", "$99.99"), ("$90", None)):
        assert told(await desk.sees(_page(price))) == says
    assert desk.web.model.asked == []


async def test_it_is_told_again_only_after_it_was_over(desk: Watcher) -> None:
    prices = ["$90", "$80", "$120", "$70"]
    assert [told(await desk.sees(_page(price))) for price in prices] == ["$90", None, None, "$70"]


async def test_a_name_that_says_more_in_both_places_may_be_another_thing(desk: Watcher) -> None:
    looked = await desk.sees(_page("$30", title="Desk lamp"))
    assert isinstance(looked, Unproven)
    assert (looked.reason, looked.why) == (BlindReason.PAGE_CHANGED, "it shows something else")
    assert _doubt(desk) == (
        "The page names something else now.",
        "Where it said '$120', the likeliest line now is 2: '$30'.",
    )


async def test_the_same_puzzling_page_is_asked_about_once_a_day(desk: Watcher) -> None:
    lamp = _page("$30", title="Desk lamp")
    first = await desk.sees(lamp)
    for _ in range(19):
        # The reason given first stands: a later look has none of its own.
        assert await desk.sees(lamp) == Unproven(BlindReason.PAGE_CHANGED, "", first.memory)
    assert desk.web.model.count("task_watch_look") == 1
    await desk.sees(lamp, after=timedelta(hours=5))
    assert desk.web.model.count("task_watch_look") == 2


async def test_another_puzzling_page_is_asked_about_at_once(desk: Watcher) -> None:
    for name in ("Desk lamp", "Desk chair", "Desk lamp"):
        assert isinstance(await desk.sees(_page("$30", title=name)), Unproven)
    assert desk.web.model.count("task_watch_look") == 2
    # Under the same name too, unless only its numbers are others.
    for says in ("Ask for 1 price", "Ask for 2 prices", "Ask for 3 prices"):
        assert isinstance(await desk.sees(_page("", more=f"<i>{says}</i>")), Unproven)
    assert desk.web.model.count("task_watch_look") == 4


async def test_what_the_model_finds_is_read_by_code_from_then_on(desk: Watcher) -> None:
    moved = "<p>Members pay less</p><i>Today {}</i>"
    page = _page("", more=moved.format("$110"))
    _see(desk.web, page, "Today", "110", "no")
    looked = await desk.sees(page)
    assert isinstance(looked, Proven)
    assert (looked.value, looked.finding) == ("Today $110", None)
    assert _doubt(desk)[0] == "Where it was read looks different now."
    assert told(await desk.sees(_page("", more=moved.format("$95")))) == "Today $95"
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
    looked = await desk.sees(page)
    assert isinstance(looked, Unproven)
    assert (looked.reason, looked.why) == (BlindReason.PAGE_CHANGED, "as seen")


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
    assert looked.reason is BlindReason.PAGE_CHANGED
    assert looked.why == "it shows the price in € now, not in $"


async def test_a_rate_turned_round_is_another_currency_though_the_first_is_the_same(
    web: Web,
) -> None:
    page = _page("1.00 USD = 92.87 INR")
    pick = WatchPick(title=page.title, spots=spots_for(page, [line_at(page, "92.87")], 1))
    unit = currency_at(pick.spots[0])
    assert unit == "₹"
    rate = Watcher(
        a_watch("threshold", URL, pick, direction="below", value=90, unit=unit), web, NOW
    )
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
    assert told(await desk.sees(page)) is None
    assert desk.web.model.count("task_watch_look") == 1


@pytest.mark.parametrize(("value", "happened"), [("", "no"), ("85", "yes")])
async def test_words_do_not_stand_for_a_price_that_is_only_missing(
    desk: Watcher, value: str, happened: str
) -> None:
    page = _page("Sold out")
    _see(desk.web, page, "Sold out", value, happened)
    looked = await desk.sees(page)
    assert isinstance(looked, Unproven)
    assert (looked.reason, looked.why) == (BlindReason.PAGE_CHANGED, "as seen")


async def test_a_page_that_contradicts_itself_is_told_with_the_doubt(desk: Watcher) -> None:
    page = _page("", more="<i>Price $130</i><p>Today only $90</p>")
    _see(
        desk.web,
        page,
        "Price $130",
        "130",
        "mixed",
        lines=[line_at(page, "Price"), line_at(page, "Today")],
    )
    looked = await desk.sees(page)
    assert isinstance(looked, Proven)
    assert looked.finding is not None
    assert (looked.finding.text, looked.finding.doubt) == ("Today only $90", "as seen")


async def test_a_passing_price_new_elsewhere_is_asked_about_and_others_are_not(
    desk: Watcher,
) -> None:
    assert told(await desk.sees(_page("$120", more="<p>Chair $150</p><p>Lamp €20</p>"))) is None
    assert desk.web.model.asked == []
    deal = _page("$120", more="<p>With code OAK: $95</p>")
    desk.web.model.says["task_watch_news"] = {"line": line_at(deal, "code"), "happened": True}
    looked = await desk.sees(deal)
    assert isinstance(looked, Proven)
    assert looked.finding == Finding("With code OAK: $95")
    assert "At its usual place it reads '$120'." in desk.web.model.asked[-1][1]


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
    desk.web.model.says["task_watch_news"] = {"line": line_at(last, "Deal"), "happened": True}
    assert told(await desk.sees(last)) == "Deal xxxx $94"


async def test_two_places_that_said_the_same_and_no_longer_do_are_looked_into(web: Web) -> None:
    said = '<script type="application/ld+json">{{"name":"Desk","offers":{{"price":{}}}}}</script>'
    page = _page("$120", more=said.format(120))
    lines = [line_at(page, "$120"), next(at for at, x in enumerate(page.lines) if x.text == "120")]
    pick = WatchPick(title=page.title, spots=spots_for(page, lines, 0))
    desk = Watcher(
        a_watch("threshold", URL, pick, direction="below", value=100, unit="$"), web, NOW
    )
    await desk.begin(page)
    assert told(await desk.sees(_page("$115", more=said.format(115)))) is None
    assert web.model.asked == []
    await desk.sees(_page("$115", more=said.format(90)))
    assert _doubt(desk)[0] == "Lines that used to say the same no longer do."


async def _follow(web: Web, target: str | None, final: list[str]) -> Watcher:
    page = _page("On time", title="AI 101")
    pick = WatchPick(title=page.title, spots=spots_for(page, [line_at(page, "On time")], None))
    flight = Watcher(a_watch("state", URL, pick, target=target, final_states=final), web, NOW)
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
    looks = [await flight.sees(page) for page in pages]
    assert [(told(looked), looked.value) for looked in looks if isinstance(looked, Proven)] == [
        (None, says) for says in ("Delayed", "Delayed", "Delayed", "On time", "On time")
    ]
    assert web.model.count("task_watch_look") == 2
    assert _doubt(flight)[0] == "What it says there has changed."
    assert told(await flight.sees(_page("Boarding", title="AI 101"))) == "Boarding"


async def test_two_things_that_have_to_be_true_together_are_judged_together(web: Web) -> None:
    def shop(price: str, stock: str) -> Page:
        return _page(price, more=f"<div class='stock'><p>{stock}</p></div><p>Ships in May</p>")

    page = shop("$600", "Sold out")
    lines = [line_at(page, "$600"), line_at(page, "Sold out")]
    pick = WatchPick(title=page.title, spots=spots_for(page, lines, None))
    desk = Watcher(a_watch("state", URL, pick, target="in stock and under $500"), web, NOW)
    await desk.begin(page)
    for price, stock in (("$450", "Sold out"), ("$600", "In stock"), ("$600", "Sold out")):
        _see(web, page, "$600", "", "no", lines=lines)
        assert told(await desk.sees(shop(price, stock))) is None
    _see(web, page, "$600", "", "yes", lines=lines)
    assert told(await desk.sees(shop("$450", "In stock"))) == "$450"


async def test_a_line_that_meant_nothing_before_is_asked_about_again_once_the_state_changed(
    web: Web,
) -> None:
    def shop(price: str, stock: str) -> Page:
        return _page(stock, more=f"<div class='buy'><p>{price}</p></div>")

    page = shop("$600", "Sold out")
    pick = WatchPick(title=page.title, spots=spots_for(page, [line_at(page, "Sold out")], None))
    desk = Watcher(a_watch("state", URL, pick, target="in stock and under $500"), web, NOW)
    await desk.begin(page)
    assert told(await desk.sees(shop("$450", "Sold out"))) is None
    assert told(await desk.sees(shop("$600", "Sold out"))) is None
    _see(web, page, "Sold out", "", "no")
    assert told(await desk.sees(shop("$600", "In stock"))) is None
    both = shop("$450", "In stock")
    web.model.says["task_watch_news"] = {"line": line_at(both, "$450"), "happened": True}
    assert told(await desk.sees(both, after=timedelta(days=1))) == "$450"


async def test_a_page_retitled_as_something_else_is_doubted_whatever_its_heading_says(
    desk: Watcher,
) -> None:
    lamp = "<title>Lamp | Shop</title><h1>Desk</h1><p>Oak</p><b>$30</b><p>Add to bag</p>"
    assert isinstance(await desk.sees(read_page(lamp, URL)), Unproven)
    more = "<title>Oak desk | Shop</title><h1>Desk</h1><p>Oak</p><b>$30</b><p>Add to bag</p>"
    assert told(await desk.sees(read_page(more, URL))) == "$30"


async def test_a_longer_title_over_no_heading_at_all_is_doubted(web: Web) -> None:
    said = "<title>{}</title><p>Oak</p><b>$120</b><p>Add to bag</p>"
    page = read_page(said.format("Desk"), URL)
    pick = WatchPick(title=page.title, spots=spots_for(page, [line_at(page, "$120")], 0))
    desk = Watcher(a_watch("threshold", URL, pick, direction="below", value=100), web, NOW)
    await desk.begin(page)
    assert isinstance(await desk.sees(read_page(said.format("Desk lamp"), URL)), Unproven)
    assert web.model.count("task_watch_look") == 1


async def test_what_was_told_is_not_told_again_after_a_look_that_saw_it_unchanged(
    desk: Watcher,
) -> None:
    looks = [await desk.sees(_page(price)) for price in ("$90", "$90", "$80")]
    assert [told(looked) for looked in looks] == ["$90", None, None]
    assert [x.value for x in looks if isinstance(x, Proven)] == ["$90", "$90", "$80"]


async def test_the_watched_number_of_a_line_stays_the_watched_one(web: Web) -> None:
    page = _page("Was $80 now $120")
    pick = WatchPick(title=page.title, spots=spots_for(page, [line_at(page, "now")], 1))
    desk = Watcher(
        a_watch("threshold", URL, pick, direction="below", value=100, unit="$"), web, NOW
    )
    await desk.begin(page)
    says = [told(await desk.sees(_page(f"Was $80 now ${now}"))) for now in (110, 95, 130, 90)]
    assert says == [None, "Was $80 now $95", None, "Was $80 now $90"]
    assert web.model.asked == []


async def test_the_model_names_the_number_and_the_other_line_that_says_it(desk: Watcher) -> None:
    page = _page("", more="<i>Was $80 now $110</i><p>Pay $110 today</p><p>Ships in May</p>")
    at = [line_at(page, words) for words in ("Was", "Pay", "Ships")]
    _see(desk.web, page, "Was", "110", "no", lines=[at[0], -1, *at, len(page.lines)])
    assert told(await desk.sees(page)) is None
    spots = desk.memory.pick.spots
    assert [(spot.text, spot.number) for spot in spots] == [
        ("Was $80 now $110", 1),
        ("Pay $110 today", 0),
    ]
    assert desk.memory.pick.title == page.title


async def test_a_price_the_model_sees_pass_is_told_without_a_doubt(web: Web) -> None:
    page = _page("1.00 USD = 92.87 INR")
    pick = WatchPick(title=page.title, spots=spots_for(page, [line_at(page, "92.87")], 1))
    rate = Watcher(a_watch("threshold", URL, pick, direction="below", value=90, unit="₹"), web, NOW)
    await rate.begin(page)
    moved = _page("", more="<i>Today 1.00 USD = 85.10 INR</i>")
    _see(web, moved, "Today", "85.10", "yes")
    looked = await rate.sees(moved)
    assert isinstance(looked, Proven)
    assert looked.finding == Finding("Today 1.00 USD = 85.10 INR")


async def test_of_a_line_with_two_prices_the_one_that_passes_is_followed(desk: Watcher) -> None:
    page = _page("", more="<i>Price $130, members $90</i>")
    _see(desk.web, page, "Price", "130", "mixed")
    assert told(await desk.sees(page)) == "Price $130, members $90"
    assert desk.memory.pick.spots[0].number == 1


@pytest.mark.parametrize(
    ("happened", "doubt", "is_over"),
    [("yes", None, False), ("yes", None, True), ("mixed", "as seen", False)],
)
async def test_a_state_the_model_sees_is_told_with_its_doubt_and_whether_it_is_over(
    web: Web, happened: str, doubt: str | None, is_over: bool
) -> None:
    flight = await _follow(web, "boarding", [])
    page = _page("Gate open", title="AI 101")
    _see(web, page, "Gate", "", happened, is_over=is_over)
    looked = await flight.sees(page)
    assert isinstance(looked, Proven)
    assert looked.finding == Finding("Gate open", doubt=doubt, is_over=is_over)


@pytest.mark.parametrize(
    ("happened", "more"),
    [("yes", {"same_thing": False}), ("cannot_tell", {}), ("yes", {"lines": []})],
)
async def test_an_answer_that_is_none_is_not_taken_for_one(
    web: Web, happened: str, more: dict[str, object]
) -> None:
    flight = await _follow(web, "boarding", [])
    page = _page("Delayed", title="AI 101")
    _see(web, page, "Delayed", "", happened, **more)
    looked = await flight.sees(page)
    assert isinstance(looked, Unproven)
    assert (looked.reason, looked.why) == (BlindReason.PAGE_CHANGED, "as seen")


async def test_a_no_without_a_line_stands_for_the_line_that_is_surely_it(web: Web) -> None:
    flight = await _follow(web, "boarding", [])
    late = _page("Delayed", title="AI 101")
    _see(web, late, "Delayed", "", "no", lines=[])
    looked = await flight.sees(late)
    assert isinstance(looked, Proven)
    assert (looked.value, looked.finding) == ("Delayed", None)
    moved = read_page("<title>AI 101 | Shop</title><h2>Gates</h2><p>Ask at the desk</p>", URL)
    assert isinstance(await flight.sees(moved), Unproven)


async def test_a_place_with_nothing_of_its_kind_left_is_a_doubt_like_any_other(web: Web) -> None:
    said = '<script type="application/ld+json">{"name":"Desk","offers":{"price":120}}</script>'
    page = _page("$120", more=said)
    lines = [line_at(page, "$120"), next(at for at, x in enumerate(page.lines) if x.text == "120")]
    pick = WatchPick(title=page.title, spots=spots_for(page, lines, 0))
    desk = Watcher(a_watch("threshold", URL, pick, direction="below", value=100), web, NOW)
    await desk.begin(page)
    assert isinstance(await desk.sees(_page("$115")), Unproven)
    assert _doubt(desk) == (
        "Where it was read looks different now.",
        "Where it said '$120', the likeliest line now is 2: '$115'.",
    )


async def test_the_very_first_line_of_a_page_can_be_the_one(web: Web) -> None:
    flight = await _follow(web, "boarding", [])
    page = read_page("<title>AI 101 | Shop</title><p>Boarding now</p><h1>AI 101</h1>", URL)
    _see(web, page, "Boarding", "", "yes")
    assert told(await flight.sees(page)) == "Boarding now"


async def test_how_alike_a_line_must_be_is_met_by_just_as_much(
    web: Web, monkeypatch: pytest.MonkeyPatch
) -> None:
    flight = await _follow(web, "boarding", [])
    late = _page("Delayed", title="AI 101")
    found = find(flight.memory.pick.spots[0], Company(late))
    assert found is not None
    monkeypatch.setattr(value_look, "LIKELY", found.likeness)
    monkeypatch.setattr(value_look, "SURE", found.likeness)
    _see(web, late, "Delayed", "", "no", lines=[])
    looked = await flight.sees(late)
    assert isinstance(looked, Proven)
    assert looked.value == "Delayed"
    assert "the likeliest line now is 2: 'Delayed'" in _doubt(flight)[1]


async def test_of_a_long_page_the_model_is_shown_its_headings_and_the_likeliest_line(
    web: Web,
) -> None:
    filler = "".join(f"<p>Paragraph {n} about the weather in spring</p>" for n in range(400))

    def shop(name: str, price: str) -> Page:
        return read_page(
            f"<title>{name}</title>{filler}<main><h1>{name}</h1><p>Oak</p><b>{price}</b></main>{filler}",
            URL,
        )

    page = shop("Table", "9 left")
    pick = WatchPick(title=page.title, spots=spots_for(page, [line_at(page, "9 left")], None))
    table = Watcher(a_watch("state", URL, pick, target="sold out"), web, NOW)
    await table.begin(page)
    now = shop("Chair", "none left")
    assert isinstance(await table.sees(now), Unproven)
    [(_, prompt)] = web.model.asked
    assert f"\n{line_at(now, 'Chair')}: " in prompt
    assert f"{line_at(now, 'none left')}: none left\n" in prompt


@pytest.mark.parametrize(
    ("line", "is_asked"),
    [
        ("Lamp €20, desk $95", True),
        ("Desk €95", False),
        ("Desk 95", False),
        ("Fee $0.50", True),
        ("Delivery $0", False),
        ("Desk $100", False),
        ("Sizes 120, 130, 140, 150 and $90", False),
    ],
)
async def test_a_new_line_is_asked_about_when_it_has_a_passing_price_in_the_currency(
    desk: Watcher, line: str, is_asked: bool
) -> None:
    assert told(await desk.sees(_page("$120", more=f"<p>{line}</p>"))) is None
    assert desk.web.model.count("task_watch_news") == is_asked


def test_a_number_passes_only_on_its_side_of_a_limit_there_is() -> None:
    above, below = (WatchCondition(direction=side, value=100) for side in ("above", "below"))
    assert [passes(above, n) for n in (99.0, 100.0, 101.0, None)] == [False, False, True, False]
    assert [passes(below, n) for n in (99.0, 100.0, 101.0, None)] == [True, False, False, False]
    assert not passes(WatchCondition(direction="below"), 1.0)


@pytest.mark.parametrize(
    ("fields", "currency"),
    [
        ('"price": 120, "priceCurrency": "USD"', "$"),
        ('"price": 120, "note": "We take USD and more"', None),
        ('"price": 120, "note": "New"', None),
        ('"price": 120, "in": "US $"', "$"),
        ('"price": "€120", "priceCurrency": "USD"', "€"),
    ],
)
def test_the_currency_of_a_field_is_the_one_named_beside_it(
    fields: str, currency: str | None
) -> None:
    page = read_page(f'{{"desk": {{{fields}}}}}', URL)
    [spot] = spots_for(page, [line_at(page, "120")], 0)
    assert currency_at(spot) == currency


def test_the_currency_of_a_shown_line_is_never_taken_from_beside_it() -> None:
    page = read_page("<p>USD</p><b>120</b>", URL)
    [spot] = spots_for(page, [line_at(page, "120")], 0)
    assert currency_at(spot) is None


@pytest.mark.parametrize(
    ("value", "which", "is_there"),
    [("110", 1, True), ("$80.00", 0, True), ("7", 0, False), ("free", 0, False), (None, 0, False)],
)
def test_a_number_quoted_is_found_among_a_lines_own(
    value: str | None, which: int, is_there: bool
) -> None:
    said = "Was $80 now $110"
    assert (number_at(said, value), has_number(said, value)) == (which, is_there)


def test_a_value_is_read_from_at_most_four_places_and_only_where_they_say_it() -> None:
    page = read_page("".join(f"<p>{x}</p>" for x in ("5 a", "6 b", "1 or 5", "no", "5 c")), URL)
    assert [(x.text, x.number) for x in spots_for(page, range(5), 0)] == [("5 a", 0), ("1 or 5", 1)]
    assert [x.text for x in spots_for(page, range(5), None)] == ["5 a", "6 b", "1 or 5", "no"]
    # What the main line does not have cannot be said elsewhere.
    assert [x.text for x in spots_for(page, range(5), 3)] == ["5 a"]


async def test_a_puzzle_is_forgotten_once_the_page_is_known_again(desk: Watcher) -> None:
    for page in (_page("$30", title="Lamp"), _page("$120"), _page("$30", title="Lamp")):
        await desk.sees(page)
    assert desk.web.model.count("task_watch_look") == 2
    [puzzle] = desk.memory.puzzled_by
    assert len(puzzle) == 24


async def test_lines_that_mean_nothing_are_asked_about_less_and_less_often(desk: Watcher) -> None:
    async def asked_after(hours: int) -> tuple[int, timedelta]:
        lines = f"<p>Deal {'x' * desk.web.model.count('task_watch_news')} $95</p>"
        await desk.sees(_page("$120", more=lines), after=timedelta(hours=hours))
        assert desk.memory.ask_after is not None
        return desk.memory.ask_gap_minutes, desk.memory.ask_after - desk.now

    gaps = [await asked_after(hours) for hours in (1, 1, 1, 2, 4, 8, 16, 24, 25, 26)]
    assert [minutes / 60 for minutes, _ in gaps] == [0, 1, 2, 4, 8, 16, 24, 24, 24, 0]
    assert all(timedelta(minutes=minutes) == waits for minutes, waits in gaps)


def test_a_value_is_shown_without_what_the_page_crosses_out() -> None:
    assert shown_value("~$150~ $120  today") == "$120 today"
    assert shown_value("Now~$150~$120") == "Now $120"
    assert shown_value("~$150~") == "~$150~"
