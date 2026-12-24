"""Each real engine reaches sites only through BROWSER_HOST_EGRESS_PROXY, presenting its credential.

The proxy is a local one that counts requests and refuses any without the
credential. The sites live under .test, which no resolver answers, so a page
that loads at all came through the proxy: it answers plain-HTTP requests
itself and tunnels every CONNECT to a local https server. Fortress runs on
Linux only (it ships no macOS build).
"""

from __future__ import annotations

import asyncio
import base64
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass, field
import http.server
from pathlib import Path
import ssl
import sys
import threading
from typing import Any, override

from pydantic import SecretStr
import pytest
import pytest_asyncio

from app.browser_host import engine as engine_mod
from app.browser_host.cdp_mux import cdp_call
from app.browser_host.egress_proxy import EgressProxyError, relay_for
from app.browser_host.host import BrowserHost, HostSession
from app.config.browser_host_settings import browser_host_settings
from app.constants.browser import BrowserEngine
from tests.integration.real.browser._stack.stack import required_binary
from tests.integration.real.browser._stack.tls import issue

_PASSWORD = "egress-test-pw"
_CREDENTIAL = "Basic " + base64.b64encode(f"gaia:{_PASSWORD}".encode()).decode()
_PLAIN_HOST = "plain.egress.test"
_TUNNELED_HOST = "secure.egress.test"
_PLAIN_TITLE = "answered-by-the-proxy"
_TUNNELED_TITLE = "reached-through-the-tunnel"
_LOAD_SECONDS = 15.0
_LOAD_POLL_SECONDS = 0.1


