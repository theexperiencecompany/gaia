from collections.abc import Coroutine, Iterator
from dataclasses import dataclass, field
from typing import cast

import fakeredis.aioredis
import pytest

from app.constants.browser import BrowserEngine, EngineFailure
from app.constants.browser_native import BROWSER_NATIVE_AGENT_NAME
from app.schemas.browser import BrowserTaskSecret
from app.services.browser.exceptions import BrowserUnavailableError
from app.services.browser.ledger import CallComponent, ModelCall
from app.services.browser.native import live
from app.services.browser.native.driver import PageDriver
from app.services.browser.native.live import (
    BrowserOwner,
    NativeBrowser,
    attached_browser,
    close_browser,
    open_browser,
)
from app.services.browser.native.store import delete_record, load_record, save_record
from app.services.browser.session import BrowserHostSession, chrome_host_url
from tests.unit.services.browser.conftest import FakeHostClient
from tests.unit.services.browser.native.conftest import (
    FakeDriver,
    host_session,
    native_browser,
    record,
)

_OWNER = BrowserOwner(user_id="u1", conversation_id="c1")
_SECRET = BrowserTaskSecret(value="hunter22", site="shop.test")


@dataclass
class _Host:
    """The browser host and the Browser-Use connection, as the live browser reaches them."""

    opened: list[dict[str, object]] = field(default_factory=list)
    released: list[tuple[str, str]] = field(default_factory=list)
    connected: list[dict[str, object]] = field(default_factory=list)
    drivers: list[FakeDriver] = field(default_factory=list)
    failure: EngineFailure | None = None
    probed: list[str] = field(default_factory=list)
    connect_error: Exception | None = None
    leases: list[tuple[str, Coroutine[object, object, None]]] = field(default_factory=list)
    metered: list[tuple[ModelCall, dict[str, object]]] = field(default_factory=list)

    async def open_host_session(
        self, *, user_id: str, host_url: str, start_url: str
    ) -> BrowserHostSession:
        self.opened.append({"user_id": user_id, "host_url": host_url, "start_url": start_url})
        host = host_session(f"s{len(self.opened)}")
        host.login_domains = {"shop.test", "a.test"}
        return host

    async def release_host_session(self, session: BrowserHostSession, user_id: str) -> None:
        self.released.append((session.session_id, user_id))

    async def connect(
        self, *, cdp_url: str, user_id: str, fortress: bool, engine: BrowserEngine
    ) -> PageDriver:
        self.connected.append(
            {"cdp_url": cdp_url, "user_id": user_id, "fortress": fortress, "engine": engine}
        )
        if self.connect_error is not None:
            raise self.connect_error
        driver = FakeDriver()
        self.drivers.append(driver)
        return cast(PageDriver, driver)

    async def engine_failure(self, session: BrowserHostSession) -> EngineFailure | None:
        self.probed.append(session.session_id)
        return self.failure

    def spawn(self, coro: Coroutine[object, object, None], *, name: str) -> None:
        self.leases.append((name, coro))

    def meter(self, call: ModelCall, **context: object) -> None:
        self.metered.append((call, context))


@pytest.fixture
def host(
    monkeypatch: pytest.MonkeyPatch, fake_redis: fakeredis.aioredis.FakeRedis
) -> Iterator[_Host]:
    fake = _Host()
    monkeypatch.setattr(live, "_LIVE", {})
    monkeypatch.setattr(live, "open_host_session", fake.open_host_session)
    monkeypatch.setattr(live, "release_host_session", fake.release_host_session)
    monkeypatch.setattr(live, "engine_failure", fake.engine_failure)
    monkeypatch.setattr(live, "spawn_background_task", fake.spawn)
    monkeypatch.setattr(live, "meter_call", fake.meter)
    monkeypatch.setattr(PageDriver, "connect", fake.connect)
    yield fake
    for _, lease in fake.leases:
        lease.close()


async def _free() -> None:
    """Charge nothing: the quota is not what these tests are about."""


