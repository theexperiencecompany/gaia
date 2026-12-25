"""A watch is tried out before it is offered: one that would not notice its own event never is."""

from __future__ import annotations

from typing import Any

import pytest

from app.models.task_models import TaskWatch
from app.models.watch_models import WatchMemory, WatchPick, WatchSpot
from app.services.tasks.watching.documents import read_page
from app.services.tasks.watching.lists import lists_on
from app.services.tasks.watching.looked import Watched
from app.services.tasks.watching.page import Page
from app.services.tasks.watching.rehearsing import would_notice
from app.services.tasks.watching.seen import Seen
from app.services.tasks.watching.value_look import spots_for

URL = "https://shop.example/desk"


def _page(body: str) -> Page:
    return read_page(f"<title>Desk</title><h1>Desk</h1>{body}", URL)


def _notices(page: Page, pick: WatchPick, template: str, **condition: Any) -> bool:
    watch = TaskWatch.model_validate(
        {
            "sentence": "x",
            "template": template,
            "source": {"rung": "page", "label": "Desk", "url": URL},
            "condition": condition,
            "every_minutes": 60,
        }
    )
    return would_notice(Watched("u1", watch, WatchMemory(pick=pick), Seen()), page)


def _spots(page: Page, words: str, number: int | None = 0) -> WatchPick:
    at = next(at for at, line in enumerate(page.lines) if words in line.text)
    return WatchPick(title=page.title, spots=spots_for(page, [at], number))


@pytest.mark.parametrize(("direction", "limit"), [("below", 100), ("above", 150)])
def test_a_price_in_its_place_is_noticed_on_either_side(direction: str, limit: float) -> None:
    page = _page("<p>Oak</p><b>$120.50</b><p>Add to bag</p>")
    assert _notices(page, _spots(page, "$120"), "threshold", direction=direction, value=limit)


def test_the_right_number_of_a_line_is_the_one_that_has_to_pass() -> None:
    page = _page("<p>Oak</p><b>2 for $240, or $120 each</b><p>Add to bag</p>")
    assert _notices(page, _spots(page, "$120", 2), "threshold", direction="below", value=100)


def test_a_number_that_is_not_on_its_line_can_not_pass() -> None:
    page = _page("<p>Oak</p><b>$120</b><p>Add to bag</p>")
    [spot] = _spots(page, "$120").spots
    for number in (1, 5):
        missing = WatchPick(title="Desk", spots=[spot, spot.model_copy(update={"number": number})])
        assert not _notices(page, missing, "threshold", direction="below", value=100)


def test_a_price_among_others_just_like_it_is_noticed_since_then_the_model_looks() -> None:
    row = "<p>Room</p><b>$120</b>" * 5
    page = _page(row)
    at = [at for at, line in enumerate(page.lines) if line.text == "$120"][2]
    pick = WatchPick(title=page.title, spots=spots_for(page, [at], 0))
    assert len(pick.spots[0].alike) > 1
    assert _notices(page, pick, "threshold", direction="below", value=100)


def test_a_limit_nobody_named_can_never_be_noticed() -> None:
    page = _page("<p>Oak</p><b>$120</b>")
    assert not _notices(page, _spots(page, "$120"), "threshold", direction="below")


def test_a_place_that_is_not_there_can_not_be_followed() -> None:
    page = _page("<p>Oak</p><b>$120</b>")
    gone = WatchPick(title="Desk", spots=[WatchSpot(text="$7", path="table/tr/td", heading="Tea")])
    for template in ("threshold", "state"):
        assert not _notices(page, gone, template, direction="below", value=100)
        nothing = WatchPick(title="Desk")
        assert not _notices(page, nothing, template, direction="below", value=100)


def test_a_list_notices_a_new_entry_at_its_top_and_an_empty_one_has_to_say_so() -> None:
    page = _page("<ul><li><a href='/1'>Cook</a></li><li><a href='/2'>Driver</a></li></ul>")
    [found] = lists_on(page)
    assert _notices(page, WatchPick(title="Desk", list_path=found.path), "new_items")
    assert not _notices(page, WatchPick(title="Desk", list_path="table/tr"), "new_items")
    empty = _page("<p>No jobs right now</p>")
    assert _notices(empty, _spots(empty, "No jobs", None), "new_items")
    assert not _notices(page, _spots(empty, "No jobs", None), "new_items")
