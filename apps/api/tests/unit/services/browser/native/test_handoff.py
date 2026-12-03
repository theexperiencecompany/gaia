import asyncio
from collections.abc import Callable, Coroutine

import fakeredis.aioredis
import pytest

from app.config.settings import settings
from app.constants.browser import (
    HandoffDecision,
    HandoffStatus,
    SensitiveCategory,
)
from app.constants.browser_native import (
    HANDOFF_COMPLETED,
    HANDOFF_COMPLETED_WITH_NOTE,
    HANDOFF_NOT_COMPLETED,
    HANDOFF_REDIRECTED,
    HANDOFF_STOPPED,
    NativeHandoffKind,
)
from app.constants.chat import ConversationSource
from app.schemas.browser import BrowserHandoffSnapshot, HandoffOutcome
from app.services.browser import handoff as job_handoff
from app.services.browser.native import handoff
from app.services.browser.native.handoff import hand_over
from app.services.browser.native.live import BrowserOwner, NativeBrowser
from app.services.browser.native.store import load_record
from tests.unit.services.browser.native.conftest import FakeDriver, native_browser

_USER = "6812f0b3c9a14e2b7d5a91cc"
Decide = Callable[[str], Coroutine[object, object, None]]


class _Shown:
    """The handoff cards shown, and the user's answer given once the pending one is up."""

    def __init__(self) -> None:
        self.cards: list[BrowserHandoffSnapshot] = []
        self.decide: Decide | None = None
        self.answering: list[asyncio.Task[None]] = []

    def show(self, browser: NativeBrowser, card: BrowserHandoffSnapshot) -> None:
        assert isinstance(browser, NativeBrowser)
        self.cards.append(card)
        if card.status is HandoffStatus.PENDING and self.decide is not None:
            self.answering.append(asyncio.create_task(self.decide(card.handoff_id)))


@pytest.fixture
def shown(monkeypatch: pytest.MonkeyPatch, fake_redis: fakeredis.aioredis.FakeRedis) -> _Shown:
    fake = _Shown()
    monkeypatch.setattr(handoff, "show_handoff", fake.show)
    monkeypatch.setattr(job_handoff, "capture", lambda *args: None)

    async def live_view_link(session_id: str, user_id: str, handoff_id: str) -> str:
        return f"https://live.test/{session_id}/{user_id}/{handoff_id}"

    monkeypatch.setattr(handoff, "create_live_view_link", live_view_link)
    return fake


def _answer(
    shown: _Shown, decision: HandoffDecision, note: str | None = None, *, redirect: bool = False
) -> None:
    async def decide(handoff_id: str) -> None:
        await job_handoff.resolve_handoff(handoff_id, decision, _USER, note, redirect=redirect)

    shown.decide = decide


def _browser(source: ConversationSource | None = None) -> NativeBrowser:
    owner = BrowserOwner(user_id=_USER, conversation_id="c1", source=source)
    browser = native_browser(FakeDriver(url="https://accounts.test/login"), owner=owner)
    browser.host.login_domains = {"shop.test", "accounts.test"}
    return browser


async def test_a_completed_sign_in_is_saved_for_the_site_signed_in_to(shown: _Shown) -> None:
    browser = _browser(ConversationSource.TELEGRAM)
    browser.host.login_domains = set()
    _answer(shown, HandoffDecision.CONTINUE)
    said = await hand_over(browser, "Sign in to your account", NativeHandoffKind.SIGN_IN)
    assert said == HANDOFF_COMPLETED
    assert browser.host.login_domains == {"accounts.test"}
    pending, done = shown.cards
    assert pending.status is HandoffStatus.PENDING
    assert pending.category is SensitiveCategory.CREDENTIALS
    assert pending.reason == "Sign in to your account"
    assert pending.session_id == "s1"
    assert pending.saves_login is settings.BROWSER_PERSIST_LOGINS
    assert pending.live_view_url is not None
    assert done == pending.model_copy(
        update={"status": HandoffStatus.COMPLETED, "live_view_url": None}
    )
    assert await load_record("c1") is not None


async def test_a_sign_in_the_user_did_not_finish_keeps_no_login_for_the_site(
    shown: _Shown,
) -> None:
    browser = _browser()
    _answer(shown, HandoffDecision.CANCEL)
    said = await hand_over(browser, "Sign in", NativeHandoffKind.SIGN_IN)
    assert said == HANDOFF_STOPPED
    assert browser.host.login_domains == {"shop.test"}
    assert shown.cards[-1].status is HandoffStatus.CANCELLED


async def test_a_redirect_says_what_the_user_asked_instead_and_saves_no_login(
    shown: _Shown,
) -> None:
    browser = _browser()
    browser.host.login_domains = set()
    _answer(shown, HandoffDecision.CONTINUE, " find flights instead ", redirect=True)
    said = await hand_over(browser, "Sign in", NativeHandoffKind.SIGN_IN)
    assert said == HANDOFF_REDIRECTED.format(note="find flights instead")
    assert browser.host.login_domains == set()


