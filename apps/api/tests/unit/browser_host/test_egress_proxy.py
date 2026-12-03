"""The egress relay: every engine request reaches the upstream proxy with the host's credential, or fails.

The upstream is a real loopback server standing in for the proxy, recording the
request heads it is sent; nothing leaves the machine.
"""

from __future__ import annotations

import asyncio
import base64
from collections.abc import AsyncIterator
from typing import Any
from unittest.mock import MagicMock

from pydantic import SecretStr
import pytest
import pytest_asyncio

from app.browser_host import host as host_mod
from app.browser_host.egress_proxy import (
    EGRESS_PROBE_AUTHORITY,
    EgressProxy,
    EgressProxyError,
    EgressUpstream,
)
from app.config.browser_host_settings import browser_host_settings
from app.constants.browser import BrowserEngine
from shared.py.wide_events import log
from tests.unit.browser_host.conftest import Launcher, StubEngine, make_host

pytestmark = pytest.mark.unit

_PASSWORD = "s3cr3t-pw"
_CREDENTIAL = "Basic " + base64.b64encode(f"user:{_PASSWORD}".encode()).decode()
_BODY = b"hello"


class _Upstream:
    """A stand-in upstream proxy: records every request head and answers with status."""

    def __init__(self, status: int = 200) -> None:
        self.status = status
        self.heads: list[str] = []
        self.server: asyncio.Server | None = None

    @property
    def port(self) -> int:
        assert self.server is not None
        port: int = self.server.sockets[0].getsockname()[1]
        return port

    def url(self, userinfo: str = f"user:{_PASSWORD}@") -> SecretStr:
        return SecretStr(f"http://{userinfo}127.0.0.1:{self.port}")

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        head = (await reader.readuntil(b"\r\n\r\n")).decode()
        self.heads.append(head)
        if self.status != 200:
            writer.write(f"HTTP/1.1 {self.status} No\r\nContent-Length: 0\r\n\r\n".encode())
        elif head.startswith("CONNECT "):
            writer.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
            # The tunnel echoes, standing in for the site behind it.
            while data := await reader.read(1024):
                writer.write(data)
                await writer.drain()
        else:
            writer.write(
                b"HTTP/1.1 200 OK\r\nConnection: keep-alive\r\nContent-Length: 5\r\n\r\n" + _BODY
            )
        await writer.drain()
        writer.close()


@pytest_asyncio.fixture
async def upstream() -> AsyncIterator[_Upstream]:
    fake = _Upstream()
    fake.server = await asyncio.start_server(fake._serve, "127.0.0.1", 0)
    yield fake
    fake.server.close()
    await fake.server.wait_closed()


@pytest_asyncio.fixture
async def relay(upstream: _Upstream) -> AsyncIterator[EgressProxy]:
    proxy = EgressProxy(EgressUpstream.parse(upstream.url()))
    await proxy.start()
    yield proxy
    await proxy.stop()


async def _ask(relay: EgressProxy, request: bytes) -> tuple[asyncio.StreamReader, Any]:
    port = int(relay.url.rpartition(":")[2])
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(request)
    await writer.drain()
    return reader, writer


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
        _PASSWORD,
    ],
)
def test_a_malformed_proxy_url_fails_without_echoing_it(url: str) -> None:
    with pytest.raises(EgressProxyError) as raised:
        EgressUpstream.parse(SecretStr(url))

    assert _PASSWORD not in str(raised.value)


# --- relaying ---


async def test_a_tunnel_reaches_the_upstream_with_the_hosts_credential_not_the_clients(
    relay: EgressProxy, upstream: _Upstream
) -> None:
    reader, writer = await _ask(
        relay,
        b"CONNECT site.example:443 HTTP/1.1\r\nHost: site.example:443\r\n"
        b"Proxy-Authorization: Basic Y2xpZW50OmZvcmdlZA==\r\n\r\n",
    )

    assert await reader.readuntil(b"\r\n\r\n") == b"HTTP/1.1 200 Connection established\r\n\r\n"
    writer.write(b"tls bytes")
    await writer.drain()
    assert await reader.readexactly(9) == b"tls bytes"
    writer.close()
    [head] = upstream.heads
    assert head.startswith("CONNECT site.example:443 HTTP/1.1\r\n")
    assert f"Proxy-Authorization: {_CREDENTIAL}" in head
    assert "Y2xpZW50OmZvcmdlZA==" not in head


