"""Hermetic parser and relay-policy tests for the crawl egress proxy."""

from __future__ import annotations

import asyncio
from typing import Any, cast
from unittest.mock import MagicMock

import pytest

from app.utils import crawl_proxy
from app.utils.crawl_proxy import (
    _BAD_GATEWAY,
    _BAD_REQUEST,
    _FORBIDDEN,
    _HEAD_END,
    _HEAD_LIMIT_BYTES,
    _PIPE_CHUNK_BYTES,
    _TUNNEL_ESTABLISHED,
    CrawlEgressProxy,
    _origin_head,
    _parse_authority,
    _pipe,
    _relay_both_ways,
    _request_target,
)


def test_parse_authority_accepts_default_and_explicit_ports() -> None:
    assert _parse_authority("example.com", 80) == ("example.com", 80)
    assert _parse_authority("example.com:1", 80) == ("example.com", 1)
    assert _parse_authority("example.com:65535", 80) == ("example.com", 65535)


@pytest.mark.parametrize(
    "authority",
    ["", ":80", "example.com:0", "example.com:65536", "example.com:-1", "[bad"],
)
def test_parse_authority_rejects_invalid_hosts_and_ports(authority: str) -> None:
    assert _parse_authority(authority, 80) is None


def test_request_target_parses_http_and_connect() -> None:
    assert _request_target(b"GET http://example.com HTTP/1.1") == (
        b"GET",
        "example.com",
        80,
        b"/",
        [],
    )
    assert _request_target(b"GET http://example.com/search?q=1 HTTP/1.1") == (
        b"GET",
        "example.com",
        80,
        b"/search?q=1",
        [],
    )
    assert _request_target(b"CONNECT example.com HTTP/1.1") == (
        b"CONNECT",
        "example.com",
        443,
        b"",
        [],
    )
    assert _request_target(b"CONNECT example.com:8443 HTTP/1.1") == (
        b"CONNECT",
        "example.com",
        8443,
        b"",
        [],
    )
    assert _request_target(b"GET http://example.com:1/ HTTP/1.1") == (
        b"GET",
        "example.com",
        1,
        b"/",
        [],
    )
    assert _request_target(b"CONNECT example.com:1 HTTP/1.1") == (
        b"CONNECT",
        "example.com",
        1,
        b"",
        [],
    )


@pytest.mark.parametrize(
    "first_line",
    [
        b"GET /",
        b"GET  / HTTP/1.1",
        b"GET  http://example.com/ HTTP/1.1",
        b"GET\t/\tHTTP/1.1",
        b"GET http://example.com/ FTP/1.1",
        b"GET /path HTTP/1.1",
        b"GET https://example.com/ HTTP/1.1",
        b"GET http:///path HTTP/1.1",
        b"GET http://example.com:0/ HTTP/1.1",
        b"GET http://example.com:99999/ HTTP/1.1",
        b"CONNECT example.com\xff HTTP/1.1",
        b"CONNECT example.com:0 HTTP/1.1",
    ],
)
def test_request_target_rejects_malformed_requests(first_line: bytes) -> None:
    assert _request_target(first_line) is None


def test_origin_head_filters_hop_headers_case_insensitively() -> None:
    fields = [
        b"Host: example.com",
        b"pRoXy-Connection: keep-alive",
        b"CONNECTION: keep-alive",
        b"Keep-Alive: timeout=5",
        b"X-Test: yes",
    ]
    head = _origin_head(b"GET http://example.com/a?b=1 HTTP/1.1", fields, b"/a?b=1")
    assert head == (
        b"GET /a?b=1 HTTP/1.1\r\nHost: example.com\r\nX-Test: yes\r\nConnection: close\r\n\r\n"
    )


def test_origin_head_keeps_an_existing_host_header_in_any_case() -> None:
    head = _origin_head(
        b"GET http://example.com/path HTTP/1.1", [b"hOsT: custom.example"], b"/path"
    )
    assert head is not None
    assert head.lower().count(b"host:") == 1
    assert b"hOsT: custom.example" in head


