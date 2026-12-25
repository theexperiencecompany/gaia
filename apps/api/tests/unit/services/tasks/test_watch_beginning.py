"""Starting a watch: what is refused, what it starts from, and how often it looks."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import pytest

from app.models.watch_models import WatchPick
from app.schemas.tasks import WatchTriggerInput
from app.services.tasks.watching.beginning import Watching, begin_watching
from app.services.tasks.watching.documents import read_page
from app.services.tasks.watching.lists import lists_on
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
