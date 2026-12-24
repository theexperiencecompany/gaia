"""Knowing a place on a page again: sure of the same line through a redesign, never sure of another."""

from __future__ import annotations

import pytest

from app.models.watch_models import WatchSpot
from app.services.tasks.watching.documents import read_page
from app.services.tasks.watching.page import Page
from app.services.tasks.watching.spots import Company, find, is_sure, is_there, spot_at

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
