"""Starting a watch: what is refused, what it starts from, and how often it looks."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

from app.constants.tasks import BlindReason
from app.models.watch_models import WatchMemory, WatchPick
from app.schemas.tasks import WatchTriggerInput
from app.services.tasks.watching import beginning
from app.services.tasks.watching.beginning import (
    Watching,
    begin_watching,
    first_look,
    watch_of,
)
from app.services.tasks.watching.documents import read_page
from app.services.tasks.watching.lists import lists_on
from app.services.tasks.watching.looked import Unproven
from app.services.tasks.watching.seen import Seen
from app.services.tasks.watching.value_look import spots_for
from app.utils.errors import AppError
from tests.watched_web import Web

NOW = datetime(2027, 1, 4, tzinfo=UTC)
SHOP = "https://shop.example/desk"
SHOWS = (
    "<title>Desk</title><h1>Desk</h1><p>Oak</p><b>$120</b><p>In stock</p>"
    "<ul><li><a href='/1'>Lamp</a></li><li><a href='/2'>Chair</a></li></ul>"
)
UNDER_100: dict[str, object] = {"direction": "below", "value": 100}


def _picked(words: str | None) -> WatchPick:
    page = read_page(SHOWS, SHOP)
    if words is None:
        [found] = lists_on(page)
        return WatchPick(title=page.title, list_path=found.path)
    at = next(at for at, line in enumerate(page.lines) if line.text == words)
    return WatchPick(title=page.title, spots=spots_for(page, [at], 0 if "$" in words else None))


def _asked(
    template: str = "threshold",
    condition: dict[str, object] | None = None,
    every: int = 1,
    reads: str | None = "$120",
    **source: Any,
) -> WatchTriggerInput:
    pick = _picked(reads).model_dump()
    return WatchTriggerInput.model_validate(
        {
            "sentence": "tell me",
            "template": template,
            "source": {"rung": "page", "label": "Desk", "url": SHOP, "pick": pick, **source},
            "condition": UNDER_100 if condition is None else condition,
            "every_minutes": every,
        }
    )


@pytest.fixture
def web() -> Iterator[Web]:
    web = Web()
    web.put(SHOP, SHOWS)
    with web.open():
        yield web


async def _begun(asked: WatchTriggerInput) -> Watching:
    return await begin_watching("u1", asked, NOW)


@pytest.mark.parametrize(
    ("asked", "why"),
    [
        (_asked(condition={"direction": "below"}), "Say what number to watch for, and which side"),
        (_asked(condition={"value": 100}), "Say what number to watch for, and which side"),
        (_asked("reply_by", {}, rung="agent"), "Say when the reply is due"),
        (_asked(url=None), "This watch needs the address of what it watches"),
        (_asked(url="http://127.0.0.1/admin"), "GAIA can only watch public web addresses"),
        (_asked(pick=None), "This watch doesn't say what to read there"),
    ],
    ids=["no number", "no side", "no deadline", "no address", "inside", "nothing to read"],
)
async def test_a_watch_that_leaves_out_what_it_needs_is_refused_unread(
    web: Web, asked: WatchTriggerInput, why: str
) -> None:
    with pytest.raises(AppError, match=f"^{why}"):
        await _begun(asked)
    assert web.asked == []


@pytest.mark.parametrize(
    ("status", "body", "why"),
    [
        (401, "", "GAIA can't watch Desk: it asks for a sign-in"),
        (200, "<title>Desk</title><h1>Desk</h1><p>Oak</p><b>Call us</b>", "GAIA can't watch Desk:"),
    ],
    ids=["sign-in", "no number any more"],
)
async def test_a_page_gaia_cannot_read_is_refused_with_why(
    web: Web, status: int, body: str, why: str
) -> None:
    web.put(SHOP, body, status)
    with pytest.raises(AppError, match=f"^{why}"):
        await _begun(_asked())


@pytest.mark.parametrize(
    ("limit", "is_passed"),
    [
        ({"direction": "below", "value": 120}, False),
        ({"direction": "below", "value": 121}, True),
        ({"direction": "above", "value": 120}, False),
        ({"direction": "above", "value": 119}, True),
    ],
    ids=str,
)
async def test_a_limit_already_passed_is_left_for_the_first_check_to_tell(
    web: Web, limit: dict[str, object], is_passed: bool
) -> None:
    begun = await _begun(_asked(condition=limit))
    assert (begun.is_due_now, begun.noted.last_value) == (is_passed, "$120")
    assert begun.noted.memory is not None
    assert not begun.noted.memory.is_true


async def test_a_status_starts_from_what_it_is_now(web: Web) -> None:
    begun = await _begun(_asked("state", {}, reads="In stock"))
    assert (begun.noted.last_value, begun.is_due_now) == ("In stock", False)


async def test_a_site_starts_from_being_up_and_one_that_is_down_is_refused(web: Web) -> None:
    asked = _asked("uptime", {}, pick=None)
    begun = await _begun(asked)
    assert (begun.noted.last_value, begun.noted.last_checked_at) == ("up", NOW)
    web.cut(SHOP)
    with pytest.raises(AppError, match="^GAIA can't watch Desk yet: it doesn't answer right now$"):
        await _begun(asked)


async def test_an_app_is_read_as_the_one_who_asked(web: Web) -> None:
    read = AsyncMock(return_value=read_page(SHOWS, SHOP))
    asked = _asked(url=None, rung="connector", tool="SHOP_GET")
    with patch.object(beginning, "fetch", read):
        await _begun(asked)
    read.assert_awaited_once_with("u1", asked.source)
    assert web.asked == []


GONE = {"title": "Desks", "list_path": "ol/li/a"}


async def test_a_list_that_moved_since_it_was_shown_is_looked_for(web: Web) -> None:
    web.model.says["task_watch_list"] = {"same_thing": True, "which_list": "A"}
    begun = await _begun(_asked("new_items", {}, pick=GONE))
    assert begun.noted.last_value == "2 there now"
    assert begun.noted.memory is not None
    assert begun.noted.memory.pick == _picked(None)
    [(_, prompt)] = web.model.asked
    assert "Before, the page was 'Desks'." in prompt


@pytest.mark.parametrize(
    ("why", "said"),
    [("a cookie notice", "a cookie notice"), ("", "what you asked about isn't there")],
)
async def test_a_list_that_is_not_there_any_more_is_refused_with_why(
    web: Web, why: str, said: str
) -> None:
    web.model.says["task_watch_list"] = {"why": why}
    with pytest.raises(AppError, match=f"^GAIA can't watch Desk: {said}$"):
        await _begun(_asked("new_items", {}, pick=GONE))


async def test_a_list_with_nothing_on_it_starts_from_the_line_that_says_so(web: Web) -> None:
    says_so = _picked("In stock")
    begun = await _begun(_asked("new_items", {}, pick=says_so.model_dump()))
    assert begun.noted.last_value == "0 there now"
    assert begun.noted.memory is not None
    assert begun.noted.memory.pick == says_so
    assert web.model.asked == []


@pytest.mark.parametrize("is_sure", [True, False])
async def test_a_list_that_is_empty_now_is_still_looked_for_where_it_was(
    web: Web, is_sure: bool
) -> None:
    says_so = _picked("In stock" if is_sure else "Oak").spots
    if not is_sure:
        says_so[0] = says_so[0].model_copy(update={"text": "Nothing here", "alike": []})
        web.model.says["task_watch_list"] = {"same_thing": True, "empty_line": 3}
    asked = {**GONE, "spots": [spot.model_dump() for spot in says_so]}
    begun = await _begun(_asked("new_items", {}, pick=asked))
    assert (begun.noted.last_value, len(web.model.asked)) == ("0 there now", int(not is_sure))
    assert begun.noted.memory is not None
    assert begun.noted.memory.pick.list_path == GONE["list_path"]
    assert [spot.text for spot in begun.noted.memory.pick.spots] == ["In stock"]


async def test_a_look_that_starts_a_watch_and_could_not_tell_keeps_what_it_was_given(
    web: Web,
) -> None:
    pick = WatchPick.model_validate(GONE)
    watch = watch_of(_asked("new_items", {}, pick=GONE))
    looked = await first_look("u1", watch, read_page(SHOWS, SHOP), NOW)
    assert looked == Unproven(
        BlindReason.PAGE_CHANGED, "it shows something else", WatchMemory(pick=pick)
    )


async def test_a_list_starts_from_everything_already_on_it(web: Web) -> None:
    begun = await _begun(_asked("new_items", {}, reads=None))
    assert (begun.noted.last_value, begun.is_due_now) == ("2 there now", False)
    seen = Seen.unpack(begun.noted.seen or b"")
    assert "title:lamp" in seen
    assert "link:https://shop.example/2" in seen


@pytest.mark.parametrize(
    ("template", "rung"), [("open", "page"), ("reply_by", "page"), ("threshold", "agent")]
)
async def test_what_only_gaia_can_look_at_is_not_read_and_looked_at_once_a_day(
    web: Web, template: str, rung: str
) -> None:
    due = {**UNDER_100, "reply_by": "2027-01-08T18:00:00+05:30"}
    begun = await _begun(_asked(template, due, rung=rung, url=None))
    assert (begun.watch.every_minutes, begun.noted.prove_by) == (1440, None)
    assert web.asked == []


@pytest.mark.parametrize(
    ("asked", "minutes"),
    [
        (_asked(), 15),
        (_asked(every=600), 600),
        (_asked(rung="browser"), 120),
        (_asked("uptime", {}, pick=None), 1),
    ],
    ids=["a page", "a page now and then", "a page a browser draws", "a site"],
)
async def test_how_often_it_may_look(web: Web, asked: WatchTriggerInput, minutes: int) -> None:
    assert (await _begun(asked)).watch.every_minutes == minutes


async def test_the_watch_keeps_what_was_asked(web: Web) -> None:
    asked = _asked("state", {"target": "Sold"}, reads="In stock")
    watch = (await _begun(asked)).watch
    assert (watch.sentence, watch.source, watch.condition) == (
        "tell me",
        asked.source,
        asked.condition,
    )
