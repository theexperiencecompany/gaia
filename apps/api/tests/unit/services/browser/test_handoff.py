from dataclasses import replace
from unittest.mock import AsyncMock

from arq.connections import ArqRedis
import fakeredis.aioredis
import pytest

from app.browser_host.wire import BrowserHolder
from app.config.settings import settings
from app.constants.browser import (
    HANDOFF_ASKED,
    HandoffDecision,
    HandoffKind,
    HandoffMode,
    HandoffStatus,
    SensitiveCategory,
)
from app.constants.chat import ConversationSource
from app.constants.notifications import LinkPurpose
from app.constants.platform_links import Platform
from app.db.repositories.approval_ledger import approval_ledger_repository
from app.db.repositories.bot_sessions import bot_session_repository
from app.db.repositories.browser_tasks import browser_task_repository
from app.db.repositories.conversations import conversation_repository
from app.models.bot_models import BotSessionDocument
from app.models.conversation_log_models import WorkOutcome
from app.models.tell_models import AskedWhere, BrowserAsk, Tell, TellLink
from app.schemas.browser import BrowserHandoffSnapshot
from app.services.browser import handoff, handoff_notify, live
from app.services.browser.exceptions import BrowserUnavailableError, BrowserWaitsOnUser
from app.services.browser.handoff import hand_over
from app.services.browser.live import LiveBrowser, settle_handoff
from app.services.browser.registry import get_handoff_entry
from app.services.browser.store import load_record, save_record
from app.services.delivery import unwatched
from app.services.delivery.chat_channel import ChatChannel, Phone
from app.services.hil.notify import take_handoff_asks
from app.utils.artifact_utils import FILE_LINKS
from shared.py.analytics import UserId
from shared.py.analytics.catalog.browser import BrowserHandoffResolved
from tests.helpers import present
from tests.unit.services.browser.conftest import FakeHostClient, browser_owner, live_browser

_USER = "6812f0b3c9a14e2b7d5a91cc"
_WHATSAPP = ChatChannel(source=ConversationSource.WHATSAPP, platform_user_id="918884557494")


class _Shown:
    """The handoff cards shown, and the facts GAIA was handed to tell the user."""

    def __init__(self, host: FakeHostClient) -> None:
        #: The host every live browser here reads its page from.
        self.host = host
        self.cards: list[BrowserHandoffSnapshot] = []
        self.told: list[Tell] = []

    async def tell(self, tell: Tell) -> None:
        self.told.append(tell)

    async def show(self, browser: LiveBrowser, card: BrowserHandoffSnapshot) -> None:
        assert isinstance(browser, LiveBrowser)
        self.cards.append(card)


@pytest.fixture
def shown(
    monkeypatch: pytest.MonkeyPatch,
    fake_redis: fakeredis.aioredis.FakeRedis,
    leases: FakeHostClient,
    arq_queue: ArqRedis,
) -> _Shown:
    leases.url = "https://accounts.test/login"
    fake = _Shown(leases)
    monkeypatch.setattr(handoff, "host_client", leases)
    monkeypatch.setattr(handoff, "show_handoff", fake.show)
    monkeypatch.setattr(handoff_notify, "tell_user", fake.tell)
    # A conversation a client or bot follows unless a test makes it a background run's.
    monkeypatch.setattr(
        conversation_repository,
        "get_source",
        AsyncMock(return_value=ConversationSource.WEB),
    )
    monkeypatch.setattr(unwatched, "resolve_proactive_target", AsyncMock(return_value=_WHATSAPP))
    monkeypatch.setattr(live, "_LIVE", {})
    # A bot chat is a DM unless a test makes it a group's.
    _bot_chat(monkeypatch, None)
    monkeypatch.setattr(
        approval_ledger_repository, "find_waiting_from_run", AsyncMock(return_value=None)
    )

    async def live_view_link(
        session_id: str,
        user_id: str,
        handoff_id: str,
        conversation_id: str,
        chat: ConversationSource | None,
    ) -> str:
        assert conversation_id == "c1"
        return f"https://live.test/{session_id}/{user_id}/{handoff_id}"

    monkeypatch.setattr(handoff, "create_live_view_link", live_view_link)
    return fake


