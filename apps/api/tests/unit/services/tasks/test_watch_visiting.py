"""One visit to a source: when a browser is worth it, and what it changes."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest

from app.constants.tasks import WatchRung
from app.models.watch_models import WatchPick
from app.services.tasks.watching.beginning import first_look
from app.services.tasks.watching.documents import read_page
from app.services.tasks.watching.fetching import Fetches
from app.services.tasks.watching.looked import Proven, Watched
from app.services.tasks.watching.value_look import spots_for
from app.services.tasks.watching.visiting import visit
from tests.watched_web import Web, a_watch, line_at

NOW = datetime(2027, 1, 4, tzinfo=UTC)
URL = "https://kernel.example/versions"


@pytest.fixture
def web() -> Iterator[Web]:
    web = Web()
    with web.open():
        yield web


async def _visited(web: Web, sent: str, drawn: str, *, is_plain: bool) -> tuple[str, WatchRung]:
    """Return what a watch on the word stable reads a day on, and how it reads the page from then on."""
    page = read_page(sent, URL, is_plain=is_plain)
    pick = WatchPick(title=page.title, spots=spots_for(page, [line_at(page, "stable")], None))
    watch = a_watch("state", URL, pick)
    begun = await first_look("u1", watch, page, NOW)
    assert isinstance(begun, Proven)
    web.put(URL, sent)
    web.draws[URL] = drawn
    watched = Watched("u1", watch, begun.memory, begun.seen)
    looked, source = await visit(watched, Fetches(), NOW + timedelta(days=1))
    assert isinstance(looked, Proven)
    return looked.value, source.rung


async def test_a_page_is_held_against_what_a_browser_shows_and_followed_there(web: Web) -> None:
    sent = "<title>Versions</title><h1>Versions</h1><p>Linux</p><b>stable 7.4</b>"
    assert await _visited(web, sent, sent, is_plain=False) == ("stable 7.4", WatchRung.PAGE)
    newer = sent.replace("7.4", "7.5")
    assert await _visited(web, sent, newer, is_plain=False) == ("stable 7.5", WatchRung.BROWSER)


async def test_a_file_of_text_has_nothing_a_browser_could_add(web: Web) -> None:
    web.plain.add(URL)
    sent = "Linux\nstable 7.4\nlongterm 6.18"
    said = await _visited(web, sent, "<p>Linux stable 7.5 longterm 6.18</p>", is_plain=True)
    assert said == ("stable 7.4", WatchRung.PAGE)
    assert web.model.asked == []
