"""The egress relay: every engine request reaches the upstream proxy with the host's credential, or fails.

The upstream is a real loopback server standing in for the proxy, recording the
request heads and bodies it is sent; nothing leaves the machine.
"""

from __future__ import annotations

import asyncio
import base64
from collections import Counter
from collections.abc import AsyncIterator
from typing import Any
from unittest.mock import MagicMock

from pydantic import SecretStr
import pytest
import pytest_asyncio

from app.browser_host import egress_proxy as egress_mod, host as host_mod
from app.browser_host.egress_proxy import (
    EgressProxy,
    EgressProxyError,
    EgressUpstream,
    open_relays,
    relay_for,
)
from app.browser_host.engine import proxy_bypass_list
from app.config.browser_host_settings import browser_host_settings
from app.constants.browser import BrowserEngine
from shared.py.wide_events import log
from tests.unit.browser_host.conftest import FakeEngine, Launcher, StubEngine, make_host

pytestmark = pytest.mark.unit

_PASSWORD = "s3cr3t-pw"
_CREDENTIAL = "Basic " + base64.b64encode(f"user:{_PASSWORD}".encode()).decode()
_AUTH_FIELD = f"Proxy-Authorization: {_CREDENTIAL}\r\n".encode()
_SITE_ANSWER = (
    b"HTTP/1.1 200 OK\r\nConnection: keep-alive, X-Resp-Hop\r\nX-Resp-Hop: 1\r\n"
    b"Keep-Alive: timeout=5\r\nContent-Length: 5\r\n\r\nhello"
)
# Waits the tests shorten, so a hang is seen in well under a second.
_SHORT_WAIT_SECONDS = 0.2


class _Upstream:
    """A stand-in upstream proxy: records what it is sent and answers as its mode says."""

    def __init__(self) -> None:
        self.status = 200
        self.silent = False
        self.answer = _SITE_ANSWER
        self.heads: list[bytes] = []
        self.bodies: list[bytes] = []
        self.server: asyncio.Server | None = None
        self.port = 0
        #: Set once a tunnel's client side has closed it.
        self.tunnel_closed = asyncio.Event()

    async def start(self) -> None:
        self.server = await asyncio.start_server(self.serve, "127.0.0.1", 0, limit=1 << 20)
        self.port = self.server.sockets[0].getsockname()[1]

    def url(self, userinfo: str = f"user:{_PASSWORD}@") -> SecretStr:
        return SecretStr(f"http://{userinfo}127.0.0.1:{self.port}")

    async def stop(self) -> None:
        assert self.server is not None
        self.server.close()
        await self.server.wait_closed()

    async def serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        head = await reader.readuntil(b"\r\n\r\n")
        self.heads.append(head)
        if self.silent:
            await reader.read()
        elif self.status != 200:
            writer.write(f"HTTP/1.1 {self.status} No\r\nContent-Length: 0\r\n\r\n".encode())
        elif head.startswith(b"CONNECT "):
            writer.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
            # The tunnel echoes, standing in for the site behind it.
            while data := await reader.read(1024):
                writer.write(data)
                await writer.drain()
            self.tunnel_closed.set()
        else:
            length = next(
                (
                    int(f.split(b":")[1])
                    for f in head.split(b"\r\n")
                    if f.startswith(b"Content-Length")
                ),
                0,
            )
            self.bodies.append(await reader.readexactly(length))
            writer.write(self.answer)
        await writer.drain()
        writer.close()


@pytest_asyncio.fixture
async def upstream() -> AsyncIterator[_Upstream]:
    fake = _Upstream()
    await fake.start()
    yield fake
    assert fake.server is not None
    fake.server.close()


@pytest_asyncio.fixture
async def relay(upstream: _Upstream) -> AsyncIterator[EgressProxy]:
    proxy = await EgressProxy.open(EgressUpstream.parse(upstream.url()))
    yield proxy
    proxy.close()


async def _ask(relay: EgressProxy, request: bytes) -> tuple[asyncio.StreamReader, Any]:
    port = int(relay.url.rpartition(":")[2])
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(request)
    await writer.drain()
    return reader, writer