async def _browser(source: ConversationSource | None = None) -> LiveBrowser:
    owner = browser_owner(user_id=_USER, conversation_id="c1", source=source)
    browser = live_browser(owner=owner)
    browser.host.login_domains = {"shop.test", "accounts.test"}
    await save_record("c1", browser.record)
    live._LIVE["c1"] = browser
    return browser


async def test_a_handoff_shows_its_card_records_it_and_returns_at_once(shown: _Shown) -> None:
    """A3: the handoff blocked the executor's run on a Redis wait until the user answered."""
    browser = await _browser(ConversationSource.TELEGRAM)
    said = await hand_over(
        browser, "Sign in to your account", HandoffKind.SIGN_IN, HandoffMode.TAKE_OVER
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


async def test_a_handoff_the_host_refused_leaves_nothing_waiting_on_the_user(
    shown: _Shown, leases: FakeHostClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    browser = await _browser(ConversationSource.TELEGRAM)
    monkeypatch.setattr(
        leases, "give_browser", AsyncMock(side_effect=BrowserUnavailableError("host down"))
    )

    with pytest.raises(BrowserUnavailableError):
        await hand_over(browser, "Sign in", HandoffKind.SIGN_IN, HandoffMode.TAKE_OVER)

    assert (browser.record.handoff, browser.record.user_step) == (None, None)
    assert shown.cards == []


async def test_a_web_handoff_gets_no_live_link_and_a_question_is_answered_in_chat(
    shown: _Shown,
) -> None:
    browser = await _browser()
    await hand_over(browser, "Sign in", HandoffKind.SIGN_IN, HandoffMode.TAKE_OVER)
    await hand_over(browser, "Which size?", HandoffKind.SIGN_IN, HandoffMode.REPLY)
    take_over, question = shown.cards
    assert take_over.live_view_url is None
    assert (question.mode, question.category, question.saves_login) == (
        HandoffMode.REPLY,
        SensitiveCategory.NONE,
        False,
    )


async def test_a_handoff_that_is_not_a_sign_in_keeps_the_sites_login(shown: _Shown) -> None:
    browser = await _browser()
    await hand_over(browser, "Pay", HandoffKind.PAYMENT, HandoffMode.TAKE_OVER)
    assert shown.cards[0].category is SensitiveCategory.PAYMENT
    assert not shown.cards[0].saves_login
    assert browser.host.login_domains == {"shop.test", "accounts.test"}


async def test_a_finished_sign_in_is_saved_for_the_site_it_was_asked_on(shown: _Shown) -> None:
    browser = await _browser()
    await hand_over(browser, "Sign in", HandoffKind.SIGN_IN, HandoffMode.TAKE_OVER)
    [card] = shown.cards
    settled = await settle_handoff("c1", card.handoff_id, HandoffDecision.CONTINUE, with_note=False)
    assert settled is HandoffStatus.COMPLETED
    saved = await load_record("c1")
    assert saved is not None
    assert saved.handoff is None
    assert saved.host.login_domains == {"shop.test", "accounts.test"}
    assert browser.record == saved


async def test_a_stopped_sign_in_saves_no_login(shown: _Shown) -> None:
    browser = await _browser()
    await hand_over(browser, "Sign in", HandoffKind.SIGN_IN, HandoffMode.TAKE_OVER)
    settled = await settle_handoff(
        "c1", shown.cards[0].handoff_id, HandoffDecision.CANCEL, with_note=False
    )
    assert settled is HandoffStatus.CANCELLED
    assert browser.host.login_domains == {"shop.test"}


async def test_a_decision_on_a_handoff_the_browser_no_longer_waits_on_settles_nothing(
    shown: _Shown,
) -> None:
    browser = await _browser()
    await hand_over(browser, "Sign in", HandoffKind.SIGN_IN, HandoffMode.TAKE_OVER)
    handoff_id = shown.cards[0].handoff_id
    assert await settle_handoff("c1", "other", HandoffDecision.CONTINUE, with_note=False) is None
    assert (
        await settle_handoff("c1", handoff_id, HandoffDecision.CONTINUE, with_note=False)
        is not None
    )
    assert await get_handoff_entry(handoff_id) is None
    assert await settle_handoff("c1", handoff_id, HandoffDecision.CONTINUE, with_note=False) is None
    assert await settle_handoff("c2", handoff_id, HandoffDecision.CONTINUE, with_note=False) is None
    assert browser.record.handoff is None


async def test_a_sign_in_the_user_answers_in_chat_is_saved_for_its_site(shown: _Shown) -> None:
    """Regression: only the live page's Done settled a hand-off, so a "done" typed in chat saved no login."""
    browser = await _browser()
    browser.owner = replace(browser.owner, stream_id="run-1")
    await hand_over(browser, "Sign in", HandoffKind.SIGN_IN, HandoffMode.TAKE_OVER)
    await live.after_run("c1", _USER, None, WorkOutcome.DONE, waits_on_user=True)

    # The user's reply starts the next run, whose first call reaches the browser.
    answered = await live.attached_browser(replace(browser.owner, stream_id="run-2"))
    assert answered is not None
    await answered.touch()

    saved = await load_record("c1")
    assert saved is not None and saved.handoff is None
    assert saved.host.login_domains == {"shop.test", "accounts.test"}


async def test_a_hand_off_answered_in_chat_is_counted_as_continued_with_a_note(
    shown: _Shown, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: list[tuple[object, ...]] = []
    monkeypatch.setattr(live, "capture", lambda *args: captured.append(args))
    browser = await _browser()
    browser.owner = replace(browser.owner, stream_id="run-1")
    await hand_over(browser, "Sign in", HandoffKind.SIGN_IN, HandoffMode.TAKE_OVER)
    await live.after_run("c1", _USER, None, WorkOutcome.DONE, waits_on_user=True)

    answered = await live.attached_browser(replace(browser.owner, stream_id="run-2"))
    assert answered is not None
    await answered.touch()

    assert captured == [
        (UserId(browser.owner.user_id), BrowserHandoffResolved(decision="continue", with_note=True))
    ]


async def test_a_hand_off_is_not_answered_by_the_run_that_asked_it(shown: _Shown) -> None:
    browser = await _browser()
    browser.owner = replace(browser.owner, stream_id="run-1")
    await hand_over(browser, "Sign in", HandoffKind.SIGN_IN, HandoffMode.TAKE_OVER)

    still_asking = await live.attached_browser(browser.owner)
    assert still_asking is not None
    await still_asking.touch()

    saved = await load_record("c1")
    assert saved is not None and saved.handoff is not None
    assert saved.host.login_domains == {"shop.test"}


async def test_a_background_runs_handoff_reaches_the_users_chat_app(
    shown: _Shown, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression for #2092 lost in the executor path: a todo run's handoff showed only in its unwatched chat."""
    monkeypatch.setattr(
        conversation_repository,
        "get_source",
        AsyncMock(return_value=ConversationSource.BACKGROUND),
    )
    browser = await _browser(ConversationSource.BACKGROUND)
    await hand_over(browser, "Solve the CAPTCHA", HandoffKind.CAPTCHA, HandoffMode.TAKE_OVER)

    [card] = shown.cards
    assert card.live_view_url == f"https://live.test/s1/{_USER}/{card.handoff_id}"
    # Not told at once: a background run's step is queued for the user's ask batch, with its link.
    assert shown.told == []
    queued = (await take_handoff_asks(_USER, "batch"))[card.handoff_id]
    assert queued.conversation_id == "c1"
    assert queued.ask == BrowserAsk(
        step="Solve the CAPTCHA",
        mode=HandoffMode.TAKE_OVER,
        answered=AskedWhere.IN_GAIA,
    )
    assert queued.link == TellLink(purpose=LinkPurpose.LIVE_BROWSER, url=card.live_view_url)


async def test_a_background_runs_reply_ask_has_no_link_a_reply_answers_it(
    shown: _Shown, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        conversation_repository,
        "get_source",
        AsyncMock(return_value=ConversationSource.BACKGROUND),
    )
    browser = await _browser(ConversationSource.BACKGROUND)
    await hand_over(browser, "Which size?", HandoffKind.SIGN_IN, HandoffMode.REPLY)

    [card] = shown.cards
    assert card.live_view_url is None
    assert shown.told == []
    queued = (await take_handoff_asks(_USER, "batch"))[card.handoff_id]
    assert queued.link == TellLink(
        purpose=LinkPurpose.OPEN_CHAT, url=FILE_LINKS.conversation_page("c1")
    )


def _bot_chat(monkeypatch: pytest.MonkeyPatch, channel_id: str | None) -> None:
    session = BotSessionDocument(
        session_key=f"telegram:42:{channel_id or 42}",
        conversation_id="c1",
        platform=Platform.TELEGRAM,
        platform_user_id="42",
        channel_id=channel_id,
    )
    # Only the chat's own conversation has the session: a lookup by any other id finds none.
    monkeypatch.setattr(
        bot_session_repository,
        "get_by_conversation_id",
        AsyncMock(side_effect=lambda conversation_id: session if conversation_id == "c1" else None),
    )


async def test_a_handoff_in_a_followed_chat_is_told_in_that_chat_app_with_its_live_link(
    shown: _Shown, monkeypatch: pytest.MonkeyPatch
) -> None:
    _bot_chat(monkeypatch, None)
    browser = await _browser(ConversationSource.TELEGRAM)
    await hand_over(browser, "Solve the CAPTCHA", HandoffKind.CAPTCHA, HandoffMode.TAKE_OVER)
    [card] = shown.cards
    [told] = shown.told
    # No push: the user is in that chat.
    assert told.conversation_id == "c1"
    assert [c.channel_type for c in told.channels] == ["telegram"]
    assert told.links == (
        TellLink(purpose=LinkPurpose.LIVE_BROWSER, url=present(card.live_view_url)),
    )


@pytest.mark.parametrize(
    ("channel_id", "mode", "answered"),
    [
        (None, HandoffMode.TAKE_OVER, AskedWhere.REPLY_HERE),
        ("42", HandoffMode.TAKE_OVER, AskedWhere.REPLY_HERE),
        ("-100777", HandoffMode.TAKE_OVER, AskedWhere.IN_THE_GROUP),
        ("-100777", HandoffMode.REPLY, AskedWhere.IN_THE_GROUP),
    ],
)
async def test_a_bot_chats_ask_says_where_it_is_answered_by_its_chat_kind(
    shown: _Shown,
    monkeypatch: pytest.MonkeyPatch,
    channel_id: str | None,
    mode: HandoffMode,
    answered: AskedWhere,
) -> None:
    """B2: a group's ask must send the user back to the group that asked."""
    _bot_chat(monkeypatch, channel_id)
    browser = await _browser(ConversationSource.TELEGRAM)
    await hand_over(browser, "Which size?", HandoffKind.VERIFICATION, mode)
    [told] = shown.told
    [fact] = told.facts
    assert isinstance(fact, BrowserAsk)
    assert (fact.step, fact.answered) == ("Which size?", answered)


async def test_an_unattended_rerun_of_a_run_blocked_on_a_sign_in_waits_until_the_user_acts(
    shown: _Shown, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression for #2099 lost in the executor path: a scheduled rerun took the sign-in it was blocked on as answered."""
    monkeypatch.setattr(browser_task_repository, "latest_handoff_on", AsyncMock(return_value=None))
    shown.host.url = "https://accounts.shopify.com/login"
    browser = await _browser()
    browser.owner = replace(browser.owner, stream_id="run-1", unattended=True)
    await hand_over(browser, "Sign in", HandoffKind.SIGN_IN, HandoffMode.TAKE_OVER)
    await live.after_run("c1", _USER, None, WorkOutcome.DONE, waits_on_user=True)
    rerun = replace(browser.owner, stream_id="run-2")

    with pytest.raises(BrowserWaitsOnUser, match=r"shopify\.com"):
        await live.attached_browser(rerun)
    # Another unattended run on the same site, in its own chat, is held before any browser opens.
    charge = AsyncMock()
    with pytest.raises(BrowserWaitsOnUser):
        await live.open_browser(
            replace(rerun, conversation_id="c2"), "https://shopify.com/cart", "t", {}, charge
        )
    charge.assert_not_awaited()
    saved = await load_record("c1")
    assert saved is not None and saved.handoff is not None

    # The user acts: Done on the live page, whose message starts an attended run on the browser.
    await settle_handoff("c1", shown.cards[0].handoff_id, HandoffDecision.CONTINUE, with_note=False)
    answered = await live.attached_browser(replace(rerun, stream_id="run-3", unattended=False))
    assert answered is not None
    await answered.touch()
    assert await live.attached_browser(replace(rerun, stream_id="run-4")) is not None


async def test_a_handoff_asks_whether_its_own_conversation_is_one_nobody_follows(
    shown: _Shown, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked = AsyncMock(return_value=None)
    monkeypatch.setattr(handoff, "unwatched_place", asked)
    browser = await _browser()
    await hand_over(browser, "Sign in", HandoffKind.SIGN_IN, HandoffMode.TAKE_OVER)
    asked.assert_awaited_once_with(_USER, "c1")


@pytest.mark.parametrize(
    "reach",
    [ChatChannel(source=ConversationSource.TELEGRAM, platform_user_id="tg-1"), Phone()],
    ids=["chat-app", "phone"],
)
async def test_a_background_runs_step_is_queued_for_the_ask_batch_not_told_on_its_own(
    shown: _Shown, monkeypatch: pytest.MonkeyPatch, reach: ChatChannel | Phone
) -> None:
    monkeypatch.setattr(handoff, "unwatched_place", AsyncMock(return_value=reach))
    browser = await _browser()
    await hand_over(browser, "Which size?", HandoffKind.VERIFICATION, HandoffMode.REPLY)

    assert shown.told == []
    [queued] = (await take_handoff_asks(_USER, "batch")).values()
    assert queued.conversation_id == "c1"


async def test_a_handoff_in_the_web_chat_gets_no_live_link_on_its_card(shown: _Shown) -> None:
    browser = await _browser(ConversationSource.WEB)
    await hand_over(browser, "Sign in", HandoffKind.SIGN_IN, HandoffMode.TAKE_OVER)
    assert shown.cards[0].live_view_url is None


async def test_a_take_over_names_the_run_that_asked_as_the_one_that_met_the_step(
    shown: _Shown,
) -> None:
    browser = await _browser()
    browser.owner = replace(browser.owner, stream_id="run-1")
    await hand_over(browser, "Sign in", HandoffKind.SIGN_IN, HandoffMode.TAKE_OVER)
    saved = await load_record("c1")
    assert saved is not None and saved.user_step is not None
    assert (saved.user_step.url, saved.user_step.met_by) == ("https://accounts.test/login", "run-1")


async def test_a_bot_chat_no_session_follows_reaches_the_user_where_their_results_go(
    shown: _Shown, monkeypatch: pytest.MonkeyPatch
) -> None:
    """/new, a merged DM or an unlink left the chat with no session: the hand-off raised instead of asking."""
    looked_up = AsyncMock(return_value=None)
    monkeypatch.setattr(bot_session_repository, "get_by_conversation_id", looked_up)
    monkeypatch.setattr(
        conversation_repository, "get_source", AsyncMock(return_value=ConversationSource.TELEGRAM)
    )
    browser = await _browser(ConversationSource.TELEGRAM)
    await hand_over(browser, "Which size?", HandoffKind.VERIFICATION, HandoffMode.REPLY)

    assert shown.told == []
    [queued] = (await take_handoff_asks(_USER, "batch")).values()
    assert queued.link == TellLink(
        purpose=LinkPurpose.OPEN_CHAT, url=FILE_LINKS.conversation_page("c1")
    )
    looked_up.assert_awaited_with("c1")


@pytest.mark.regression
async def test_a_question_in_a_direct_chat_is_asked_by_the_runs_reply_alone(
    shown: _Shown, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The hand-off and the reply each asked it, so the user read the same question twice."""
    _bot_chat(monkeypatch, None)
    browser = await _browser(ConversationSource.TELEGRAM)
    await hand_over(browser, "Which size?", HandoffKind.VERIFICATION, HandoffMode.REPLY)

    assert shown.told == []
    [card] = shown.cards
    assert (card.reason, card.live_view_url) == ("Which size?", None)
    assert present(browser.record.handoff).mode is HandoffMode.REPLY


async def test_a_question_beside_the_runs_own_waiting_approval_is_told_on_its_own(
    shown: _Shown, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ask_user refuses a run whose approval waits, so no reply would ever ask it."""
    _bot_chat(monkeypatch, None)
    browser = await _browser(ConversationSource.TELEGRAM)
    browser.owner = replace(browser.owner, stream_id="run-1")
    waiting = AsyncMock(return_value=object())
    monkeypatch.setattr(approval_ledger_repository, "find_waiting_from_run", waiting)
    await hand_over(browser, "Which size?", HandoffKind.VERIFICATION, HandoffMode.REPLY)

    [told] = shown.told
    [fact] = told.facts
    assert isinstance(fact, BrowserAsk)
    assert (fact.step, fact.answered) == ("Which size?", AskedWhere.REPLY_HERE)
    waiting.assert_awaited_once_with("c1", "run-1")


async def test_a_bot_chat_its_session_follows_is_told_once_in_that_chat_app(
    shown: _Shown, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        conversation_repository, "get_source", AsyncMock(return_value=ConversationSource.TELEGRAM)
    )
    browser = await _browser(ConversationSource.TELEGRAM)
    await hand_over(browser, "Enter the code", HandoffKind.VERIFICATION, HandoffMode.TAKE_OVER)
    [told] = shown.told
    assert [c.channel_type for c in told.channels] == ["telegram"]


@pytest.mark.parametrize(
    ("mode", "given"),
    [(HandoffMode.TAKE_OVER, [("s1", BrowserHolder.USER)]), (HandoffMode.REPLY, [])],
)
async def test_only_a_take_over_gives_the_user_the_browser(
    shown: _Shown, mode: HandoffMode, given: list[tuple[str, BrowserHolder]]
) -> None:
    await hand_over(await _browser(), "Sign in", HandoffKind.SIGN_IN, mode)

    assert shown.host.holders == given


@pytest.mark.parametrize(
    ("kind", "page"),
    [(HandoffKind.SIGN_IN, "https://accounts.test/login"), (HandoffKind.PAYMENT, None)],
)
async def test_only_a_sign_in_names_a_page_the_phone_can_sign_in_on(
    shown: _Shown, kind: HandoffKind, page: str | None
) -> None:
    await hand_over(await _browser(), "Your turn", kind, HandoffMode.TAKE_OVER)

    assert shown.cards[0].sign_in_url == page


async def test_a_sign_in_on_a_separate_host_starts_on_the_phone_where_the_task_did(
    shown: _Shown,
) -> None:
    browser = await _browser()
    browser.record.start_url = "https://shop.test/orders"

    await hand_over(browser, "Sign in", HandoffKind.SIGN_IN, HandoffMode.TAKE_OVER)

    assert shown.cards[0].sign_in_url == "https://shop.test/orders"


@pytest.mark.parametrize(
    ("source", "mode", "told"),
    [
        (ConversationSource.TELEGRAM, HandoffMode.TAKE_OVER, True),
        (ConversationSource.TELEGRAM, HandoffMode.REPLY, False),
        (ConversationSource.WEB, HandoffMode.TAKE_OVER, False),
    ],
)
async def test_a_step_sent_with_its_own_button_is_not_asked_for_again(
    shown: _Shown, source: ConversationSource, mode: HandoffMode, told: bool
) -> None:
    """The run's reply asked for the sign-in a second time, right under the message with its button."""
    browser = await _browser(source)
    await hand_over(browser, "Sign in to Amazon", HandoffKind.SIGN_IN, mode)
    assert await live.step_told("c1") is told
