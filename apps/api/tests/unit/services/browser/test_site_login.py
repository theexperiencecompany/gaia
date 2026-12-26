"""A sign-in made on the user's phone: whose it may be, what of it is kept, and what it lets GAIA carry on with."""

from __future__ import annotations

from unittest.mock import AsyncMock, call

from playwright.sync_api import StorageState
import pytest

from app.browser_host.wire import ConflictReason, SeedLoginRequest
from app.constants.browser import (
    HandoffDecision,
    HandoffMode,
    HandoffStatus,
    SensitiveCategory,
)
from app.schemas.browser import SiteLoginRequest
from app.services.browser import live, site_login
from app.services.browser.exceptions import (
    BrowserClosedLoginKept,
    BrowserHandoffNotOwned,
    BrowserHostConflict,
    BrowserSessionGone,
    SiteLoginRefused,
)
from app.services.browser.host_client import HostAddress
from app.services.browser.live import LiveBrowser
from app.services.browser.site_login import finish_sign_in, sign_in_page, waiting_sign_in
from app.services.browser.store import PendingHandoff, load_record, save_record
from tests.unit.services.browser.conftest import browser_owner, live_browser

pytestmark = pytest.mark.unit

_USER = "6812f0b3c9a14e2b7d5a91cc"
_LANDED = "https://www.shop.com/account"
_ELSEWHERE = "The sign-in did not finish on the site it was asked for"


def _made(*domains: str, url: str = _LANDED, origins: tuple[str, ...] = ()) -> SiteLoginRequest:
    return SiteLoginRequest.model_validate(
        {
            "url": url,
            "cookies": [
                {"name": "sid", "value": "v", "domain": domain, "httpOnly": True, "secure": True}
                for domain in domains
            ],
            "origins": [
                {"origin": o, "localStorage": [{"name": "t", "value": "1"}]} for o in origins
            ],
        }
    )


def _kept(*domains: str, origins: tuple[str, ...] = ()) -> StorageState:
    """Return the login as the browser host is asked to seed it."""
    return {
        "cookies": [
            {
                "name": "sid",
                "value": "v",
                "domain": domain,
                "path": "/",
                "expires": -1.0,
                "httpOnly": True,
                "secure": True,
                "sameSite": "Lax",
            }
            for domain in domains
        ],
        "origins": [{"origin": o, "localStorage": [{"name": "t", "value": "1"}]} for o in origins],
    }


class _Host:
    def __init__(self) -> None:
        self.seeded: list[SeedLoginRequest] = []
        self.sessions: list[str] = []
        self.gone = False

    async def seed_login(self, host: HostAddress, login: SeedLoginRequest) -> None:
        self.sessions.append(host.session_id)
        if self.gone:
            raise BrowserSessionGone("404")
        self.seeded.append(login)


@pytest.fixture
def host(monkeypatch: pytest.MonkeyPatch, fake_redis: object) -> _Host:
    fake = _Host()
    monkeypatch.setattr(site_login, "host_client", fake)
    monkeypatch.setattr(live, "_LIVE", {})
    return fake