async def _answer_to(relay: EgressProxy, request: bytes) -> bytes:
    """Send request and read the relay's whole answer, up to its close."""
    reader, writer = await _ask(relay, request)
    async with asyncio.timeout(5):
        answer = await reader.read()
    writer.close()
    return answer


# --- the upstream's address and credential ---


def test_a_proxy_url_with_credentials_becomes_its_basic_credential() -> None:
    upstream = EgressUpstream.parse(SecretStr("http://us%40er:p%3Ass@94.192.152.105:6000"))

    assert (upstream.host, upstream.port) == ("94.192.152.105", 6000)
    assert upstream.authorization == "Basic " + base64.b64encode(b"us@er:p:ss").decode()
    assert upstream.address == "94.192.152.105:6000"


def test_a_proxy_url_without_credentials_sends_none() -> None:
    assert EgressUpstream.parse(SecretStr("http://10.0.0.1:3128")).authorization is None


@pytest.mark.parametrize(
    "url",
    [
        f"socks5://user:{_PASSWORD}@10.0.0.1:1080",
        f"http://user:{_PASSWORD}@10.0.0.1",
        f"http://user:{_PASSWORD}@10.0.0.1:notaport",
        # urlsplit itself refuses this netloc, quoting it in its message.
        f"http://user:{_PASSWORD}@proxy.example：8080",
        _PASSWORD,
    ],
)
def test_a_malformed_proxy_url_fails_without_echoing_it(url: str) -> None:
    with pytest.raises(EgressProxyError) as raised:
        EgressUpstream.parse(SecretStr(url))

    assert _PASSWORD not in str(raised.value)
    # A traceback prints the chained exception too, and urlsplit's names the password.
    assert raised.value.__cause__ is None
    assert raised.value.__suppress_context__ or raised.value.__context__ is None


# --- relaying ---


async def test_a_tunnel_reaches_the_upstream_with_the_hosts_credential_not_the_clients(
    relay: EgressProxy, upstream: _Upstream
) -> None:
    reader, writer = await _ask(
        relay,
        b"CONNECT site.example:443 HTTP/1.1\r\nHost: site.example:443\r\n"
        b"Proxy-Authorization: Bearer forged:token\r\n\r\n",
    )

    assert await reader.readuntil(b"\r\n\r\n") == b"HTTP/1.1 200 Connection established\r\n\r\n"
    writer.write(b"tls bytes")
    await writer.drain()
    assert await reader.readexactly(9) == b"tls bytes"
    writer.close()
    assert upstream.heads == [
        b"CONNECT site.example:443 HTTP/1.1\r\nHost: site.example:443\r\n" + _AUTH_FIELD + b"\r\n"
    ]


async def test_a_plain_request_carries_the_credential_and_neither_hop_is_reused(
    relay: EgressProxy, upstream: _Upstream
) -> None:
    answer = await _answer_to(
        relay,
        b"GET http://site.example/page HTTP/1.1\r\nHost: site.example\r\n"
        b"Proxy-Connection: keep-alive\r\nConnection: keep-alive,X-Hop\r\nX-Hop: 1\r\n"
        b"Keep-Alive: timeout=5\r\nAccept: */*\r\n\r\n",
    )

    # The client sends its next request on a new connection, which the relay authorizes again.
    assert answer == b"HTTP/1.1 200 OK\r\nContent-Length: 5\r\nConnection: close\r\n\r\nhello"
    assert upstream.heads == [
        b"GET http://site.example/page HTTP/1.1\r\nHost: site.example\r\nAccept: */*\r\n"
        + _AUTH_FIELD
        + b"Connection: close\r\n\r\n"
    ]


async def test_a_tunnel_the_client_closes_is_closed_upstream_too(
    relay: EgressProxy, upstream: _Upstream
) -> None:
    reader, writer = await _ask(relay, b"CONNECT site.example:443 HTTP/1.1\r\n\r\n")
    await reader.readuntil(b"\r\n\r\n")

    writer.close()

    async with asyncio.timeout(2):
        await upstream.tunnel_closed.wait()