async def test_a_plain_request_carries_the_credential_and_its_connection_is_never_reused(
    relay: EgressProxy, upstream: _Upstream
) -> None:
    reader, writer = await _ask(
        relay,
        b"GET http://site.example/page HTTP/1.1\r\nHost: site.example\r\n"
        b"Proxy-Connection: keep-alive\r\nConnection: keep-alive\r\n\r\n",
    )

    head = await reader.readuntil(b"\r\n\r\n")
    assert await reader.readexactly(len(_BODY)) == _BODY
    writer.close()
    # The client sends its next request on a new connection, which the relay authorizes again.
    assert b"Connection: close" in head
    assert b"keep-alive" not in head
    [sent] = upstream.heads
    assert f"Proxy-Authorization: {_CREDENTIAL}" in sent
    assert "Connection: close" in sent
    assert "keep-alive" not in sent


async def test_a_request_that_is_not_a_proxy_request_is_refused_and_never_forwarded(
    relay: EgressProxy, upstream: _Upstream
) -> None:
    reader, writer = await _ask(relay, b"GET /admin HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")

    assert (await reader.read()).startswith(b"HTTP/1.1 400 ")
    writer.close()
    assert upstream.heads == []


async def test_an_unreachable_upstream_fails_the_request_instead_of_going_direct(
    relay: EgressProxy, upstream: _Upstream, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert upstream.server is not None
    upstream.server.close()
    await upstream.server.wait_closed()
    warning = MagicMock()
    monkeypatch.setattr(log, "warning", warning)

    reader, writer = await _ask(
        relay, b"GET http://site.example/ HTTP/1.1\r\nHost: site.example\r\n\r\n"
    )

    assert (await reader.read()).startswith(b"HTTP/1.1 502 ")
    writer.close()
    warning.assert_called_once()
    assert _PASSWORD not in repr(warning.call_args)


async def test_a_refused_credential_is_logged_without_it(
    relay: EgressProxy, upstream: _Upstream, monkeypatch: pytest.MonkeyPatch
) -> None:
    upstream.status = 407
    error = MagicMock()
    monkeypatch.setattr(log, "error", error)

    reader, writer = await _ask(relay, b"CONNECT site.example:443 HTTP/1.1\r\n\r\n")

    assert (await reader.readuntil(b"\r\n\r\n")).startswith(b"HTTP/1.1 407 ")
    writer.close()
    error.assert_called_once()
    logged = repr(error.call_args)
    assert _PASSWORD not in logged
    assert _CREDENTIAL.split()[1] not in logged


# --- the startup check ---


async def test_the_check_passes_once_the_upstream_opens_a_tunnel_with_the_credential(
    relay: EgressProxy, upstream: _Upstream
) -> None:
    await relay.check()

    [head] = upstream.heads
    assert head.startswith(f"CONNECT {EGRESS_PROBE_AUTHORITY} HTTP/1.1\r\n")
    assert f"Proxy-Authorization: {_CREDENTIAL}" in head


@pytest.mark.parametrize("status", [407, 502])
async def test_the_check_fails_naming_the_status_when_the_upstream_refuses(
    relay: EgressProxy, upstream: _Upstream, status: int
) -> None:
    upstream.status = status

    with pytest.raises(EgressProxyError, match=f"status {status}") as raised:
        await relay.check()

    assert _PASSWORD not in str(raised.value)


async def test_the_check_fails_when_nothing_answers_at_the_upstream(
    relay: EgressProxy, upstream: _Upstream
) -> None:
    assert upstream.server is not None
    upstream.server.close()
    await upstream.server.wait_closed()

    with pytest.raises(EgressProxyError, match="did not answer"):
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
