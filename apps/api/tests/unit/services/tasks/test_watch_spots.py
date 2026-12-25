"""Knowing a place on a page again: sure of the same line through a redesign, never sure of another."""

from __future__ import annotations

import pytest

from app.models.watch_models import WatchSpot
from app.services.tasks.watching import spots
from app.services.tasks.watching.documents import read_page
from app.services.tasks.watching.page import Page
from app.services.tasks.watching.spots import (
    Company,
    Found,
    _Sought,
    find,
    is_same_name,
    is_sure,
    is_there,
    spot_at,
)

URL = "https://shop.example/desk"
PAGE = (
    "<title>Desk</title><header><a href='/'>Home</a><a href='/sale'>Sale</a></header>"
    "<main><h1>Desk</h1><p class='kicker'>Solid oak</p><div class='buy'><span class='price'>{price}</span>"
    "<button>Add to bag</button><p class='ship'>Free shipping over $50</p></div></main>"
    "<section><h2>Goes well with</h2><div class='card'><p>Lamp</p><span class='price'>$19</span></div>"
    "<div class='card'><p>Chair</p><span class='price'>$75</span></div></section>"
)


def _page(html: str) -> Page:
    return read_page(html, URL)


def _spot(page: Page, text: str) -> WatchSpot:
    at = next(at for at, line in enumerate(page.lines) if line.text == text)
    return spot_at(Company(page), at)


def _found(spot: WatchSpot, page: Page) -> tuple[str | None, bool]:
    company = Company(page)
    found = find(spot, company)
    return (None if found is None else page.lines[found.at].text), is_sure(spot, found, company)


DESK = _spot(_page(PAGE.format(price="$120")), "$120")


@pytest.mark.parametrize("price", ["$120", "$90", "$1,299.00", "$75", "$19"])
def test_a_new_price_in_its_place_is_sure(price: str) -> None:
    assert _found(DESK, _page(PAGE.format(price=price))) == (price, True)


def test_every_line_of_a_page_is_found_again_where_it_is() -> None:
    page = _page(PAGE.format(price="$120"))
    company = Company(page)
    for at in range(len(page.lines)):
        spot = spot_at(company, at)
        found = find(spot, company)
        assert found is not None
        assert (found.at, is_sure(spot, found, company)) == (at, True)


@pytest.mark.parametrize(
    ("change", "to"),
    [
        ("class='price'", "class='x-19fz'"),
        ("<main>", "<main><p>Winter sale: 20% off lamps</p>"),
        ("<header>", "<header><a href='/new'>New in</a>"),
    ],
)
def test_a_new_build_or_a_banner_does_not_shake_it(change: str, to: str) -> None:
    assert _found(DESK, _page(PAGE.format(price="$90").replace(change, to))) == ("$90", True)


@pytest.mark.parametrize(
    "html",
    [
        # The price is gone, and only those of other things are left.
        PAGE.format(price="Sold out"),
        PAGE.replace("<span class='price'>{price}</span>", ""),
        # Another figure stands beside it.
        PAGE.format(price="$90").replace("<button>", "<span class='price'>$110</span><button>"),
        # Its words changed around the number.
        PAGE.format(price="From $90"),
        PAGE.format(price="$10/month"),
        PAGE.format(price="~$120~ $90"),
        "<title>Desk</title><p>We are down for maintenance.</p>",
    ],
)
def test_where_anything_could_be_mistaken_it_is_not_sure(html: str) -> None:
    assert _found(DESK, _page(html))[1] is False


def test_a_status_that_changed_its_words_is_still_there_though_not_the_same() -> None:
    rows = "<h1>Status</h1><ul><li><b>API</b><p>{}</p></li><li><b>Mail</b><p>Up</p></li></ul>"
    spot = _spot(_page(rows.format("Fine")), "Fine")
    company = Company(_page(rows.format("Major outage")))
    found = find(spot, company)
    assert found is not None
    assert company.page.lines[found.at].text == "Major outage"
    assert is_there(spot, found, company)
    assert not is_sure(spot, found, company)


@pytest.fixture(autouse=True)
def _nothing_worked_out_before() -> None:
    spots._alike_paths.cache_clear()


def _likeness(before: str, now: str, text: str = "$120") -> float:
    """Return how alike the likeliest line of a page is to the line that said text."""
    found = find(_spot(_page(before), text), Company(_page(now)))
    assert found is not None
    return round(found.likeness, 6)