async def test_a_completed_handoff_says_the_users_note(shown: _Shown) -> None:
    _answer(shown, HandoffDecision.CONTINUE, "  used the code from my phone ")
    said = await hand_over(_browser(), "Enter the code", NativeHandoffKind.VERIFICATION)
    assert said == HANDOFF_COMPLETED_WITH_NOTE.format(note="used the code from my phone")


@pytest.mark.parametrize(
    ("kind", "category"),
    [
        (NativeHandoffKind.VERIFICATION, SensitiveCategory.NONE),
        (NativeHandoffKind.PAYMENT, SensitiveCategory.PAYMENT),
    ],
)
async def test_a_handoff_that_is_not_a_sign_in_saves_no_login(
    shown: _Shown, kind: NativeHandoffKind, category: SensitiveCategory
) -> None:
    browser = _browser()
    _answer(shown, HandoffDecision.CONTINUE)
    await hand_over(browser, "Your turn", kind)
    assert browser.host.login_domains == {"shop.test", "accounts.test"}
    assert shown.cards[0].category is category
    assert shown.cards[0].saves_login is False


async def test_a_sign_in_promises_no_save_when_logins_are_not_kept(
    shown: _Shown, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "BROWSER_PERSIST_LOGINS", False)
    _answer(shown, HandoffDecision.CONTINUE)
    await hand_over(_browser(), "Sign in", NativeHandoffKind.SIGN_IN)
    assert shown.cards[0].saves_login is False


async def test_a_bot_user_gets_a_live_view_link_and_a_web_user_none(shown: _Shown) -> None:
    _answer(shown, HandoffDecision.CONTINUE)
    await hand_over(_browser(ConversationSource.TELEGRAM), "Sign in", NativeHandoffKind.SIGN_IN)
    await hand_over(_browser(ConversationSource.WEB), "Sign in", NativeHandoffKind.SIGN_IN)
    await hand_over(_browser(None), "Sign in", NativeHandoffKind.SIGN_IN)
    bot, web, unknown = (card for card in shown.cards if card.status is HandoffStatus.PENDING)
    assert bot.live_view_url == f"https://live.test/s1/{_USER}/{bot.handoff_id}"
    assert (web.live_view_url, unknown.live_view_url) == (None, None)


async def test_a_bot_handoff_is_answered_from_the_users_bot_chat(shown: _Shown) -> None:
    _answer(shown, HandoffDecision.CONTINUE)
    await hand_over(_browser(ConversationSource.TELEGRAM), "Sign in", NativeHandoffKind.SIGN_IN)
    record = await job_handoff.get_handoff(shown.cards[0].handoff_id)
    assert record is not None
    assert record.reply_address == job_handoff.reply_address(
        "c1", _USER, ConversationSource.TELEGRAM
    )
    assert (record.user_id, record.conversation_id, record.reason) == (_USER, "c1", "Sign in")


async def test_a_handoff_nobody_answers_ends_when_its_window_lapses(
    shown: _Shown, monkeypatch: pytest.MonkeyPatch
) -> None:
    windows: list[float] = []

    async def await_briefly(handoff_id: str, timeout_seconds: float) -> HandoffOutcome:
        windows.append(timeout_seconds)
        return await job_handoff.await_handoff(handoff_id, 0.05)

    monkeypatch.setattr(handoff, "await_handoff", await_briefly)
    said = await hand_over(_browser(), "Sign in", NativeHandoffKind.SIGN_IN)
    assert said == HANDOFF_NOT_COMPLETED.format(status=HandoffStatus.TIMEOUT.value)
    assert windows == [settings.BROWSER_USE_HANDOFF_TIMEOUT_SECONDS]


async def test_a_stopped_wait_settles_the_handoff_and_reraises(
    shown: _Shown, monkeypatch: pytest.MonkeyPatch
) -> None:
    waiting_on: list[str] = []
    started = asyncio.Event()

    async def await_no_answer(handoff_id: str, timeout_seconds: float) -> None:
        # fakeredis's BLPOP holds the loop, so a stop could never land inside the real wait.
        waiting_on.append(handoff_id)
        started.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(handoff, "await_handoff", await_no_answer)
    waiting = asyncio.create_task(hand_over(_browser(), "Sign in", NativeHandoffKind.SIGN_IN))
    await started.wait()
    waiting.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiting
    [handoff_id] = waiting_on
    assert [card.status for card in shown.cards] == [
        HandoffStatus.PENDING,
        HandoffStatus.CANCELLED,
    ]
    late = await job_handoff.resolve_handoff(handoff_id, HandoffDecision.CONTINUE, _USER)
    assert late is HandoffStatus.CANCELLED