def test_origin_head_adds_host_from_an_absolute_target_when_missing() -> None:
    head = _origin_head(b"GET http://example.com/path HTTP/1.1", [b"X: 1"], b"/path")
    assert head == (b"GET /path HTTP/1.1\r\nX: 1\r\nHost: example.com\r\nConnection: close\r\n\r\n")


def test_origin_head_rejects_malformed_request_lines() -> None:
    assert _origin_head(b"GET /path", [], b"/path") is None
    assert _origin_head(b"GET  http://example.com/path HTTP/1.1", [], b"/path") is None


class _FakeReader:
    def __init__(
        self,
        head: bytes = b"",
        *,
        error: BaseException | None = None,
        block: bool = False,
    ) -> None:
        self.head = head
        self.error = error
        self.block = block

    async def readuntil(self, separator: bytes = b"\n") -> bytes:
        if separator != _HEAD_END:
            raise ValueError("unexpected separator")
        if self.error is not None:
            raise self.error
        if self.block:
            await asyncio.Event().wait()
        return self.head

    async def read(self, n: int = -1) -> bytes:
        del n
        return b""


class _FakeWriter:
    def __init__(self) -> None:
        self.written = bytearray()
        self.closed = False

    def write(self, data: bytes) -> None:
        if not isinstance(data, (bytes, bytearray, memoryview)):
            raise TypeError("write expects bytes")
        self.written.extend(data)

    async def drain(self) -> None:
        return None

    def close(self) -> None:
        self.closed = True

    async def wait_closed(self) -> None:
        return None


def _reader(data: bytes = b"", **kwargs: Any) -> asyncio.StreamReader:
    return cast(asyncio.StreamReader, _FakeReader(data, **kwargs))


def _writer() -> asyncio.StreamWriter:
    return cast(asyncio.StreamWriter, _FakeWriter())


def _fake_writer(writer: asyncio.StreamWriter) -> _FakeWriter:
    return cast(_FakeWriter, writer)


async def test_relay_closes_the_client_on_a_malformed_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    proxy = CrawlEgressProxy()
    client = _writer()
    await proxy._relay(_reader(b"BROKEN\r\n\r\n"), client)
    assert bytes(_fake_writer(client).written) == _BAD_REQUEST
    assert _fake_writer(client).closed is True