async def test_open_browser_opens_a_context_records_it_and_holds_its_lease(
    host: _Host, renewer: "_Renewals"
) -> None:
    browser, created = await open_browser(
        _OWNER, "https://shop.test/", {"pw": _SECRET}, charge=_free
    )
    assert created
    assert host.opened == [
        {
            "user_id": "u1",
            "host_url": chrome_host_url(),
            "start_url": "https://shop.test/",
        }
    ]
    assert host.connected == [
        {
            "cdp_url": "ws://host/cdp/s1",
            "user_id": "u1",
            "fortress": False,
            "engine": BrowserEngine.CHROMIUM,
        }
    ]
    saved = await load_record("c1")
    assert saved is not None
    assert saved == record("s1").model_copy(
        update={"login_domains": ["a.test", "shop.test"], "opened_at": saved.opened_at}
    )
    assert browser.record == saved
    assert browser.secrets.names == ["pw"]
    assert await attached_browser(_OWNER) is browser
    [(name, lease)] = host.leases
    assert name == "native_browser_lease"
    await lease
    assert renewer.renewals == [("s1", "http://host"), ("s1", "http://host")]
    assert host.released == [("s1", "u1")]


async def test_a_second_open_reuses_the_live_browser_for_the_newest_call(host: _Host) -> None:
    first, _ = await open_browser(_OWNER, "https://shop.test/", {}, charge=_free)
    caller = BrowserOwner(user_id="u1", conversation_id="c1", stream_id="run-2")
    second, created = await open_browser(
        caller, "https://other.test/", {"pw": _SECRET}, charge=_free
    )
    assert second is first
    assert not created
    assert second.owner is caller
    assert len(host.opened) == 1
    assert second.secrets.names == ["pw"]


async def test_an_open_that_cannot_connect_releases_the_context_and_its_record(
    host: _Host,
) -> None:
    host.connect_error = BrowserUnavailableError("no CDP")
    with pytest.raises(BrowserUnavailableError, match="no CDP"):
        await open_browser(_OWNER, "https://shop.test/", {}, charge=_free)
    assert host.released == [("s1", "u1")]
    assert await load_record("c1") is None
    assert live._LIVE == {}


async def test_no_record_means_no_browser_and_a_stale_live_one_is_dropped(host: _Host) -> None:
    await open_browser(_OWNER, "https://shop.test/", {}, charge=_free)
    await delete_record("c1")
    assert await attached_browser(_OWNER) is None
    assert host.drivers[0].disconnected
    assert live._LIVE == {}
    assert host.released == []


async def test_another_users_record_is_refused_and_left_alone(host: _Host) -> None:
    await save_record("c1", record(user_id="someone-else"))
    with pytest.raises(BrowserUnavailableError):
        await attached_browser(_OWNER)
    assert host.connected == []
    assert await load_record("c1") is not None


async def test_a_record_whose_context_is_gone_from_its_host_is_dropped(host: _Host) -> None:
    await save_record("c1", record("s7"))
    host.failure = EngineFailure.SESSION_GONE
    assert await attached_browser(_OWNER) is None
    assert host.probed == ["s7"]
    assert await load_record("c1") is None
    assert host.connected == []


async def test_a_record_another_process_opened_is_reattached(host: _Host) -> None:
    saved = record("s7").model_copy(update={"login_domains": ["shop.test"], "steps": 4})
    await save_record("c1", saved)
    browser = await attached_browser(_OWNER)
    assert browser is not None
    assert host.probed == ["s7"]
    assert host.connected[0]["cdp_url"] == "ws://host/cdp/s7"
    assert browser.record == saved
    assert browser.host == BrowserHostSession(
        session_id="s7",
        cdp_url="ws://host/cdp/s7",
        host_url="http://host",
        engine=BrowserEngine.CHROMIUM,
        fortress=False,
        start_domain="shop.test",
        login_domains={"shop.test"},
    )
    assert len(host.leases) == 1


async def test_a_live_browser_on_an_older_context_is_dropped_for_the_recorded_one(
    host: _Host,
) -> None:
    old, _ = await open_browser(_OWNER, "https://shop.test/", {}, charge=_free)
    await save_record("c1", record("s9"))
    browser = await attached_browser(_OWNER)
    assert browser is not None
    assert browser is not old
    assert browser.record.session_id == "s9"
    assert host.drivers[0].disconnected
    assert not host.drivers[1].disconnected


async def test_close_browser_deletes_its_record_and_releases_its_context(host: _Host) -> None:
    browser, _ = await open_browser(_OWNER, "https://shop.test/", {}, charge=_free)
    closed: list[bool] = []
    browser.scope.callback(lambda: closed.append(True))
    await close_browser(browser)
    assert await load_record("c1") is None
    assert host.released == [("s1", "u1")]
    assert host.drivers[0].disconnected
    assert closed == [True]
    assert live._LIVE == {}


