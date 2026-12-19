"""Loopback egress proxy for crawl4ai: every browser connection is validated against the SSRF policy."""

from __future__ import annotations

import asyncio
from urllib.parse import urlsplit
import weakref

from app.constants.log_tags import LogTag
from app.utils.url_safety import resolve_public_addresses
from shared.py.wide_events import log

_LOOPBACK = "127.0.0.1"
_CRLF = b"\r\n"
_HEAD_END = _CRLF * 2
_HEAD_LIMIT_BYTES = 256 * 1024
_HEAD_TIMEOUT_SECONDS = 30.0
_CONNECT_ATTEMPT_TIMEOUT_SECONDS = 5.0
_CONNECT_BUDGET_SECONDS = 15.0
_PIPE_CHUNK_BYTES = 64 * 1024
_CONNECT = b"CONNECT"
_HTTP = b"http://"
_BAD_REQUEST = b"HTTP/1.1 400 Bad Request\r\nConnection: close\r\n\r\n"
_FORBIDDEN = b"HTTP/1.1 403 Forbidden\r\nConnection: close\r\n\r\n"
_BAD_GATEWAY = b"HTTP/1.1 502 Bad Gateway\r\nConnection: close\r\n\r\n"
_TUNNEL_ESTABLISHED = b"HTTP/1.1 200 Connection Established\r\n\r\n"
_CLOSE = b"Connection: close"


def _now() -> float:
    return asyncio.get_running_loop().time()


def _parse_authority(authority: str, default_port: int) -> tuple[str, int] | None:
    try:
        parts = urlsplit(f"//{authority}")
        host = parts.hostname
        raw_port = parts.port
    except ValueError:
        return None
    port = default_port if raw_port is None else raw_port
    if not host or port <= 0:
        return None
    return host, port


def _connect_target(
    method: bytes, target: bytes
) -> tuple[bytes, str, int, bytes, list[bytes]] | None:
    try:
        decoded = target.decode("ascii")  # pragma: no mutate — codec alias
    except UnicodeDecodeError:
        return None
    authority = _parse_authority(decoded, 443)
    if authority is None:
        return None
    host, port = authority
    return method, host, port, b"", []


def _http_target(method: bytes, target: bytes) -> tuple[bytes, str, int, bytes, list[bytes]] | None:
    if not target.startswith(_HTTP):
        return None
    try:
        parsed = urlsplit(target.decode("ascii"))  # pragma: no mutate — codec alias
        raw_port = parsed.port
    except (UnicodeDecodeError, ValueError):
        return None
    port = 80 if raw_port is None else raw_port
    if parsed.scheme != "http" or not parsed.hostname or port <= 0:
        return None
    path = parsed.path or "/"
    if parsed.query:
        path = f"{path}?{parsed.query}"
    return method, parsed.hostname, port, path.encode(), []


def _request_target(first_line: bytes) -> tuple[bytes, str, int, bytes, list[bytes]] | None:
    parts = first_line.split(b" ")
    if len(parts) != 3 or not parts[2].startswith(b"HTTP/1."):
        return None
    method, target, _version = parts
    if method == _CONNECT:
        return _connect_target(method, target)
    return _http_target(method, target)


def _origin_head(first_line: bytes, fields: list[bytes], path: bytes) -> bytes | None:
    parts = first_line.split(b" ")
    if len(parts) != 3:
        return None
    filtered = [
        field
        for field in fields
        if not field.lower().startswith((b"proxy-", b"connection:", b"keep-alive:"))
    ]
    if not any(field.lower().startswith(b"host:") for field in filtered):
        target = parts[1].decode()
        host = urlsplit(target).netloc
        if host:
            filtered.append(f"Host: {host}".encode())
    filtered.append(_CLOSE)
    return _CRLF.join([parts[0] + b" " + path + b" " + parts[2], *filtered]) + _HEAD_END


async def _pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        while chunk := await reader.read(_PIPE_CHUNK_BYTES):
            writer.write(chunk)
            await writer.drain()
    except ConnectionError:
        return


async def _close(writer: asyncio.StreamWriter) -> None:
    writer.close()
    try:
        await writer.wait_closed()
    except ConnectionError:
        return