async def test_a_request_body_reaches_the_upstream_before_its_answer(
    relay: EgressProxy, upstream: _Upstream
) -> None:
    answer = await _answer_to(
        relay,
        b"POST http://site.example/form HTTP/1.1\r\nHost: site.example\r\n"
        b"Content-Length: 7\r\n\r\nname=ab",
    )

    assert answer.endswith(b"\r\n\r\nhello")
    assert upstream.bodies == [b"name=ab"]


async def test_heads_larger_than_asyncios_default_limit_pass_both_ways(
    relay: EgressProxy, upstream: _Upstream
) -> None:
    cookie = b"c=" + b"x" * 100_000
    upstream.answer = b"HTTP/1.1 200 OK\r\nSet-Cookie: " + cookie + b"\r\nContent-Length: 0\r\n\r\n"

    answer = await _answer_to(
        relay,
        b"GET http://site.example/ HTTP/1.1\r\nCookie: " + cookie + b"\r\n\r\n",
    )

    assert cookie in upstream.heads[0]
    assert cookie in answer


@pytest.mark.parametrize(
    "request_head",
    [
        b"GET /admin HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n",
        b"GET https://site.example/ HTTP/1.1\r\n\r\n",
        b"\x16\x03\x01 not http at all\r\n\r\n",
    ],
)
async def test_a_request_that_is_not_a_proxy_request_is_refused_and_never_forwarded(
    relay: EgressProxy, upstream: _Upstream, request_head: bytes
) -> None:
    answer = await _answer_to(relay, request_head)

    assert answer == b"HTTP/1.1 400 Bad Request\r\nConnection: close\r\n\r\n"
    assert upstream.heads == []


async def test_an_unreachable_upstream_fails_the_request_instead_of_going_direct(
    relay: EgressProxy, upstream: _Upstream, monkeypatch: pytest.MonkeyPatch
) -> None:
    await upstream.stop()
    warning = MagicMock()
    monkeypatch.setattr(log, "warning", warning)

    answer = await _answer_to(relay, b"GET http://site.example/ HTTP/1.1\r\n\r\n")

    assert answer == b"HTTP/1.1 502 Bad Gateway\r\nConnection: close\r\n\r\n"
    warning.assert_called_once()
    assert _PASSWORD not in repr(warning.call_args)