async def test_relay_closes_the_client_when_the_head_times_out(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(crawl_proxy, "_HEAD_TIMEOUT_SECONDS", 0.01)
    proxy = CrawlEgressProxy()
    client = _writer()
    await asyncio.wait_for(
        proxy._relay(_reader(block=True), client),
        timeout=1.0,
    )
    assert _fake_writer(client).closed is True


async def test_relay_returns_forbidden_when_destination_resolution_is_blocked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def blocked(host: str, port: int) -> list[str]:
        assert (host, port) == ("private.test", 80)
        raise ValueError("non-public address")

    monkeypatch.setattr(crawl_proxy, "resolve_public_addresses", blocked)
    monkeypatch.setattr("app.utils.crawl_proxy.asyncio.open_connection", MagicMock())
    proxy = CrawlEgressProxy()
    client = _writer()
    await proxy._relay(
        _reader(b"GET http://private.test/secret HTTP/1.1\r\nHost: private.test\r\n\r\n"),
        client,
    )
    assert bytes(_fake_writer(client).written) == _FORBIDDEN
    assert _fake_writer(client).closed is True


async def test_relay_tries_each_address_and_logs_the_last_connect_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def resolve(_host: str, _port: int) -> list[str]:
        return ["127.0.0.1", "127.0.0.2"]

    attempts: list[tuple[str, int, int]] = []

    async def failing_open(address: str, port: int, *, limit: int) -> tuple[Any, Any]:
        attempts.append((address, port, limit))
        raise ConnectionRefusedError("refused")

    log = MagicMock()
    monkeypatch.setattr(crawl_proxy, "resolve_public_addresses", resolve)
    monkeypatch.setattr("app.utils.crawl_proxy.asyncio.open_connection", failing_open)
    monkeypatch.setattr(crawl_proxy, "log", log)
    proxy = CrawlEgressProxy()
    client = _writer()
    await proxy._relay(
        _reader(b"GET http://public.test/ok HTTP/1.1\r\nHost: public.test\r\n\r\n"),
        client,
    )
    assert bytes(_fake_writer(client).written) == _BAD_GATEWAY
    assert _fake_writer(client).closed is True
    assert attempts == [
        ("127.0.0.1", 80, _HEAD_LIMIT_BYTES),
        ("127.0.0.2", 80, _HEAD_LIMIT_BYTES),
    ]
    assert log.warning.call_args.kwargs["error_type"] == "ConnectionRefusedError"


async def test_relay_sends_connect_established_only_to_the_client_and_tunnels(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    opened: list[tuple[str, int, int]] = []
    upstream = _writer()

    async def resolve(_host: str, _port: int) -> list[str]:
        return ["127.0.0.1"]

    async def open_connection(address: str, port: int, *, limit: int) -> tuple[Any, Any]:
        opened.append((address, port, limit))
        return _reader(), upstream

    monkeypatch.setattr(crawl_proxy, "resolve_public_addresses", resolve)
    monkeypatch.setattr("app.utils.crawl_proxy.asyncio.open_connection", open_connection)
    proxy = CrawlEgressProxy()
    client = _writer()
    await proxy._relay(
        _reader(b"CONNECT public.test HTTP/1.1\r\nHost: public.test\r\n\r\n"),
        client,
    )
    assert bytes(_fake_writer(client).written) == _TUNNEL_ESTABLISHED
    assert bytes(_fake_writer(upstream).written) == b""
    assert opened == [("127.0.0.1", 443, _HEAD_LIMIT_BYTES)]
    assert _fake_writer(client).closed is True
    assert _fake_writer(upstream).closed is True


async def test_relay_rewrites_a_plain_http_request_for_the_origin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    upstream = _writer()

    async def resolve(_host: str, _port: int) -> list[str]:
        return ["127.0.0.1"]

    async def open_connection(address: str, port: int, *, limit: int) -> tuple[Any, Any]:
        del address, port, limit
        return _reader(), upstream

    monkeypatch.setattr(crawl_proxy, "resolve_public_addresses", resolve)
    monkeypatch.setattr("app.utils.crawl_proxy.asyncio.open_connection", open_connection)
    proxy = CrawlEgressProxy()
    client = _writer()
    await proxy._relay(
        _reader(
            b"GET http://public.test/a?b=1 HTTP/1.1\r\nHost: public.test\r\n"
            b"Proxy-Connection: keep-alive\r\nX-Test: yes\r\n\r\n"
        ),
        client,
    )
    expected_origin = (
        b"GET /a?b=1 HTTP/1.1\r\nHost: public.test\r\nX-Test: yes\r\nConnection: close\r\n\r\n"
    )
    assert bytes(_fake_writer(upstream).written) == expected_origin


async def test_relay_closes_both_ends_when_the_origin_request_cannot_be_built(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    upstream = _writer()

    async def resolve(_host: str, _port: int) -> list[str]:
        return ["127.0.0.1"]

    async def open_connection(address: str, port: int, *, limit: int) -> tuple[Any, Any]:
        del address, port, limit
        return _reader(), upstream

    monkeypatch.setattr(crawl_proxy, "resolve_public_addresses", resolve)
    monkeypatch.setattr("app.utils.crawl_proxy.asyncio.open_connection", open_connection)
    monkeypatch.setattr(crawl_proxy, "_origin_head", lambda *_args: None)
    proxy = CrawlEgressProxy()
    client = _writer()
    await proxy._relay(
        _reader(b"GET http://public.test/ok HTTP/1.1\r\nHost: public.test\r\n\r\n"),
        client,
    )
    assert bytes(_fake_writer(client).written) == _BAD_REQUEST
    assert _fake_writer(client).closed is True
    assert _fake_writer(upstream).closed is True


async def test_relay_both_ways_closes_both_writers() -> None:
    client = _writer()
    upstream = _writer()
    await _relay_both_ways(_reader(), client, _reader(), upstream)
    assert _fake_writer(client).closed is True
    assert _fake_writer(upstream).closed is True


async def test_relay_returns_bad_gateway_when_no_addresses_resolve(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def resolve(_host: str, _port: int) -> list[str]:
        return []

    log = MagicMock()
    monkeypatch.setattr(crawl_proxy, "resolve_public_addresses", resolve)
    monkeypatch.setattr("app.utils.crawl_proxy.asyncio.open_connection", MagicMock())
    monkeypatch.setattr(crawl_proxy, "log", log)
    proxy = CrawlEgressProxy()
    client = _writer()
    await proxy._relay(
        _reader(b"GET http://public.test/ok HTTP/1.1\r\nHost: public.test\r\n\r\n"),
        client,
    )
    assert bytes(_fake_writer(client).written) == _BAD_GATEWAY
    assert log.warning.call_args.kwargs["error_type"] == "NoneType"


async def test_pipe_reads_fixed_chunks_and_writes_them() -> None:
    class _ChunkReader:
        def __init__(self, chunks: list[bytes]) -> None:
            self.chunks = chunks
            self.sizes: list[int] = []

        async def read(self, n: int = -1) -> bytes:
            self.sizes.append(n)
            return self.chunks.pop(0) if self.chunks else b""

    reader = _ChunkReader([b"hello", b"world"])
    writer = _writer()
    await _pipe(
        cast(asyncio.StreamReader, reader),
        writer,
    )
    assert bytes(_fake_writer(writer).written) == b"helloworld"
    assert reader.sizes == [_PIPE_CHUNK_BYTES, _PIPE_CHUNK_BYTES, _PIPE_CHUNK_BYTES]


async def test_relay_both_ways_pipes_initial_chunks_both_directions() -> None:
    class _ChunkReader:
        def __init__(self, chunks: list[bytes]) -> None:
            self.chunks = chunks

        async def read(self, n: int = -1) -> bytes:
            del n
            return self.chunks.pop(0) if self.chunks else b""

    client_reader = cast(asyncio.StreamReader, _ChunkReader([b"to-upstream"]))
    upstream_reader = cast(asyncio.StreamReader, _ChunkReader([b"to-client"]))
    client = _writer()
    upstream = _writer()
    await _relay_both_ways(client_reader, client, upstream_reader, upstream)
    assert bytes(_fake_writer(upstream).written) == b"to-upstream"
    assert bytes(_fake_writer(client).written) == b"to-client"


async def test_relay_both_ways_returns_when_one_direction_finishes() -> None:
    class _BlockingReader:
        async def read(self, n: int = -1) -> bytes:
            del n
            await asyncio.Event().wait()
            return b""

    client = _writer()
    upstream = _writer()
    await asyncio.wait_for(
        _relay_both_ways(
            cast(asyncio.StreamReader, _BlockingReader()),
            client,
            _reader(),
            upstream,
        ),
        timeout=1.0,
    )
    assert _fake_writer(client).closed is True
    assert _fake_writer(upstream).closed is True


async def test_crawl_egress_proxy_url_shares_one_proxy_and_reopens_after_close(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _FakeProxy:
        def __init__(self) -> None:
            self._closed = False
            self.url = "http://127.0.0.1:1234"

    opened: list[_FakeProxy] = []

    async def fake_open() -> object:
        proxy = _FakeProxy()
        opened.append(proxy)
        return proxy

    loop = asyncio.get_running_loop()
    crawl_proxy._proxies.pop(loop, None)
    crawl_proxy._locks.pop(loop, None)
    monkeypatch.setattr(crawl_proxy.CrawlEgressProxy, "open", fake_open)
    try:
        first = await crawl_proxy.crawl_egress_proxy_url()
        second = await crawl_proxy.crawl_egress_proxy_url()
        assert first == second == "http://127.0.0.1:1234"
        assert len(opened) == 1

        opened[0]._closed = True
        assert await crawl_proxy.crawl_egress_proxy_url() == "http://127.0.0.1:1234"
        assert len(opened) == 2
    finally:
        crawl_proxy._proxies.pop(loop, None)
        crawl_proxy._locks.pop(loop, None)


async def test_relay_times_out_a_stalled_address_before_trying_the_next(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    opened: list[str] = []
    upstream = _writer()

    async def resolve(_host: str, _port: int) -> list[str]:
        return ["127.0.0.1", "127.0.0.2"]

    async def stall_then_succeed(address: str, port: int, *, limit: int) -> tuple[Any, Any]:
        del port, limit
        opened.append(address)
        if address == "127.0.0.1":
            await asyncio.Event().wait()
        return _reader(), upstream

    monkeypatch.setattr(crawl_proxy, "_CONNECT_ATTEMPT_TIMEOUT_SECONDS", 0.01)
    monkeypatch.setattr(crawl_proxy, "_CONNECT_BUDGET_SECONDS", 1.0)
    monkeypatch.setattr(crawl_proxy, "resolve_public_addresses", resolve)
    monkeypatch.setattr("app.utils.crawl_proxy.asyncio.open_connection", stall_then_succeed)
    proxy = CrawlEgressProxy()
    client = _writer()
    await asyncio.wait_for(
        proxy._relay(
            _reader(b"CONNECT public.test HTTP/1.1\r\nHost: public.test\r\n\r\n"),
            client,
        ),
        timeout=1.0,
    )
    assert opened == ["127.0.0.1", "127.0.0.2"]
    assert bytes(_fake_writer(client).written) == _TUNNEL_ESTABLISHED


async def test_relay_bounds_the_total_connect_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    opened: list[str] = []

    async def resolve(_host: str, _port: int) -> list[str]:
        return ["127.0.0.1", "127.0.0.2", "127.0.0.3"]

    async def always_stall(address: str, port: int, *, limit: int) -> tuple[Any, Any]:
        del port, limit
        opened.append(address)
        await asyncio.Event().wait()
        raise AssertionError("stalled connection unexpectedly finished")

    log = MagicMock()
    monkeypatch.setattr(crawl_proxy, "_CONNECT_ATTEMPT_TIMEOUT_SECONDS", 1.0)
    monkeypatch.setattr(crawl_proxy, "_CONNECT_BUDGET_SECONDS", 0.02)
    monkeypatch.setattr(crawl_proxy, "resolve_public_addresses", resolve)
    monkeypatch.setattr("app.utils.crawl_proxy.asyncio.open_connection", always_stall)
    monkeypatch.setattr(crawl_proxy, "log", log)
    proxy = CrawlEgressProxy()
    client = _writer()
    await asyncio.wait_for(
        proxy._relay(
            _reader(b"GET http://public.test/ok HTTP/1.1\r\nHost: public.test\r\n\r\n"),
            client,
        ),
        timeout=1.0,
    )
    assert opened == ["127.0.0.1"]
    assert bytes(_fake_writer(client).written) == _BAD_GATEWAY
    assert log.warning.call_args.kwargs["error_type"] == "TimeoutError"


async def test_relay_stops_when_the_connect_budget_is_exactly_exhausted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    attempts: list[str] = []

    async def resolve(_host: str, _port: int) -> list[str]:
        return ["127.0.0.1", "127.0.0.2"]

    async def first_refuses_second_would_succeed(
        address: str, port: int, *, limit: int
    ) -> tuple[Any, Any]:
        del port, limit
        attempts.append(address)
        if address == "127.0.0.1":
            raise ConnectionRefusedError("refused")
        return _reader(), _writer()

    times = iter([0.0, 0.0, 1.0])
    monkeypatch.setattr(crawl_proxy, "_now", lambda: next(times))
    monkeypatch.setattr(crawl_proxy, "_CONNECT_ATTEMPT_TIMEOUT_SECONDS", 1.0)
    monkeypatch.setattr(crawl_proxy, "_CONNECT_BUDGET_SECONDS", 1.0)
    monkeypatch.setattr(crawl_proxy, "resolve_public_addresses", resolve)
    monkeypatch.setattr(
        "app.utils.crawl_proxy.asyncio.open_connection",
        first_refuses_second_would_succeed,
    )
    proxy = CrawlEgressProxy()
    client = _writer()
    await proxy._relay(
        _reader(b"GET http://public.test/ok HTTP/1.1\r\nHost: public.test\r\n\r\n"),
        client,
    )
    assert attempts == ["127.0.0.1"]
    assert bytes(_fake_writer(client).written) == _BAD_GATEWAY
