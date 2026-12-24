"""A page that crashes in real Chrome comes back in the same tab, and answers what was asked of it meanwhile."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, Iterator
import http.server
import threading
from typing import ClassVar, override

import pytest

from app.browser_host.cdp_mux import CdpCommandError, cdp_call
from app.browser_host.host import BrowserHost, HostSession
from app.config.browser_host_settings import browser_host_settings
from app.constants.browser import BrowserEngine
from tests.integration.real.browser._stack.stack import required_binary

_ANSWER_SECONDS = 15.0
_POLL_SECONDS = 0.05
_PAGE = (
    b"<!doctype html><title>shop</title><form method=post action=/pay><button>Pay</button></form>"
)


class _Shop(http.server.BaseHTTPRequestHandler):
    payments: ClassVar[list[str]] = []

    def _answer(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(_PAGE)))
        self.end_headers()
        self.wfile.write(_PAGE)

    def do_GET(self) -> None:
        self._answer()

    def do_POST(self) -> None:
        self.payments.append(self.path)
        self._answer()

    @override
    def log_message(self, format: str, *_: object) -> None:
        return


@pytest.fixture
def shop() -> Iterator[str]:
    _Shop.payments.clear()
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Shop)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}/"
    server.shutdown()


@pytest.fixture
async def host(monkeypatch: pytest.MonkeyPatch) -> AsyncGenerator[BrowserHost]:
    monkeypatch.setattr(browser_host_settings, "BROWSER_ENGINE", BrowserEngine.CHROMIUM)
    monkeypatch.setattr(
        browser_host_settings, "CHROMIUM_BIN", required_binary("CHROMIUM_BIN", "google-chrome")
    )
    running = BrowserHost(on_fatal=lambda: None)
    await running.start()
    yield running
    await running.stop()


async def _read(session: HostSession, page: str, expression: str) -> object:
    reply = await cdp_call(
        session.mux,
        "Runtime.evaluate",
        {"expression": expression, "returnByValue": True},
        session_id=page,
        timeout=_ANSWER_SECONDS,
    )
    return reply["result"].get("value")


async def _until_at(session: HostSession, page: str, url: str) -> None:
    seen: object = None
    for _ in range(round(_ANSWER_SECONDS / _POLL_SECONDS)):
        seen = await _read(session, page, "document.readyState + ' ' + location.href")
        if seen == f"complete {url}":
            return
        await asyncio.sleep(_POLL_SECONDS)
    pytest.fail(f"the tab never reached {url}: {seen}")


async def _crash(session: HostSession, page: str) -> None:
    """Crash the page; the command it was running is answered as crashed, not left hanging."""
    with pytest.raises(CdpCommandError, match="Target crashed"):
        await cdp_call(session.mux, "Page.crash", session_id=page, timeout=_ANSWER_SECONDS)


async def _open(session: HostSession, page: str, url: str) -> None:
    await cdp_call(session.mux, "Page.navigate", {"url": url}, session_id=page)
    await _until_at(session, page, url)


async def test_a_crashed_page_comes_back_in_its_tab_and_one_that_keeps_crashing_is_left_blank(
    host: BrowserHost, shop: str
) -> None:
    session, other = await host.create_context(None), await host.create_context(None)
    page = session.page_session
    await cdp_call(
        session.mux,
        "Page.addScriptToEvaluateOnNewDocument",
        {"source": "window.seeded = true"},
        session_id=page,
    )
    await _open(session, page, f"{shop}cart#top")
    await _open(other, other.page_session, shop)
    await _read(other, other.page_session, "window.kept = true")

    await _crash(session, page)
    await _until_at(session, page, f"{shop}cart#top")

    assert await _read(session, page, "seeded") is True
    assert await _read(other, other.page_session, "kept") is True

    await _crash(session, page)
    await _until_at(session, page, "about:blank")
    await _open(session, page, shop)


async def test_a_page_reached_by_paying_comes_back_without_paying_again(
    host: BrowserHost, shop: str
) -> None:
    session = await host.create_context(None)
    page = session.page_session
    await _open(session, page, shop)
    await _read(session, page, "document.querySelector('button').click()")
    await _until_at(session, page, f"{shop}pay")
    assert _Shop.payments == ["/pay"]

    await _crash(session, page)
    await _until_at(session, page, f"{shop}pay")

    assert _Shop.payments == ["/pay"]


async def test_a_tab_the_agent_opened_itself_comes_back_too(host: BrowserHost, shop: str) -> None:
    session = await host.create_context(None)
    opened = await cdp_call(
        session.mux,
        "Target.createTarget",
        {"url": "about:blank", "browserContextId": session.context_id},
    )
    tab = await session.mux.attach(opened["targetId"], lambda _frame: None)
    await _open(session, tab, shop)

    await _crash(session, tab)

    await _until_at(session, tab, shop)