async def test_touch_saves_the_logins_sorted_and_restarts_the_window(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    browser = native_browser()
    browser.host.login_domains = {"b.test", "a.test"}
    await browser.touch()
    saved = await load_record("c1")
    assert saved is not None
    assert saved.login_domains == ["a.test", "b.test"]


def test_each_step_card_takes_the_next_index() -> None:
    browser = native_browser()
    assert [browser.next_step(), browser.next_step()] == [1, 2]
    assert browser.record.steps == 2


def test_a_model_call_is_metered_to_the_owner_and_run_as_it_lands(host: _Host) -> None:
    owner = BrowserOwner(user_id="u1", conversation_id="c1", root_request_id="req-1")
    browser = native_browser(owner=owner)
    call = ModelCall(
        component=CallComponent.JEV,
        provider="openrouter",
        model="m",
        latency_ms=1,
        input_tokens=10,
        output_tokens=2,
    )
    browser.ledger.add(call)
    assert host.metered == [
        (
            call,
            {
                "user_id": "u1",
                "root_request_id": "req-1",
                "agent_name": BROWSER_NATIVE_AGENT_NAME,
            },
        )
    ]


# --- the lease renewer -----------------------------------------------------------


class _Renewals(FakeHostClient):
    """The host's lease endpoint; after_renewals deletes the record once that many renewals landed."""

    def __init__(self, after_renewals: int) -> None:
        super().__init__()
        self.after_renewals = after_renewals

    async def renew_session_lease(self, session_id: str, host_url: str) -> None:
        try:
            await super().renew_session_lease(session_id, host_url)
        finally:
            if len(self.renewals) >= self.after_renewals:
                await delete_record("c1")


@pytest.fixture
def renewer(host: _Host, monkeypatch: pytest.MonkeyPatch) -> _Renewals:
    fake = _Renewals(after_renewals=2)
    monkeypatch.setattr(live, "host_client", fake)
    monkeypatch.setattr(live, "BROWSER_SESSION_LEASE_RENEW_SECONDS", 0)
    return fake


async def _held(host: _Host) -> NativeBrowser:
    browser, _ = await open_browser(_OWNER, "https://shop.test/", {}, charge=_free)
    return browser


async def test_the_lease_is_renewed_while_the_record_lives_then_released(
    host: _Host, renewer: _Renewals
) -> None:
    browser = await _held(host)
    await live._hold(browser)
    assert renewer.renewals == [("s1", "http://host"), ("s1", "http://host")]
    assert host.released == [("s1", "u1")]
    assert host.drivers[0].disconnected


async def test_a_record_now_naming_another_context_releases_this_one(
    host: _Host, renewer: _Renewals
) -> None:
    browser = await _held(host)
    await save_record("c1", record("s2"))
    await live._hold(browser)
    assert renewer.renewals == []
    assert host.released == [("s1", "u1")]


async def test_a_context_gone_from_its_host_is_dropped_without_a_release(
    host: _Host, renewer: _Renewals
) -> None:
    browser = await _held(host)
    renewer.gone.add("s1")
    renewer.after_renewals = 99
    await live._hold(browser)
    assert await load_record("c1") is None
    assert host.released == []
    assert host.drivers[0].disconnected
    assert live._LIVE == {}


async def test_a_failed_renewal_is_tried_again_at_the_next_beat(
    host: _Host, renewer: _Renewals
) -> None:
    browser = await _held(host)
    renewer.renew_errors.append(BrowserUnavailableError("host busy"))
    await live._hold(browser)
    assert len(renewer.renewals) == 2
    assert host.released == [("s1", "u1")]


async def test_a_browser_this_process_no_longer_holds_is_not_renewed(
    host: _Host, renewer: _Renewals
) -> None:
    browser = await _held(host)
    live._LIVE.clear()
    await live._hold(browser)
    assert renewer.renewals == []
    assert host.released == []


async def test_only_a_newly_opened_browser_is_charged_to_the_quota(
    host: _Host, renewer: "_Renewals"
) -> None:
    """Every browser_open used to burn the plan's browser quota, a navigation of the open browser too."""
    charged: list[str] = []

    async def charge() -> None:
        charged.append("open")

    await open_browser(_OWNER, "https://shop.test/", {}, charge=charge)
    await open_browser(_OWNER, "https://shop.test/next", {}, charge=charge)

    assert charged == ["open"]


async def test_a_refused_charge_opens_no_browser(host: _Host, renewer: "_Renewals") -> None:
    class OverQuotaError(Exception):
        pass

    async def refuse() -> None:
        raise OverQuotaError

    with pytest.raises(OverQuotaError):
        await open_browser(_OWNER, "https://shop.test/", {}, charge=refuse)
    assert await load_record(_OWNER.conversation_id) is None
    assert host.opened == []
