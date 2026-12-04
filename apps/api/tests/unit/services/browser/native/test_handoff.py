from dataclasses import replace

import fakeredis.aioredis
import pytest

from app.config.settings import settings
from app.constants.browser import HandoffDecision, HandoffMode, HandoffStatus, SensitiveCategory
from app.constants.browser_native import HANDOFF_ASKED, NativeHandoffKind
from app.constants.chat import ConversationSource
from app.models.conversation_log_models import WorkOutcome
from app.schemas.browser import BrowserHandoffSnapshot
from app.services.browser.native import handoff, live
from app.services.browser.native.handoff import hand_over
from app.services.browser.native.live import NativeBrowser, settle_handoff
from app.services.browser.native.store import load_record, save_record
from app.services.browser.registry import get_handoff_entry
from tests.unit.services.browser.native.conftest import FakeDriver, browser_owner, native_browser

_USER = "6812f0b3c9a14e2b7d5a91cc"


class _Shown:
    """The handoff cards shown."""

    def __init__(self) -> None:
        self.cards: list[BrowserHandoffSnapshot] = []

    async def show(self, browser: NativeBrowser, card: BrowserHandoffSnapshot) -> None:
        assert isinstance(browser, NativeBrowser)
        self.cards.append(card)


@pytest.fixture
def shown(monkeypatch: pytest.MonkeyPatch, fake_redis: fakeredis.aioredis.FakeRedis) -> _Shown:
    fake = _Shown()
    monkeypatch.setattr(handoff, "show_handoff", fake.show)
    monkeypatch.setattr(live, "_LIVE", {})

    async def live_view_link(session_id: str, user_id: str, handoff_id: str) -> str:
        return f"https://live.test/{session_id}/{user_id}/{handoff_id}"

    monkeypatch.setattr(handoff, "create_live_view_link", live_view_link)
    return fake


async def _browser(source: ConversationSource | None = None) -> NativeBrowser:
    owner = browser_owner(user_id=_USER, conversation_id="c1", source=source)
    browser = native_browser(FakeDriver(url="https://accounts.test/login"), owner=owner)
    browser.host.login_domains = {"shop.test", "accounts.test"}
    await save_record("c1", browser.record)
    live._LIVE["c1"] = browser
    return browser


async def test_a_handoff_shows_its_card_records_it_and_returns_at_once(shown: _Shown) -> None:
    """A3: the handoff blocked the executor's run on a Redis wait until the user answered."""
    browser = await _browser(ConversationSource.TELEGRAM)
    said = await hand_over(
        browser, "Sign in to your account", NativeHandoffKind.SIGN_IN, HandoffMode.TAKE_OVER
    )
    assert said == HANDOFF_ASKED
    [card] = shown.cards
    assert card.status is HandoffStatus.PENDING
    assert card.category is SensitiveCategory.CREDENTIALS
    assert (card.mode, card.reason, card.session_id) == (
        HandoffMode.TAKE_OVER,
        "Sign in to your account",
        "s1",
    )
    assert card.saves_login is settings.BROWSER_PERSIST_LOGINS
    assert card.live_view_url == f"https://live.test/s1/{_USER}/{card.handoff_id}"
    entry = await get_handoff_entry(card.handoff_id)
    assert entry is not None and (entry.owner, entry.conversation_id) == (_USER, "c1")
    saved = await load_record("c1")
    assert saved is not None and saved.handoff is not None
    assert (saved.handoff.handoff_id, saved.handoff.url) == (
        card.handoff_id,
        "https://accounts.test/login",
    )
    # Asked to sign in here: no login is held for this site until they say they finished.
    assert saved.host.login_domains == {"shop.test"}


async def test_a_web_handoff_gets_no_live_link_and_a_question_is_answered_in_chat(
    shown: _Shown,
) -> None:
    browser = await _browser()
    await hand_over(browser, "Sign in", NativeHandoffKind.SIGN_IN, HandoffMode.TAKE_OVER)
    await hand_over(browser, "Which size?", NativeHandoffKind.SIGN_IN, HandoffMode.REPLY)
    take_over, question = shown.cards
    assert take_over.live_view_url is None
    assert (question.mode, question.category, question.saves_login) == (
        HandoffMode.REPLY,
        SensitiveCategory.NONE,
        False,
    )