#: Enough below it that the page is not one small box, whose lines all stand in one row.
REST = "<h2>More</h2>" + "".join(f"<p>Something else {x}</p>" for x in "abcdefghijklmnop")
OAK = (
    "<h1>Oak desk</h1><p>One</p><p>Two</p><div><b class='price'>$120</b></div>"
    f"<p>Three</p><p>Four</p>{REST}"
)


@pytest.mark.parametrize(
    ("change", "to", "likeness"),
    [
        ("$120", "$95", 1.0),
        ("$120", "From $95", 0.85),
        ("class='price'", "class='cost'", 0.92),
        ("class='price'", "class='price total'", 0.96),
        # Half the tags down to it are the same.
        ("<div><b class='price'>$120</b></div>", "<main><b class='price'>$120</b></main>", 0.925),
        # Its heading keeps one word of three, and stands three lines before it: 1 of 13.
        ("Oak desk", "Oak lamp", round(1 - 0.2 * 2 / 3 - 0.42 / 13, 6)),
        # Right beside it weighs 3 of 13, one further off 2.
        ("<p>Two</p>", "<p>Ten</p>", round(1 - 0.42 * 3 / 13, 6)),
        ("<p>Four</p>", "<p>Five</p>", round(1 - 0.42 * 2 / 13, 6)),
        # The same words twice stand for one line each.
        ("<p>Two</p>", "<p>One</p>", round(1 - 0.42 * 3 / 13, 6)),
    ],
)
def test_all_that_stands_around_a_line_tells_how_alike_it_is(
    change: str, to: str, likeness: float
) -> None:
    assert _likeness(OAK, OAK.replace(change, to)) == likeness


def test_what_stood_around_twice_has_to_stand_there_twice() -> None:
    twice = OAK.replace("<p>One</p>", "<p>Two</p>")
    assert _likeness(twice, twice) == 1.0
    assert _likeness(twice, OAK) == round(1 - 0.42 * 2 / 13, 6)


def test_a_line_that_stood_alone_is_less_alike_in_company() -> None:
    assert _likeness("<p>$120</p>", "<p>$120</p>") == 1.0
    assert _likeness("<p>$120</p>", "<p>$120</p><p>New</p>") == 0.79


def test_what_stands_in_its_row_counts_beside_what_stands_near() -> None:
    rows = "<h2>Desks</h2><ul><li><p>Oak</p><p>Solid</p><p>$120</p></li><li><p>Ash</p><p>Thin</p></li></ul>"
    assert _likeness(rows, rows) == 1.0
    # Oak is one of two in the row, and two lines away: 2 of 11.
    assert _likeness(rows, rows.replace("Oak", "Elm")) == round(1 - 0.1 - 0.22 * 2 / 11, 6)


FIELDS = (
    '{{"shop": "Oak and co", "desk": {{"name": "{name}", "price": {price}, "currency": "{currency}"}},'
    ' "lamp": {{"name": "Lamp", "price": 20, "currency": "EUR"}}}}'
)


@pytest.mark.parametrize(
    ("name", "currency", "likeness"),
    [
        ("Oak desk", "USD", 1.0),
        ("Oak desk", "EUR", 0.7),
        # Its name is a fact beside it too.
        ("Oak lamp", "USD", round(0.5 + 0.2 / 3, 6)),
    ],
)
def test_a_field_is_known_by_its_path_its_things_name_and_its_other_facts(
    name: str, currency: str, likeness: float
) -> None:
    before = _page(FIELDS.format(name="Oak desk", price=120, currency="USD"))
    now = Company(_page(FIELDS.format(name=name, price=95, currency=currency)))
    spot = _spot(before, "120")
    assert spot.before == ["oak desk", "usd"]
    found = find(spot, now)
    assert found is not None
    assert (now.page.lines[found.at].text, round(found.likeness, 6)) == ("95", likeness)
    assert is_sure(spot, found, now) is (likeness == 1.0)


def test_a_field_of_the_whole_answer_has_the_other_ones_beside_it() -> None:
    page = _page('{"name": "Oak desk", "price": 120, "lamp": {"name": "Lamp"}}')
    assert _spot(page, "120").before == ["oak desk"]


def test_what_a_page_says_in_its_head_has_its_own_kind_beside_it() -> None:
    head = "".join(
        f"<meta property='{name}' content='{said}'>"
        for name, said in (
            ("og:title", "Oak desk"),
            ("product:price:amount", "120"),
            ("product:price:currency", "USD"),
        )
    )
    assert _spot(_page(f"{head}<p>Oak</p>"), "120").before == ["usd"]


