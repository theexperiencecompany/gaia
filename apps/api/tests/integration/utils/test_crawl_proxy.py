"""CrawlEgressProxy validates every destination hop before connecting."""

from __future__ import annotations

import asyncio
from typing import Any
from urllib.parse import urlsplit

import pytest

from app.utils import crawl_proxy
from app.utils.crawl_proxy import CrawlEgressProxy


async def _start_origin() -> tuple[asyncio.Server, int, list[str]]:
    seen: list[str] = []

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        head = await reader.readuntil(b"\r\n\r\n")
        target = head.split(b" ", 2)[1].decode()
        path = urlsplit(target).path
        seen.append(path)
        port = writer.get_extra_info("sockname")[1]
        if path == "/redirect-private":
            response = (
                b"HTTP/1.1 302 Found\r\n"
                b"Location: http://private.test:" + str(port).encode() + b"/secret\r\n"
                b"Content-Length: 0\r\nConnection: close\r\n\r\n"
            )
        elif path == "/redirect-public":
            response = (
                b"HTTP/1.1 302 Found\r\n"
                b"Location: http://other-public.test:" + str(port).encode() + b"/ok\r\n"
                b"Content-Length: 0\r\nConnection: close\r\n\r\n"
            )
        elif path == "/secret":
            response = b"HTTP/1.1 200 OK\r\nContent-Length: 6\r\nConnection: close\r\n\r\nsecret"
        else:
            response = b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok"
        writer.write(response)
        await writer.drain()
        writer.close()
        await writer.wait_closed()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    return server, port, seen


async def _proxy_request(proxy: CrawlEgressProxy, url: str) -> bytes:
    parsed = urlsplit(proxy.url)
    assert parsed.hostname and parsed.port
    reader, writer = await asyncio.open_connection(parsed.hostname, parsed.port)
    request = f"GET {url} HTTP/1.1\r\nHost: {urlsplit(url).netloc}\r\nConnection: close\r\n\r\n"
    writer.write(request.encode())
    await writer.drain()
    data = await reader.read()
    writer.close()
    await writer.wait_closed()
    return data


@pytest.mark.asyncio
async def test_redirect_to_private_host_is_blocked_before_connecting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    origin, port, seen = await _start_origin()
    proxy = await CrawlEgressProxy.open()

    async def fake_resolve(host: str, _port: int) -> list[str]:
        if host == "private.test":
            raise ValueError("refusing to connect to non-public address")
        return ["127.0.0.1"]

    monkeypatch.setattr(crawl_proxy, "resolve_public_addresses", fake_resolve)
    try:
        first = await _proxy_request(proxy, f"http://public.test:{port}/redirect-private")
        assert first.startswith(b"HTTP/1.1 302")
        blocked = await _proxy_request(proxy, f"http://private.test:{port}/secret")
        assert blocked.startswith(b"HTTP/1.1 403")
        assert "/secret" not in seen
    finally:
        proxy.close()
        origin.close()
        await origin.wait_closed()


@pytest.mark.asyncio
async def test_redirect_to_public_host_succeeds(monkeypatch: pytest.MonkeyPatch) -> None:
    origin, port, seen = await _start_origin()
    proxy = await CrawlEgressProxy.open()

    async def fake_resolve(_host: str, _port: int) -> list[str]:
        return ["127.0.0.1"]

    monkeypatch.setattr(crawl_proxy, "resolve_public_addresses", fake_resolve)
    try:
        first = await _proxy_request(proxy, f"http://public.test:{port}/redirect-public")
        assert first.startswith(b"HTTP/1.1 302")
        final = await _proxy_request(proxy, f"http://other-public.test:{port}/ok")
        assert final.startswith(b"HTTP/1.1 200")
        assert final.endswith(b"\r\n\r\nok")
        assert seen == ["/redirect-public", "/ok"]
    finally:
        proxy.close()
        origin.close()
        await origin.wait_closed()


async def _open_proxy_tunnel(
    proxy: CrawlEgressProxy, authority: str
) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    parsed = urlsplit(proxy.url)
    assert parsed.hostname and parsed.port
    reader, writer = await asyncio.open_connection(parsed.hostname, parsed.port)
    writer.write(f"CONNECT {authority} HTTP/1.1\r\nHost: {authority}\r\n\r\n".encode())
    await writer.drain()
    return reader, writer


@pytest.mark.asyncio
async def test_connect_tunnel_sends_the_established_response_only_to_the_client(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    origin_seen: list[bytes] = []

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        origin_seen.append(await reader.readexactly(5))
        writer.write(b"pong")
        await writer.drain()
        writer.close()
        await writer.wait_closed()

    origin = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = origin.sockets[0].getsockname()[1]
    proxy = await CrawlEgressProxy.open()

    async def fake_resolve(_host: str, _port: int) -> list[str]:
        return ["127.0.0.1"]

    monkeypatch.setattr(crawl_proxy, "resolve_public_addresses", fake_resolve)
    try:
        reader, writer = await _open_proxy_tunnel(proxy, f"public.test:{port}")
        assert await reader.readuntil(b"\r\n\r\n") == b"HTTP/1.1 200 Connection Established\r\n\r\n"
        writer.write(b"hello")
        await writer.drain()
        assert await reader.readexactly(4) == b"pong"
        writer.close()
        await writer.wait_closed()
        assert origin_seen == [b"hello"]
    finally:
        proxy.close()
        origin.close()
        await origin.wait_closed()


@pytest.mark.asyncio
async def test_plain_http_tries_each_validated_address_before_failing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    origin, port, seen = await _start_origin()
    proxy = await CrawlEgressProxy.open()
    proxy_port = urlsplit(proxy.url).port
    attempts: list[str] = []

    async def fake_resolve(_host: str, _port: int) -> list[str]:
        return ["127.0.0.2", "127.0.0.1"]

    real_open = asyncio.open_connection

    async def fail_first(
        address: str, target_port: int, **kwargs: Any
    ) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        if target_port == proxy_port:
            return await real_open(address, target_port, **kwargs)
        attempts.append(address)
        if address == "127.0.0.2":
            raise ConnectionRefusedError("first address refused")
        return await real_open(address, target_port, **kwargs)

    monkeypatch.setattr(crawl_proxy, "resolve_public_addresses", fake_resolve)
    monkeypatch.setattr("app.utils.crawl_proxy.asyncio.open_connection", fail_first)
    try:
        response = await _proxy_request(proxy, f"http://public.test:{port}/ok")
        assert response.startswith(b"HTTP/1.1 200")
        assert attempts == ["127.0.0.2", "127.0.0.1"]
        assert seen == ["/ok"]
    finally:
        proxy.close()
        origin.close()
        await origin.wait_closed()


@pytest.mark.asyncio
async def test_open_binds_loopback_and_close_marks_the_proxy_closed() -> None:
    proxy = await CrawlEgressProxy.open()
    try:
        assert proxy.url.startswith("http://127.0.0.1:")
        assert proxy._server.sockets[0].getsockname()[0] == "127.0.0.1"
    finally:
        proxy.close()
    assert proxy._closed is True