async def test_a_handoff_that_is_not_a_sign_in_keeps_the_sites_login(shown: _Shown) -> None:
    browser = await _browser()
    await hand_over(browser, "Pay", NativeHandoffKind.PAYMENT, HandoffMode.TAKE_OVER)
    assert shown.cards[0].category is SensitiveCategory.PAYMENT
    assert not shown.cards[0].saves_login
    assert browser.host.login_domains == {"shop.test", "accounts.test"}


async def test_a_finished_sign_in_is_saved_for_the_site_it_was_asked_on(shown: _Shown) -> None:
    browser = await _browser()
    await hand_over(browser, "Sign in", NativeHandoffKind.SIGN_IN, HandoffMode.TAKE_OVER)
    [card] = shown.cards
    settled = await settle_handoff("c1", card.handoff_id, HandoffDecision.CONTINUE)
    assert settled is HandoffStatus.COMPLETED
    saved = await load_record("c1")
    assert saved is not None
    assert saved.handoff is None
    assert saved.host.login_domains == {"shop.test", "accounts.test"}
    assert browser.record == saved


async def test_a_stopped_sign_in_saves_no_login(shown: _Shown) -> None:
    browser = await _browser()
    await hand_over(browser, "Sign in", NativeHandoffKind.SIGN_IN, HandoffMode.TAKE_OVER)
    settled = await settle_handoff("c1", shown.cards[0].handoff_id, HandoffDecision.CANCEL)
    assert settled is HandoffStatus.CANCELLED
    assert browser.host.login_domains == {"shop.test"}


async def test_a_decision_on_a_handoff_the_browser_no_longer_waits_on_settles_nothing(
    shown: _Shown,
) -> None:
    browser = await _browser()
    await hand_over(browser, "Sign in", NativeHandoffKind.SIGN_IN, HandoffMode.TAKE_OVER)
    handoff_id = shown.cards[0].handoff_id
    assert await settle_handoff("c1", "other", HandoffDecision.CONTINUE) is None
    assert await settle_handoff("c1", handoff_id, HandoffDecision.CONTINUE) is not None
    assert await get_handoff_entry(handoff_id) is None
    assert await settle_handoff("c1", handoff_id, HandoffDecision.CONTINUE) is None
    assert await settle_handoff("c2", handoff_id, HandoffDecision.CONTINUE) is None
    assert browser.record.handoff is None


async def test_a_sign_in_the_user_answers_in_chat_is_saved_for_its_site(shown: _Shown) -> None:
    """Regression: only the live page's Done settled a hand-off, so a "done" typed in chat saved no login."""
    browser = await _browser()
    browser.owner = replace(browser.owner, stream_id="run-1")
    await hand_over(browser, "Sign in", NativeHandoffKind.SIGN_IN, HandoffMode.TAKE_OVER)
    await live.after_run("c1", _USER, None, WorkOutcome.DONE, waits_on_user=True)

    # The user's reply starts the next run, whose first call reaches the browser.
    answered = await live.attached_browser(replace(browser.owner, stream_id="run-2"))
    assert answered is not None
    await answered.touch()

    saved = await load_record("c1")
    assert saved is not None and saved.handoff is None
    assert saved.host.login_domains == {"shop.test", "accounts.test"}


async def test_a_hand_off_is_not_answered_by_the_run_that_asked_it(shown: _Shown) -> None:
    browser = await _browser()
    browser.owner = replace(browser.owner, stream_id="run-1")
    await hand_over(browser, "Sign in", NativeHandoffKind.SIGN_IN, HandoffMode.TAKE_OVER)

    still_asking = await live.attached_browser(browser.owner)
    assert still_asking is not None
    await still_asking.touch()

    saved = await load_record("c1")
    assert saved is not None and saved.handoff is not None
    assert saved.host.login_domains == {"shop.test"}