def test_other_words_in_a_place_need_less_and_the_same_words_or_a_field_more() -> None:
    def is_still_there(before: str, now: str, text: str) -> bool:
        spot, company = _spot(_page(before), text), Company(_page(now))
        return is_there(spot, find(spot, company), company)

    status = OAK.replace("$120", "Fine")
    renamed = status.replace("class='price'", "class='cost'")
    assert is_still_there(status, renamed.replace("Fine", "Outage"), "Fine")
    # As much is lost here, but these are the words a proven line would still say.
    moved = status.replace("<p>Two</p>", "<p>Ten</p>").replace("<p>Three</p>", "<p>Six</p>")
    assert not is_still_there(status, moved, "Fine")
    stock = '{"desk": {"name": "Oak", "stock": "%s", "place": "%s"}}'
    assert is_still_there(stock % ("yes", "Pune"), stock % ("no", "Pune"), "yes")
    assert not is_still_there(stock % ("yes", "Pune"), stock % ("no", "Goa"), "yes")


def test_how_alike_a_line_must_be_is_met_by_just_as_much_and_twins_are_closer_than_the_margin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = Company(_page(OAK.replace("class='price'", "class='cost'")))
    spot = _spot(_page(OAK), "$120")
    found = find(spot, now)
    assert found is not None
    monkeypatch.setattr(spots, "SURE", found.likeness)
    assert is_there(spot, found, now)
    twins = Company(_page("<p>$120</p>" + REST + "<p class='cost'>$120</p>"))
    first = spot_at(twins, 0).model_copy(update={"before": [], "after": []})
    likely = _Sought(first)
    second = likely.likeness(twins, len(twins.page.lines) - 1)
    monkeypatch.setattr(spots, "_MARGIN", likely.likeness(twins, 0) - second)
    apart = find(first, twins)
    assert apart is not None
    assert apart.alike == (0,)


def test_a_shown_line_is_not_looked_for_among_fields() -> None:
    assert find(DESK, Company(_page('{"price": 120}'))) is None
    assert not is_there(DESK, None, Company(_page("<p>Desk</p>")))


TWINS = "<h2>Rooms</h2>" + "".join(
    f"<div><p>Sea view</p><b>{x}</b><p>Book</p></div>" for x in ("$120", "{second}", "$120")
)


def test_of_lines_nobody_can_tell_apart_the_one_that_says_it_still_is_taken() -> None:
    page = _page(TWINS.format(second="$90"))
    spot = _spot(page, "$90")
    company = Company(page)
    found = find(spot, company)
    assert found is not None
    assert page.lines[found.at].text == "$90"
    assert is_there(spot, found, company) is (len(spot.alike) == 1 or len(found.alike) > 1)


def test_lines_that_cannot_be_told_apart_are_sure_only_while_all_say_the_same() -> None:
    row = "<p>Room</p><b>{}</b><p>Room</p><b>{}</b><p>Room</p><b>{}</b><p>Room</p>"
    page = _page(row.format("$120", "$120", "$120"))
    at = [at for at, line in enumerate(page.lines) if line.text == "$120"][1]
    spot = spot_at(Company(page), at)
    assert len(spot.alike) > 1
    assert is_sure(spot, find(spot, Company(page)), Company(page))
    one_less = Company(_page(row.format("$120", "$120", "$90")))
    assert not is_there(spot, find(spot, one_less), one_less)


def test_the_first_of_equal_lines_is_the_likeliest() -> None:
    page = Company(_page("<p>Red</p>" * 7))
    spot = spot_at(page, 3).model_copy(update={"text": "Blue"})
    found = find(spot, page)
    assert isinstance(found, Found)
    # The third, the fourth and the fifth have six lines around them each.
    assert (found.at, found.alike) == (2, tuple(range(7)))


@pytest.mark.parametrize(
    ("one", "other", "is_same"),
    [
        ("Oak desk", "Oak desk - 20% off", True),
        ("Oak desk (3)", "Oak desk", True),
        ("Oak desk (3)", "Oak desk lamp", True),
        ("Oak desk", "Oak desk lamp", True),
        ("Oak desk lamp", "Oak desk", True),
        ("", "Oak desk", True),
        ("Oak desk", "", True),
        ("Oak desk", "Oak lamp", False),
    ],
)
def test_a_name_may_say_more_but_not_something_else(one: str, other: str, is_same: bool) -> None:
    assert is_same_name(one, other) is is_same