async def _relay_both_ways(
    client_reader: asyncio.StreamReader,
    client_writer: asyncio.StreamWriter,
    upstream_reader: asyncio.StreamReader,
    upstream_writer: asyncio.StreamWriter,
) -> None:
    first = asyncio.create_task(_pipe(client_reader, upstream_writer))
    second = asyncio.create_task(_pipe(upstream_reader, client_writer))
    try:
        done, pending = await asyncio.wait({first, second}, return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
        for task in done:
            task.result()
    finally:
        await _close(upstream_writer)
        await _close(client_writer)


class CrawlEgressProxy:
    """Loopback HTTP proxy that validates each destination before dialing a pinned public address."""

    _server: asyncio.Server
    _port: int
    _closed: bool = False

    @classmethod
    async def open(cls) -> CrawlEgressProxy:
        proxy = cls()
        proxy._server = await asyncio.start_server(
            proxy._relay, _LOOPBACK, 0, limit=_HEAD_LIMIT_BYTES
        )
        proxy._port = proxy._server.sockets[0].getsockname()[1]
        return proxy

    @property
    def url(self) -> str:
        return f"http://{_LOOPBACK}:{self._port}"  # NOSONAR python:S5332 — loopback-only proxy for Chromium

    def close(self) -> None:
        self._closed = True
        self._server.close()

    async def _relay(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            async with asyncio.timeout(_HEAD_TIMEOUT_SECONDS):
                head = await reader.readuntil(_HEAD_END)
        except (
            asyncio.IncompleteReadError,
            asyncio.LimitOverrunError,
            TimeoutError,
            ConnectionError,
        ):
            await _close(writer)
            return

        first, *fields = head.removesuffix(_HEAD_END).split(_CRLF)
        parsed = _request_target(first)
        if parsed is None:
            writer.write(_BAD_REQUEST)
            await _close(writer)
            return
        method, host, port, path, _ = parsed
        try:
            addresses = await resolve_public_addresses(host, port)
        except ValueError as exc:
            log.warning(
                f"{LogTag.TOOL} crawl egress blocked destination",
                host=host,
                port=port,
                error_type=type(exc).__name__,
            )
            writer.write(_FORBIDDEN)
            await _close(writer)
            return

        upstream: tuple[asyncio.StreamReader, asyncio.StreamWriter] | None = None
        last_exc: Exception | None = None
        deadline = _now() + _CONNECT_BUDGET_SECONDS
        for address in addresses:
            remaining = deadline - _now()
            if remaining <= 0:
                break
            try:
                async with asyncio.timeout(min(_CONNECT_ATTEMPT_TIMEOUT_SECONDS, remaining)):
                    upstream = await asyncio.open_connection(address, port, limit=_HEAD_LIMIT_BYTES)
                break
            except (OSError, TimeoutError) as exc:
                last_exc = exc
        if upstream is None:
            log.warning(
                f"{LogTag.TOOL} crawl egress connect failed",
                host=host,
                port=port,
                error_type=type(last_exc).__name__,
            )
            writer.write(_BAD_GATEWAY)
            await _close(writer)
            return
        upstream_reader, upstream_writer = upstream

        if method == _CONNECT:
            writer.write(_TUNNEL_ESTABLISHED)
            await writer.drain()
        else:
            outgoing = _origin_head(first, fields, path)
            if outgoing is None:
                await _close(upstream_writer)
                writer.write(_BAD_REQUEST)
                await _close(writer)
                return
            upstream_writer.write(outgoing)
            await upstream_writer.drain()
        await _relay_both_ways(reader, writer, upstream_reader, upstream_writer)


_proxies: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, CrawlEgressProxy] = (
    weakref.WeakKeyDictionary()
)
_locks: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock] = (
    weakref.WeakKeyDictionary()
)


async def crawl_egress_proxy_url() -> str:
    """Return this event loop's shared crawl egress proxy URL, starting it on first use."""
    loop = asyncio.get_running_loop()
    lock = _locks.setdefault(loop, asyncio.Lock())
    async with lock:
        proxy = _proxies.get(loop)
        if proxy is None or proxy._closed:
            proxy = await CrawlEgressProxy.open()
            _proxies[loop] = proxy
        return proxy.url


__all__ = ["CrawlEgressProxy", "crawl_egress_proxy_url"]