@dataclass
class _CountingProxy:
    """A proxy that requires the credential: tunnels go to the https site, plain requests it answers itself."""

    tunnel_port: int
    authorized: list[str] = field(default_factory=list)
    refused: list[str] = field(default_factory=list)
    server: asyncio.Server | None = None

    @property
    def port(self) -> int:
        assert self.server is not None
        port: int = self.server.sockets[0].getsockname()[1]
        return port

    async def serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            await self._answer(reader, writer)
        except (ConnectionError, asyncio.IncompleteReadError):
            pass
        finally:
            writer.close()

    async def _answer(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        head = (await reader.readuntil(b"\r\n\r\n")).decode("latin-1")
        request_line = head.split("\r\n", 1)[0]
        if f"\r\nProxy-Authorization: {_CREDENTIAL}\r\n" not in head:
            self.refused.append(request_line)
            writer.write(b"HTTP/1.1 407 Proxy Authentication Required\r\nContent-Length: 0\r\n\r\n")
            await writer.drain()
            return
        self.authorized.append(request_line)
        if not request_line.startswith("CONNECT "):
            body = f"<html><head><title>{_PLAIN_TITLE}</title></head></html>".encode()
            writer.write(
                b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nConnection: close\r\n"
                + f"Content-Length: {len(body)}\r\n\r\n".encode()
                + body
            )
            await writer.drain()
            return
        site_reader, site_writer = await asyncio.open_connection("127.0.0.1", self.tunnel_port)
        writer.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
        await writer.drain()
        await asyncio.gather(_copy(reader, site_writer), _copy(site_reader, writer))

    def requests_to(self, host: str) -> list[str]:
        return [line for line in self.authorized if host in line]


async def _copy(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        while data := await reader.read(65536):
            writer.write(data)
            await writer.drain()
    except ConnectionError:
        pass
    finally:
        writer.close()


class _SecurePage(http.server.BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        body = f"<html><head><title>{_TUNNELED_TITLE}</title></head></html>".encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    @override
    def log_message(self, format: str, *_: Any) -> None:
        return


@pytest.fixture
def https_site(tmp_path: Path) -> Iterator[tuple[int, Path]]:
    """Serve a page over TLS for the tunneled host; yield its port and the CA the engines trust."""
    tls = issue(tmp_path, "localhost", extra_names=(_TUNNELED_HOST,))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _SecurePage)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(tls.chain_file, tls.key_file)
    server.socket = context.wrap_socket(server.socket, server_side=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.server_address[1], tls.ca_file
    server.shutdown()


@pytest_asyncio.fixture
async def counting_proxy(https_site: tuple[int, Path]) -> AsyncIterator[_CountingProxy]:
    proxy = _CountingProxy(tunnel_port=https_site[0])
    proxy.server = await asyncio.start_server(proxy.serve, "127.0.0.1", 0)
    yield proxy
    proxy.server.close()


def _configure(monkeypatch: pytest.MonkeyPatch, engine: str) -> None:
    if engine == "obscura":
        monkeypatch.setattr(browser_host_settings, "BROWSER_ENGINE", BrowserEngine.OBSCURA)
        monkeypatch.setattr(browser_host_settings, "OBSCURA_BIN", required_binary("OBSCURA_BIN"))
        return
    if engine == "fortress" and not sys.platform.startswith("linux"):
        pytest.skip("Fortress ships no build for this platform")
    monkeypatch.setattr(browser_host_settings, "BROWSER_ENGINE", BrowserEngine.CHROMIUM)
    monkeypatch.setattr(browser_host_settings, "BROWSER_HOST_FORTRESS", engine == "fortress")
    binary = (
        required_binary("FORTRESS_BIN")
        if engine == "fortress"
        else required_binary("CHROMIUM_BIN", "google-chrome")
    )
    monkeypatch.setattr(browser_host_settings, "CHROMIUM_BIN", binary)


async def _title_after_loading(session: HostSession, url: str) -> str:
    """Navigate, then return the first title the page shows, or "" once the load deadline passes."""
    await cdp_call(session.mux, "Page.navigate", {"url": url}, session_id=session.page_session)
    try:
        async with asyncio.timeout(_LOAD_SECONDS):
            while True:
                result = await cdp_call(
                    session.mux,
                    "Runtime.evaluate",
                    {"expression": "document.title", "returnByValue": True},
                    session_id=session.page_session,
                )
                title = str(result["result"].get("value") or "")
                if title:
                    return title
                await asyncio.sleep(_LOAD_POLL_SECONDS)
    except TimeoutError:
        return ""


@pytest.mark.parametrize("engine", ["chrome", "obscura", "fortress"])
async def test_every_engine_reaches_sites_only_through_the_proxy_with_its_credential(
    engine: str,
    counting_proxy: _CountingProxy,
    https_site: tuple[int, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure(monkeypatch, engine)
    monkeypatch.setattr(browser_host_settings, "BROWSER_HOST_TEST_CA_FILE", str(https_site[1]))
    monkeypatch.setattr(
        browser_host_settings,
        "BROWSER_HOST_EGRESS_PROXY",
        SecretStr(f"http://gaia:{_PASSWORD}@127.0.0.1:{counting_proxy.port}"),
    )
    host = BrowserHost(on_fatal=lambda: None)
    await host.start()
    try:
        session = await host.create_context(None)
        plain = await _title_after_loading(session, f"http://{_PLAIN_HOST}/")
        tunneled = await _title_after_loading(session, f"https://{_TUNNELED_HOST}/")
    finally:
        await host.stop()

    assert plain == _PLAIN_TITLE
    assert tunneled == _TUNNELED_TITLE
    assert counting_proxy.requests_to(_PLAIN_HOST)
    assert counting_proxy.requests_to(f"CONNECT {_TUNNELED_HOST}:443")
    assert counting_proxy.refused == []


async def test_each_user_reaches_sites_through_their_own_address_every_time(
    https_site: tuple[int, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure(monkeypatch, "chrome")
    monkeypatch.setattr(browser_host_settings, "BROWSER_HOST_TEST_CA_FILE", str(https_site[1]))
    monkeypatch.setattr(engine_mod, "AD_HOSTS", ("ads.egress.test",))
    proxies = [_CountingProxy(tunnel_port=https_site[0]) for _ in range(2)]
    for proxy in proxies:
        proxy.server = await asyncio.start_server(proxy.serve, "127.0.0.1", 0)
    urls = [f"http://gaia:{_PASSWORD}@127.0.0.1:{proxy.port}" for proxy in proxies]
    monkeypatch.setattr(
        browser_host_settings, "BROWSER_HOST_EGRESS_PROXY", SecretStr(" ".join(urls))
    )
    host = BrowserHost(on_fatal=lambda: None)
    await host.start()
    try:
        # One user for each address: the ports are new every run, so whose is whose is too.
        users = {relay_for(f"user-{n}", host._egress).upstream.port: f"user-{n}" for n in range(64)}
        for proxy in proxies:
            for visit in range(2):
                session = await host.create_context(None, users[proxy.port])
                url = f"https://{_TUNNELED_HOST}/{proxy.port}-{visit}"
                assert await _title_after_loading(session, url) == _TUNNELED_TITLE
                ad = await _title_after_loading(session, "http://ads.egress.test/")
                assert ad != _PLAIN_TITLE
                await host.dispose_context(session.session_id)
    finally:
        await host.stop()
        for proxy in proxies:
            assert proxy.server is not None
            proxy.server.close()

    for proxy in proxies:
        assert proxy.requests_to(f"CONNECT {_TUNNELED_HOST}:443")
        assert proxy.requests_to("ads.egress.test") == []
        assert proxy.refused == []


async def test_a_host_whose_proxy_refuses_its_credential_never_starts(
    counting_proxy: _CountingProxy, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure(monkeypatch, "chrome")
    monkeypatch.setattr(
        browser_host_settings,
        "BROWSER_HOST_EGRESS_PROXY",
        SecretStr(f"http://gaia:wrong@127.0.0.1:{counting_proxy.port}"),
    )
    host = BrowserHost(on_fatal=lambda: None)

    with pytest.raises(EgressProxyError, match="status 407"):
        await host.start()

    assert not host.engine_up


async def test_an_ad_host_reaches_neither_the_proxy_nor_the_network(
    counting_proxy: _CountingProxy, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression: a proxy is handed names unresolved, so refusing to resolve an ad host did not stop it."""
    _configure(monkeypatch, "chrome")
    monkeypatch.setattr(engine_mod, "AD_HOSTS", ("ads.test",))
    monkeypatch.setattr(
        browser_host_settings,
        "BROWSER_HOST_EGRESS_PROXY",
        SecretStr(f"http://gaia:{_PASSWORD}@127.0.0.1:{counting_proxy.port}"),
    )
    host = BrowserHost(on_fatal=lambda: None)
    await host.start()
    try:
        session = await host.create_context(None)
        for url in ("http://ads.test/", "http://cdn.ads.test/"):
            reply = await cdp_call(
                session.mux, "Page.navigate", {"url": url}, session_id=session.page_session
            )
            assert reply["errorText"] == "net::ERR_NAME_NOT_RESOLVED"
        assert await _title_after_loading(session, f"http://{_PLAIN_HOST}/") == _PLAIN_TITLE
    finally:
        await host.stop()

    assert counting_proxy.requests_to("ads.test") == []
