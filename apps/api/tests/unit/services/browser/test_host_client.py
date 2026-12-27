"""The API's client for the browser host, against an in-process httpx transport.

Every call sends the host key and its own deadline, and every failure lands as
one of three typed errors the browser tool turns into a clean message.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
import json
from typing import Any

import httpx
from playwright.sync_api import StorageState
import pytest

from app.browser_host import server
from app.browser_host.wire import BrowserHolder, CreatedSession, SeedLoginRequest, SessionInfo
from app.config.browser_host_settings import browser_host_settings
from app.config.settings import settings
from app.constants.browser import BROWSER_HOST_KEY_HEADER, BrowserEngine
from app.services.browser import host_client
from app.services.browser.exceptions import (
    BrowserConcurrencyLimit,
    BrowserHostConflict,
    BrowserSessionGone,
    BrowserUnavailableError,
)

pytestmark = pytest.mark.unit

_HOST = "http://browser-host:8930"


@dataclass(frozen=True)
class _Address:
    session_id: str
    host_url: str


_SESSION = _Address("s1", _HOST)
_STATE: StorageState = {"cookies": [{"name": "a", "value": "1", "domain": "x.com"}], "origins": []}


class _Host:
    """Answers each request from a route table and records what it was sent."""

    def __init__(self, routes: dict[str, httpx.Response]) -> None:
        self.routes = routes
        self.requests: list[httpx.Request] = []
        self.timeouts: list[object] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        self.timeouts.append(request.extensions["timeout"]["read"])
        return self.routes[f"{request.method} {request.url.path}"]


@pytest.fixture
def host(monkeypatch: pytest.MonkeyPatch) -> Callable[[dict[str, httpx.Response]], _Host]:
    def _install(routes: dict[str, httpx.Response]) -> _Host:
        fake = _Host(routes)
        client = httpx.AsyncClient(transport=httpx.MockTransport(fake.handle))
        monkeypatch.setattr(host_client, "_http", client)
        return fake

    monkeypatch.setattr(settings, "BROWSER_HOST_KEY", "the-key")
    monkeypatch.setattr(browser_host_settings, "BROWSER_HOST_KEY", "the-key")
    return _install


async def test_a_session_is_created_with_its_seed_the_key_and_a_deadline(host: Any) -> None:
    fake = host(
        {
            "POST /sessions": httpx.Response(
                200,
                json={
                    "session_id": "s1",
                    "cdp_ws": "ws://c",
                    "live_ws": "ws://l",
                    "engine": "obscura",
                },
            )
        }
    )

    created = await host_client.create_session(_STATE, _HOST, "u1")

    assert created == CreatedSession(
        session_id="s1",
        cdp_ws="ws://c",
        live_ws="ws://l",
        engine=BrowserEngine.OBSCURA,
    )
    sent = fake.requests[0]
    assert json.loads(sent.content) == {"storage_state": _STATE, "user_id": "u1"}
    assert server._key_valid(sent.headers.get(BROWSER_HOST_KEY_HEADER)) is True
    assert sent.headers["X-Host-Deadline"] == "30.0"
    assert fake.timeouts == [30.0]


async def test_a_host_at_capacity_is_a_concurrency_limit(host: Any) -> None:
    host({"POST /sessions": httpx.Response(429, json={"detail": "at_capacity"})})

    with pytest.raises(BrowserConcurrencyLimit) as refused:
        await host_client.create_session(None, _HOST, "u1")
    assert refused.value.args == ("The browser host is at capacity; try again shortly.",)


async def test_a_dispose_returns_the_state(host: Any) -> None:
    fake = host({"DELETE /sessions/s1": httpx.Response(200, json={"storage_state": _STATE})})

    assert await host_client.delete_session(_SESSION) == _STATE
    assert [r.headers["X-Host-Deadline"] for r in fake.requests] == ["15.0"]


async def test_renewing_a_lease_posts_to_the_sessions_lease(host: Any) -> None:
    fake = host({"POST /sessions/s1/lease": httpx.Response(204)})

    await host_client.renew_session_lease(_SESSION, 1890)

    assert [str(r.url) for r in fake.requests] == [f"{_HOST}/sessions/s1/lease"]
    assert json.loads(fake.requests[0].content) == {"seconds": 1890}


async def test_giving_the_browser_names_who_holds_it(host: Any) -> None:
    fake = host({"POST /sessions/s1/holder": httpx.Response(204)})

    await host_client.give_browser(_SESSION, BrowserHolder.USER)

    assert json.loads(fake.requests[0].content) == {"holder": "user"}


async def test_a_running_cell_is_put_on_its_session(host: Any) -> None:
    fake = host({"PUT /sessions/s1/cell": httpx.Response(204)})

    await host_client.note_cell(_SESSION, 135)

    assert [str(r.url) for r in fake.requests] == [f"{_HOST}/sessions/s1/cell"]
    assert json.loads(fake.requests[0].content) == {"seconds": 135}


async def test_session_info_is_read_inside_the_callers_own_deadline(host: Any) -> None:
    fake = host(
        {
            "GET /sessions/s1": httpx.Response(
                200,
                json={"session_id": "s1", "live": True, "url": "https://x.com", "title": None},
            )
        }
    )

    info = await host_client.get_session(_SESSION, timeout=5.0)

    assert info == SessionInfo(session_id="s1", live=True, url="https://x.com")
    assert fake.requests[0].headers["X-Host-Deadline"] == "5.0"
    assert fake.timeouts == [5.0]


async def test_without_a_key_none_is_sent(host: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = host({"POST /sessions/s1/lease": httpx.Response(204)})
    monkeypatch.setattr(settings, "BROWSER_HOST_KEY", None)

    await host_client.renew_session_lease(_SESSION, 90)

    assert "X-Host-Key" not in fake.requests[0].headers


_CALLS: list[Callable[[], Awaitable[object]]] = [
    lambda: host_client.delete_session(_SESSION),
    lambda: host_client.renew_session_lease(_SESSION, 90),
    lambda: host_client.get_session(_SESSION),
]
_ROUTES = [
    "DELETE /sessions/s1",
    "POST /sessions/s1/lease",
    "GET /sessions/s1",
]


@pytest.mark.parametrize(("call", "route"), list(zip(_CALLS, _ROUTES, strict=True)))
async def test_a_gone_session_is_session_gone_and_anything_else_unavailable(
    host: Any, call: Callable[[], Awaitable[object]], route: str
) -> None:
    host({route: httpx.Response(404, json={"detail": "session not found"})})
    with pytest.raises(BrowserSessionGone, match="404"):
        await call()

    host({route: httpx.Response(503, json={"detail": "browser engine unresponsive"})})
    with pytest.raises(BrowserUnavailableError, match="503") as unavailable:
        await call()
    assert not isinstance(unavailable.value, BrowserSessionGone)


async def test_a_step_the_host_can_never_take_is_a_conflict_carrying_its_reason(
    host: Any,
) -> None:
    route = "POST /sessions/s1/refusals/r1/permit"
    host({route: httpx.Response(409, json={"detail": "not_permittable"})})
    with pytest.raises(BrowserHostConflict) as conflict:
        await host_client.permit_refusal(_SESSION, "r1")
    assert str(conflict.value) == "not_permittable"


async def test_an_unreachable_host_is_unavailable_naming_the_host(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    real = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kw: real(transport=httpx.MockTransport(_refuse), **kw),
    )

    with pytest.raises(
        BrowserUnavailableError, match=f"Could not reach the browser host at {_HOST}"
    ):
        await host_client.create_session(None, _HOST, "u1")


async def test_a_host_address_with_a_trailing_slash_reaches_the_same_route(host: Any) -> None:
    fake = host({"POST /sessions/s1/lease": httpx.Response(204)})

    await host_client.renew_session_lease(_Address("s1", f"{_HOST}/"), 60)

    assert [str(r.url) for r in fake.requests] == [f"{_HOST}/sessions/s1/lease"]


async def test_reading_the_storage_state_leaves_the_session_open(host: Any) -> None:
    fake = host(
        {"GET /sessions/s1/storage-state": httpx.Response(200, json={"storage_state": _STATE})}
    )

    assert await host_client.read_storage_state(_SESSION) == _STATE
    assert [r.method for r in fake.requests] == ["GET"]


async def test_a_login_is_seeded_with_the_page_it_ended_on(host: Any) -> None:
    fake = host({"POST /sessions/s1/login": httpx.Response(204)})
    login = SeedLoginRequest(
        url="https://shop.com/account", storage_state={"cookies": [], "origins": []}
    )

    await host_client.seed_login(_SESSION, login)

    assert json.loads(fake.requests[0].content) == {
        "url": "https://shop.com/account",
        "storage_state": {"cookies": [], "origins": []},
    }
    # A page load, not a quick read: it gets as long as opening a browser does.
    assert fake.timeouts == [host_client._CREATE_TIMEOUT_SECONDS]
