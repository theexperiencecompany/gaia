from __future__ import annotations

import pytest

from app.constants.browser import BrowserEnd
from app.constants.chat import ConversationSource
from app.schemas.browser import BrowserResultSnapshot
from app.services.browser import ending
from app.services.browser.ending import Ending, finish
from app.services.browser.store import BrowserRecord
from shared.py.analytics import UserId
from shared.py.analytics.catalog.base import ServerEvent
from shared.py.analytics.catalog.browser import BrowserTaskFinished
from shared.py.conversation_wire import ToolDataEntry
from tests.unit.services.browser.conftest import record

pytestmark = pytest.mark.unit

_USER = "65a1b2c3d4e5f6a7b8c9d0e1"
_OPENED_AT = 1000.0
_RELEASED_AT = 1012.5


class _Released:
    """What a release hands on: its analytics events with their user, and the cards it shows."""

    def __init__(self) -> None:
        self.events: list[tuple[object, ServerEvent]] = []
        self.cards: list[BrowserResultSnapshot] = []

    def capture(self, user: object, event: ServerEvent) -> None:
        self.events.append((user, event))

    async def show(self, entry: ToolDataEntry, words: str) -> None:
        self.cards.append(BrowserResultSnapshot.model_validate(entry["data"]))


@pytest.fixture
def released(monkeypatch: pytest.MonkeyPatch) -> _Released:
    seen = _Released()

    async def release_host_session(*_: object) -> None:
        return None

    async def create_replay_link(*_: object) -> str:
        return "https://replay.test/s1"

    async def record_browser_task(*_: object) -> None:
        return None

    monkeypatch.setattr(ending, "release_host_session", release_host_session)
    monkeypatch.setattr(ending, "create_replay_link", create_replay_link)
    monkeypatch.setattr(ending, "record_browser_task", record_browser_task)
    monkeypatch.setattr(ending, "capture", seen.capture)
    monkeypatch.setattr("app.services.browser.ending.time.time", lambda: _RELEASED_AT)
    return seen


def _browser(source: ConversationSource | None) -> BrowserRecord:
    browser = record(user_id=_USER)
    browser.steps = 3
    browser.source = source
    browser.opened_at = _OPENED_AT
    return browser


async def test_a_release_shows_the_card_with_the_steps_the_browser_took(
    released: _Released,
) -> None:
    await finish("c1", _browser(None), Ending(BrowserEnd.CLOSED, "Bought it"), released.show)

    [card] = released.cards
    assert (card.summary, card.steps) == ("Bought it", 3)


async def test_a_recap_is_linked_once_the_job_is_over_never_when_it_is_only_paused(
    released: _Released,
) -> None:
    """Making room for a queued form posted a recap link of the paused one in the chat."""
    await finish("c1", _browser(None), Ending(BrowserEnd.CLOSED, "Bought it"), released.show)
    await finish("c1", _browser(None), Ending.of(BrowserEnd.PAUSED), released.show)

    assert [card.replay_url for card in released.cards] == ["https://replay.test/s1", None]


async def test_a_release_captures_one_event_for_the_user_with_its_steps_duration_and_surface(
    released: _Released,
) -> None:
    await finish(
        "c1",
        _browser(ConversationSource.WEB),
        Ending(BrowserEnd.CLOSED, "Bought it"),
        released.show,
    )

    [(user, event)] = released.events
    assert user == UserId(_USER)
    assert isinstance(event, BrowserTaskFinished)
    assert (event.reason, event.steps, event.duration_ms, event.source) == (
        "closed",
        3,
        12500,
        "ui",
    )


async def test_a_release_of_a_browser_with_no_surface_captures_none(released: _Released) -> None:
    await finish("c1", _browser(None), Ending.of(BrowserEnd.STOPPED), released.show)

    [(_, event)] = released.events
    assert isinstance(event, BrowserTaskFinished)
    assert event.source is None