async def test_an_upstream_that_never_accepts_fails_the_request_in_time(
    relay: EgressProxy, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def never_accepts() -> None:
        await asyncio.Event().wait()

    monkeypatch.setattr(relay, "_dial", never_accepts)
    monkeypatch.setattr(egress_mod, "_ANSWER_TIMEOUT_SECONDS", _SHORT_WAIT_SECONDS)

    answer = await _answer_to(relay, b"GET http://site.example/ HTTP/1.1\r\n\r\n")

    assert answer == b"HTTP/1.1 502 Bad Gateway\r\nConnection: close\r\n\r\n"


async def test_an_upstream_that_never_answers_ends_the_relay_instead_of_holding_it(
    relay: EgressProxy, upstream: _Upstream, monkeypatch: pytest.MonkeyPatch
) -> None:
    upstream.silent = True
    monkeypatch.setattr(egress_mod, "_ANSWER_TIMEOUT_SECONDS", _SHORT_WAIT_SECONDS)

    assert await _answer_to(relay, b"CONNECT site.example:443 HTTP/1.1\r\n\r\n") == b""


async def test_a_client_that_never_finishes_its_head_is_dropped(
    relay: EgressProxy, upstream: _Upstream, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(egress_mod, "_HEAD_TIMEOUT_SECONDS", _SHORT_WAIT_SECONDS)

    assert await _answer_to(relay, b"GET http://site.example/ HTTP/1.1\r\n") == b""
    assert upstream.heads == []


async def test_a_refused_credential_is_logged_without_it(
    relay: EgressProxy, upstream: _Upstream, monkeypatch: pytest.MonkeyPatch
) -> None:
    upstream.status = 407
    error = MagicMock()
    monkeypatch.setattr(log, "error", error)

    answer = await _answer_to(relay, b"CONNECT site.example:443 HTTP/1.1\r\n\r\n")

    assert answer.startswith(b"HTTP/1.1 407 ")
    error.assert_called_once()
    logged = repr(error.call_args)
    assert _PASSWORD not in logged
    assert _CREDENTIAL.split()[1] not in logged


async def test_a_closed_relay_takes_no_new_connections(relay: EgressProxy) -> None:
    relay.close()

    with pytest.raises(ConnectionRefusedError):
        await _ask(relay, b"CONNECT site.example:443 HTTP/1.1\r\n\r\n")


# --- the startup check ---


async def test_the_check_passes_once_the_upstream_opens_a_tunnel_with_the_credential(
    relay: EgressProxy, upstream: _Upstream
) -> None:
    await relay.check()

    assert upstream.heads == [
        b"CONNECT example.com:443 HTTP/1.1\r\nHost: example.com:443\r\n" + _AUTH_FIELD + b"\r\n"
    ]


@pytest.mark.parametrize("status", [407, 502])
async def test_the_check_fails_naming_the_status_when_the_upstream_refuses(
    relay: EgressProxy, upstream: _Upstream, status: int
) -> None:
    upstream.status = status

    with pytest.raises(EgressProxyError, match=f"127.0.0.1:{upstream.port} .* status {status}$"):
        await relay.check()


async def test_the_check_fails_when_the_upstream_does_not_speak_http(
    relay: EgressProxy, upstream: _Upstream
) -> None:
    async def not_http(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await reader.readuntil(b"\r\n\r\n")
        writer.write(b"SSH-2.0-OpenSSH\r\n\r\n")
        await writer.drain()
        writer.close()

    await upstream.stop()
    upstream.server = await asyncio.start_server(not_http, "127.0.0.1", upstream.port)

    with pytest.raises(EgressProxyError, match="status None$"):
        await relay.check()


async def test_the_check_fails_naming_the_upstream_when_nothing_answers_there(
    relay: EgressProxy, upstream: _Upstream
) -> None:
    await upstream.stop()

    with pytest.raises(
        EgressProxyError,
        match=f"at 127.0.0.1:{upstream.port} did not answer: ConnectionRefusedError",
    ) as raised:
        await relay.check()

    assert isinstance(raised.value.__cause__, ConnectionRefusedError)


async def test_the_check_gives_up_on_an_upstream_that_accepts_and_never_answers(
    relay: EgressProxy, upstream: _Upstream, monkeypatch: pytest.MonkeyPatch
) -> None:
    upstream.silent = True
    monkeypatch.setattr(egress_mod, "_ANSWER_TIMEOUT_SECONDS", _SHORT_WAIT_SECONDS)

    with pytest.raises(EgressProxyError, match="did not answer: TimeoutError"):
        await relay.check()


# --- the host ---


async def test_a_host_with_a_proxy_launches_every_engine_through_its_relay(
    upstream: _Upstream, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(browser_host_settings, "BROWSER_ENGINE", BrowserEngine.OBSCURA)
    monkeypatch.setattr(browser_host_settings, "BROWSER_HOST_EGRESS_PROXY", upstream.url())
    launcher = Launcher(StubEngine())
    host = make_host(launch=launcher)

    await host.start()

    [relay_url] = launcher.egress_proxies
    assert relay_url is not None
    assert relay_url.startswith("http://127.0.0.1:")
    assert _PASSWORD not in relay_url
    await host.stop()
    with pytest.raises(ConnectionRefusedError):
        await asyncio.open_connection("127.0.0.1", int(relay_url.rpartition(":")[2]))


async def test_a_host_without_a_proxy_launches_its_engine_direct(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(browser_host_settings, "BROWSER_ENGINE", BrowserEngine.OBSCURA)
    monkeypatch.setattr(browser_host_settings, "BROWSER_HOST_EGRESS_PROXY", None)
    launcher = Launcher(StubEngine())
    host = make_host(launch=launcher)

    await host.start()

    assert launcher.egress_proxies == [None]
    await host.stop()


async def test_a_host_whose_proxy_refuses_it_fails_to_start_and_launches_nothing(
    upstream: _Upstream, monkeypatch: pytest.MonkeyPatch
) -> None:
    upstream.status = 407
    monkeypatch.setattr(browser_host_settings, "BROWSER_ENGINE", BrowserEngine.CHROMIUM)
    monkeypatch.setattr(browser_host_settings, "BROWSER_HOST_EGRESS_PROXY", upstream.url())
    resolve = MagicMock()
    monkeypatch.setattr(host_mod, "resolve_chromium_binary", resolve)
    launcher = Launcher(StubEngine())
    host = make_host(launch=launcher)

    with pytest.raises(EgressProxyError, match="status 407"):
        await host.start()

    assert launcher.launched == []
    resolve.assert_not_called()


# --- several addresses ---


def _two(upstream: _Upstream, other: str) -> SecretStr:
    return SecretStr(f"{upstream.url().get_secret_value()} {other}")


async def test_an_address_that_does_not_answer_is_left_out_and_the_rest_serve(
    upstream: _Upstream, unused_tcp_port: int
) -> None:
    relays = await open_relays(_two(upstream, f"http://127.0.0.1:{unused_tcp_port}"))

    assert [relay.upstream.port for relay in relays] == [upstream.port]
    relays[0].close()


async def test_no_address_answering_fails_with_why(unused_tcp_port: int) -> None:
    with pytest.raises(EgressProxyError, match="did not answer"):
        await open_relays(SecretStr(f"http://127.0.0.1:{unused_tcp_port}"))


async def test_a_malformed_address_beside_a_good_one_fails_without_echoing_it(
    upstream: _Upstream,
) -> None:
    with pytest.raises(EgressProxyError) as raised:
        await open_relays(_two(upstream, "socks5://u:hunter2@10.0.0.1:1"))

    assert "hunter2" not in str(raised.value)


def _relays(count: int) -> list[EgressProxy]:
    return [EgressProxy(EgressUpstream("10.0.0.1", port, None)) for port in range(count)]


def test_a_user_keeps_one_address_and_the_users_spread_over_all_of_them() -> None:
    relays = _relays(5)
    users = [f"user-{n}" for n in range(500)]
    first = {user: relay_for(user, relays) for user in users}

    assert {user: relay_for(user, relays[::-1]) for user in users} == first
    assert min(Counter(id(relay) for relay in first.values()).values()) > 60


def test_losing_an_address_moves_only_its_own_users() -> None:
    relays = _relays(5)
    users = [f"user-{n}" for n in range(200)]
    before = {user: relay_for(user, relays) for user in users}

    after = {user: relay_for(user, relays[1:]) for user in users}

    assert all(after[user] is before[user] for user in users if before[user] is not relays[0])


@pytest.mark.parametrize(
    ("kind", "user_id", "addresses", "own"),
    [
        (BrowserEngine.CHROMIUM, "u1", 3, True),
        (BrowserEngine.CHROMIUM, None, 3, False),
        (BrowserEngine.CHROMIUM, "u1", 1, False),
        (BrowserEngine.OBSCURA, "u1", 3, False),
    ],
)
async def test_a_users_context_gets_its_own_address_only_when_there_are_several(
    kind: BrowserEngine, user_id: str | None, addresses: int, own: bool
) -> None:
    engine = FakeEngine()
    host = make_host(StubEngine(kind=kind), mux=engine)
    relays = _relays(addresses)
    for port, relay in enumerate(relays):
        relay._port = 9000 + port
    host._egress = relays

    session = await host.create_context(None, user_id)

    options = engine.params_for("Target.createBrowserContext")[0]
    assert options is not None
    if own:
        assert options["proxyServer"] == relay_for("u1", relays).url
        assert options["proxyBypassList"] == proxy_bypass_list()
    else:
        assert "proxyServer" not in options
    host._egress = []
    session.end_timers()
    await host.stop()