@pytest.fixture
def decide(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    decided = AsyncMock(return_value=HandoffStatus.COMPLETED)
    monkeypatch.setattr(site_login, "decide_handoff_by_button", decided)
    return decided


async def _waiting(
    category: SensitiveCategory = SensitiveCategory.CREDENTIALS,
    on: str = "https://www.shop.com/login",
    start: str = "https://www.shop.com/orders",
) -> LiveBrowser:
    browser = live_browser(owner=browser_owner(user_id=_USER, conversation_id="c1", source=None))
    browser.record.start_url = start
    browser.record.handoff = PendingHandoff(
        handoff_id="h1", category=category, mode=HandoffMode.TAKE_OVER, url=on
    )
    await save_record("c1", browser.record)
    return browser


async def test_a_phone_sign_in_signs_the_browser_in_and_carries_on(
    host: _Host, decide: AsyncMock
) -> None:
    await _waiting()

    settled = await finish_sign_in(
        "h1", _USER, _made(".shop.com", origins=("https://www.shop.com",))
    )

    assert settled is HandoffStatus.COMPLETED
    assert host.sessions == ["s1"]
    [seeded] = host.seeded
    assert seeded.url == _LANDED
    assert seeded.storage_state == _kept(".shop.com", origins=("https://www.shop.com",))
    decide.assert_awaited_once_with(
        "h1", HandoffDecision.CONTINUE, _USER, None, signed_in_on_phone=True
    )
    kept = await load_record("c1")
    assert kept is not None and "www.shop.com" in kept.host.login_domains


async def test_only_the_waiting_sites_own_login_is_taken(host: _Host, decide: AsyncMock) -> None:
    await _waiting(on="https://auth.shop.com/login")

    await finish_sign_in(
        "h1",
        _USER,
        _made(".shop.com", ".google.com", "notshop.com", origins=("https://evil.com",)),
    )

    [seeded] = host.seeded
    assert seeded.storage_state == _kept(".shop.com")


@pytest.mark.parametrize(
    ("url", "domains", "said"),
    [
        ("https://evil.com/", (".shop.com",), _ELSEWHERE),
        ("http://www.shop.com/account", (".shop.com",), _ELSEWHERE),
        (_LANDED, (".google.com",), "The site kept no login on the phone"),
    ],
    ids=["another-site", "not-https", "no-login-for-it"],
)
async def test_a_login_that_is_not_for_the_waiting_site_is_refused(
    host: _Host, decide: AsyncMock, url: str, domains: tuple[str, ...], said: str
) -> None:
    await _waiting()

    with pytest.raises(SiteLoginRefused) as refused:
        await finish_sign_in("h1", _USER, _made(*domains, url=url))

    # The phone shows it as it is.
    assert str(refused.value) == said

    assert host.seeded == []
    decide.assert_not_awaited()


async def test_a_step_that_is_not_a_sign_in_takes_no_login(host: _Host, decide: AsyncMock) -> None:
    await _waiting(category=SensitiveCategory.PAYMENT)

    with pytest.raises(SiteLoginRefused) as refused:
        await finish_sign_in("h1", _USER, _made(".shop.com"))

    assert str(refused.value) == "This step is not a sign-in"
    assert host.seeded == []


async def test_another_users_hand_off_is_refused_and_a_settled_one_is_gone(
    host: _Host, decide: AsyncMock
) -> None:
    await _waiting()

    with pytest.raises(BrowserHandoffNotOwned) as refused:
        await finish_sign_in("h1", "f" * 24, _made(".shop.com"))
    assert str(refused.value) == "Not authorized to resolve this handoff"
    assert await finish_sign_in("h2", _USER, _made(".shop.com")) is None
    assert host.seeded == []


@pytest.mark.parametrize(
    ("handed_over_on", "start", "opened"),
    [
        ("https://shop.com/login?next=1", "https://shop.com/", "https://shop.com/login?next=1"),
        ("https://auth.shop.com/x?state=1", "https://app.shop.com/", "https://app.shop.com/"),
        ("https://shop.com/login", None, "https://shop.com/login"),
        ("https://www.shop.com/login", "https://shop.com", "https://www.shop.com/login"),
    ],
    ids=["same-host", "separate-sign-in-host", "no-start", "www-is-the-same-site"],
)
def test_the_phone_opens_a_page_that_works_in_a_fresh_browser(
    handed_over_on: str, start: str | None, opened: str
) -> None:
    assert sign_in_page(handed_over_on, start) == opened


async def test_a_sign_in_for_a_browser_that_closed_is_kept_for_the_next_one(
    host: _Host, decide: AsyncMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Lost before: the phone said GAIA could not use the sign-in and the user had to do it again."""
    await _waiting(start="https://orders.shop.com/")
    host.gone = True
    save = AsyncMock()
    monkeypatch.setattr(site_login, "save_storage_state", save)

    with pytest.raises(BrowserClosedLoginKept) as kept:
        await finish_sign_in("h1", _USER, _made(".shop.com"))

    assert str(kept.value) == "c1"
    # Where the next task starts and where the sign-in ended: either may open next.
    login = _kept(".shop.com")
    save.assert_has_awaits(
        [call(_USER, "orders.shop.com", login), call(_USER, "www.shop.com", login)],
        any_order=True,
    )
    assert save.await_count == 2
    decide.assert_not_awaited()


async def test_a_sign_in_that_ended_on_a_private_address_is_refused(
    host: _Host, decide: AsyncMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _waiting()
    refuse = AsyncMock(side_effect=BrowserHostConflict(ConflictReason.ADDRESS_NOT_PUBLIC))
    monkeypatch.setattr(host, "seed_login", refuse)

    with pytest.raises(SiteLoginRefused) as refused:
        await finish_sign_in("h1", _USER, _made(".shop.com"))

    assert str(refused.value) == "GAIA cannot open the page the sign-in finished on"

    decide.assert_not_awaited()


@pytest.mark.parametrize("left", ["record", "handoff"])
async def test_a_hand_off_whose_browser_moved_on_takes_no_login(
    host: _Host, decide: AsyncMock, monkeypatch: pytest.MonkeyPatch, left: str
) -> None:
    """The hand-off is still listed for a moment after its browser stopped waiting on it."""
    browser = await _waiting()
    browser.record.handoff = None
    monkeypatch.setattr(
        site_login,
        "load_record",
        AsyncMock(return_value=None if left == "record" else browser.record),
    )

    assert await finish_sign_in("h1", _USER, _made(".shop.com")) is None
    assert host.seeded == []


async def test_a_texted_link_opens_the_page_its_browser_waits_to_be_signed_in_on(
    host: _Host,
) -> None:
    await _waiting(on="https://auth.openai.com/log-in", start="https://chatgpt.com/")

    page = await waiting_sign_in("h1")

    assert page is not None
    assert page.model_dump() == {
        "handoff_id": "h1",
        "url": "https://chatgpt.com/",
        "sites": ["chatgpt.com", "openai.com"],
    }


async def test_a_texted_link_for_another_kind_of_step_or_an_old_one_opens_no_sign_in(
    host: _Host,
) -> None:
    await _waiting(category=SensitiveCategory.PAYMENT)

    assert await waiting_sign_in("h1") is None
    assert await waiting_sign_in("h0") is None
