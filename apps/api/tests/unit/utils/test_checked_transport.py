"""A name may resolve to a public address when checked and a private one when dialed (DNS rebinding)."""

from collections.abc import Awaitable, Callable, Generator, Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
import socket
import threading
from unittest.mock import AsyncMock, call, patch

import httpcore
import httpx
import pytest

from app.utils.internet_utils import scrape_url_metadata
from app.utils.url_download import DownloadError, download_public_url
from app.utils.url_safety import _CheckedBackend, checked_transport, endpoint_http_client
from app.utils.webpage_fetch import FetchError, HttpxFetcher

PUBLIC, LOOPBACK = "93.184.216.34", "127.0.0.1"
_SECRET_PAGE = (
    b"<html><head><title>internal secret</title></head><body>internal secret</body></html>"
)


@contextmanager
def _dns(*answers: str | OSError | None) -> Generator[None]:
    """Give each lookup the next answer, then the last one again; None is an empty answer."""
    remaining = list(answers)

    def getaddrinfo(host: str, port: int, *_: object, **__: object) -> list[object]:
        answer = remaining.pop(0) if len(remaining) > 1 else remaining[0]
        if isinstance(answer, OSError):
            raise answer
        if answer is None:
            return []
        family = socket.AF_INET6 if ":" in answer else socket.AF_INET
        return [(family, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", (answer, port))]

    with patch("socket.getaddrinfo", getaddrinfo):
        yield


@pytest.fixture
def internal() -> Iterator[tuple[str, list[str]]]:
    """Run a service on loopback; yield a URL naming it and the Host of each request it received."""
    hosts: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            hosts.append(self.headers["Host"])
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(_SECRET_PAGE)

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002 -- the base class names it
            """Keep the test output clean."""

    server = HTTPServer((LOOPBACK, 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://rebind.example:{server.server_port}/", hosts
    server.shutdown()
    server.server_close()


async def _endpoint(url: str) -> object:
    async with endpoint_http_client(allow_private=False) as client:
        return await client.get(url)


@pytest.mark.parametrize(
    ("fetch", "refusal"),
    [
        (download_public_url, DownloadError),
        (HttpxFetcher().fetch, FetchError),
        (_endpoint, ValueError),
    ],
    ids=["download", "webpage", "endpoint"],
)
async def test_a_name_that_turns_private_after_the_check_is_never_dialed(
    fetch: Callable[[str], Awaitable[object]],
    refusal: type[Exception],
    internal: tuple[str, list[str]],
) -> None:
    url, hosts = internal
    with _dns(PUBLIC, LOOPBACK):
        with pytest.raises(refusal, match="non-public address"):
            await fetch(url)
    assert hosts == []


async def test_a_link_preview_of_a_rebinding_name_shows_nothing_internal(
    internal: tuple[str, list[str]],
) -> None:
    url, hosts = internal
    with _dns(LOOPBACK):
        preview = await scrape_url_metadata(url)
    assert (preview.title, hosts) == (None, [])


async def test_the_checked_address_is_dialed_under_the_urls_own_name(
    internal: tuple[str, list[str]],
) -> None:
    url, hosts = internal
    with _dns(LOOPBACK):
        async with httpx.AsyncClient(transport=checked_transport(allow_private=True)) as client:
            response = await client.get(url)
    assert response.content == _SECRET_PAGE
    assert hosts == [httpx.URL(url).netloc.decode()]


async def test_the_next_address_is_tried_when_the_first_does_not_answer(
    internal: tuple[str, list[str]],
) -> None:
    url, hosts = internal
    # Nothing listens on ::1 at this port.
    with patch("app.utils.url_safety._resolve", return_value=["::1", LOOPBACK]):
        async with httpx.AsyncClient(transport=checked_transport(allow_private=True)) as client:
            await client.get(url)
    assert len(hosts) == 1


@pytest.mark.parametrize(
    "answer", [socket.gaierror("nxdomain"), None], ids=["no such name", "empty"]
)
async def test_a_name_that_does_not_resolve_is_a_connection_failure(
    answer: OSError | None,
) -> None:
    with _dns(answer):
        async with httpx.AsyncClient(transport=checked_transport()) as client:
            with pytest.raises(httpx.ConnectError, match="DNS resolution"):
                await client.get("http://gone.example/")


async def test_an_endpoint_client_allowed_on_the_lan_dials_it(
    internal: tuple[str, list[str]],
) -> None:
    url, hosts = internal
    with _dns(LOOPBACK):
        async with endpoint_http_client(allow_private=True) as client:
            await client.get(url)
    assert len(hosts) == 1


async def test_the_callers_timeout_and_socket_options_reach_the_connector() -> None:
    sockets = AsyncMock(spec=httpcore.AsyncNetworkBackend)
    backend = _CheckedBackend(sockets, allow_private=False)
    options = [(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)]
    with patch("app.utils.url_safety._resolve", return_value=[PUBLIC]) as resolve:
        await backend.connect_tcp("site.example", 8443, 2.5, "0.0.0.0", options)  # noqa: S104 -- passed through, never bound
    assert resolve.call_args == call("site.example", 8443)
    sockets.connect_tcp.assert_awaited_once_with(PUBLIC, 8443, 2.5, "0.0.0.0", options)  # noqa: S104 -- as above


async def test_the_last_connection_failure_is_the_one_reported() -> None:
    sockets = AsyncMock(spec=httpcore.AsyncNetworkBackend)
    sockets.connect_tcp.side_effect = [
        httpcore.ConnectError("first"),
        httpcore.ConnectError("last"),
    ]
    with patch("app.utils.url_safety._resolve", return_value=[PUBLIC, "93.184.216.35"]):
        with pytest.raises(httpcore.ConnectError, match="last"):
            await _CheckedBackend(sockets, allow_private=False).connect_tcp("site.example", 443)
