"""Send every engine's traffic through BROWSER_HOST_EGRESS_PROXY, its credentials held here only.

Chromium refuses user:pass in --proxy-server, and answering its auth challenge
takes browser-wide request interception; Obscura would print the URL, password
and all, in its startup log. So each engine is pointed at this loopback relay,
which forwards to the upstream proxy with the Proxy-Authorization header added.
It speaks just enough HTTP/1.1 proxying for a browser: CONNECT tunnels and
absolute-form plain-HTTP requests, the latter one per connection.
"""

from __future__ import annotations

import asyncio
import base64
from collections.abc import Sequence
from dataclasses import dataclass
import hashlib
import re
from urllib.parse import unquote, urlsplit

from pydantic import SecretStr

from app.browser_host.pumps import pump_until_first_close
from app.constants.log_tags import LogTag
from shared.py.wide_events import log

_LOOPBACK = "127.0.0.1"
_UPSTREAM_SCHEME = "http"
_MALFORMED = (
    "BROWSER_HOST_EGRESS_PROXY must be http://[user:password@]host:port, or several apart by spaces"
)
_CRLF = b"\r\n"
_HEAD_END = _CRLF + _CRLF
# Chrome's own cap on a response head; a longer head either way is dropped, not buffered.
_HEAD_LIMIT_BYTES = 256 * 1024
# How long a client has to send its request head.
_HEAD_TIMEOUT_SECONDS = 30.0
# How long the upstream has to accept and send its answer's head (the site's first byte, for plain HTTP).
_ANSWER_TIMEOUT_SECONDS = 60.0
_PIPE_CHUNK_BYTES = 64 * 1024
_REQUEST_LINE = re.compile(rb"([A-Z]+) (\S+) HTTP/1\.[01]")
_STATUS_LINE = re.compile(rb"HTTP/1\.[01] (\d{3}) ")
_CONNECT_METHOD = b"CONNECT"
_ABSOLUTE_FORM_PREFIX = b"http://"
_CONNECTION = b"connection"
# Headers about the hop to the proxy: the client's are dropped, this relay writes its own.
_HOP_HEADERS = frozenset({b"proxy-authorization", b"proxy-connection", _CONNECTION, b"keep-alive"})
_CLOSE = b"Connection: close"
_BAD_REQUEST = b"HTTP/1.1 400 Bad Request\r\nConnection: close\r\n\r\n"
_BAD_GATEWAY = b"HTTP/1.1 502 Bad Gateway\r\nConnection: close\r\n\r\n"
_PROXY_AUTH_REQUIRED = 407
_TUNNEL_ESTABLISHED = 200
#: The host's own variable for the proxy URL: engines are spawned without it.
EGRESS_PROXY_VARIABLE = "BROWSER_HOST_EGRESS_PROXY"
#: What the startup check tunnels to: a stable public https origin.
EGRESS_PROBE_AUTHORITY = "example.com:443"


class EgressProxyError(RuntimeError):
    """The configured egress proxy is malformed, unreachable, or refuses this host."""


@dataclass(frozen=True, slots=True)
class EgressUpstream:
    """The upstream proxy: where it listens and the Basic credential it wants, if any."""

    host: str
    port: int
    authorization: str | None

    @property
    def address(self) -> str:
        """host:port, safe to log: the credential is never part of it."""
        return f"{self.host}:{self.port}"

    @classmethod
    def parse(cls, url: SecretStr) -> EgressUpstream:
        """Read http://[user:pass@]host:port; a malformed one raises without echoing the value."""
        try:
            parts = urlsplit(url.get_secret_value())
            port = parts.port
        except ValueError:
            # urlsplit's own message can quote the netloc, password and all.
            raise EgressProxyError(_MALFORMED) from None
        if parts.scheme != _UPSTREAM_SCHEME or not parts.hostname or port is None:
            raise EgressProxyError(_MALFORMED)
        authorization = None
        if parts.username is not None:
            credential = f"{unquote(parts.username)}:{unquote(parts.password or '')}"
            authorization = f"Basic {base64.b64encode(credential.encode()).decode()}"
        return cls(host=parts.hostname, port=port, authorization=authorization)


@dataclass(frozen=True, slots=True)
class _ProxyRequest:
    """A client's request head as it goes upstream, and whether it opens a tunnel."""

    head: bytes
    tunnel: bool


def _credential_fields(upstream: EgressUpstream) -> list[bytes]:
    """Return the header field carrying the upstream's credential, or none when it takes none."""
    if upstream.authorization is None:
        return []
    return [b"Proxy-Authorization: " + upstream.authorization.encode()]


def _field(field: bytes) -> tuple[bytes, bytes]:
    """Split a header field into its lowercased name and its value."""
    name, _, value = field.partition(b":")
    return name.strip().lower(), value


def _end_to_end(fields: list[bytes]) -> list[bytes]:
    """Drop the hop-by-hop fields and every field a Connection header names (RFC 9110 7.6.1)."""
    parsed = [(_field(field), field) for field in fields]
    named = {
        token.strip().lower()
        for (name, value), _ in parsed
        if name == _CONNECTION
        for token in value.split(b",")
    }
    return [field for (name, _), field in parsed if name not in _HOP_HEADERS | named]


def _split_head(head: bytes) -> tuple[bytes, list[bytes]]:
    first, *fields = head.removesuffix(_HEAD_END).split(_CRLF)
    return first, fields


def _join_head(first: bytes, fields: list[bytes]) -> bytes:
    return _CRLF.join([first, *fields]) + _HEAD_END


def proxy_request(head: bytes, upstream: EgressUpstream) -> _ProxyRequest | None:
    """Return the request to send upstream, or None for one that is not a proxy request.

    The client's hop headers give way to this relay's credential; a plain-HTTP
    request is sent with Connection: close, so every request on the upstream
    connection is one this relay wrote a credential into.
    """
    first, fields = _split_head(head)
    line = _REQUEST_LINE.fullmatch(first)
    if line is None:
        return None
    tunnel = line[1] == _CONNECT_METHOD
    if not (tunnel or line[2].startswith(_ABSOLUTE_FORM_PREFIX)):
        return None
    kept = [*_end_to_end(fields), *_credential_fields(upstream)]
    if not tunnel:
        kept.append(_CLOSE)
    return _ProxyRequest(head=_join_head(first, kept), tunnel=tunnel)


def close_response_head(head: bytes) -> bytes:
    """Mark a plain-HTTP response Connection: close, so the client never reuses the connection."""
    first, fields = _split_head(head)
    return _join_head(first, [*_end_to_end(fields), _CLOSE])


def _status_of(head: bytes) -> int | None:
    """Read a response head's status code; None when it is not one."""
    status = _STATUS_LINE.match(head)
    return int(status[1]) if status else None


async def _pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    """Copy reader to writer until reader ends; a peer reset is an ordinary end."""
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


class EgressProxy:
    """A loopback HTTP proxy every engine of this host uses, relaying to the upstream with its credential."""

    _server: asyncio.Server
    _port: int

    def __init__(self, upstream: EgressUpstream) -> None:
        self._upstream = upstream

    @classmethod
    async def open(cls, upstream: EgressUpstream) -> EgressProxy:
        """Listen on a free loopback port, relaying to upstream."""
        proxy = cls(upstream)
        # pragma: no mutate start — port None binds an ephemeral port too
        proxy._server = await asyncio.start_server(
            proxy._relay, _LOOPBACK, 0, limit=_HEAD_LIMIT_BYTES
        )
        # pragma: no mutate end
        proxy._port = proxy._server.sockets[0].getsockname()[1]
        return proxy

    @property
    def upstream(self) -> EgressUpstream:
        """The proxy this relay forwards to."""
        return self._upstream

    @property
    def url(self) -> str:
        """The relay's own address for an engine's proxy setting: loopback, no credential."""
        # Loopback relay inside the host's own container: plain HTTP by design.
        return f"http://{_LOOPBACK}:{self._port}"  # NOSONAR python:S5332

    def close(self) -> None:
        """Stop accepting connections; relays still open end with their engines."""
        self._server.close()

    async def check(self) -> None:
        """Ask the upstream for a tunnel to EGRESS_PROBE_AUTHORITY with the credential; raise unless it opens one.

        Run before any engine launches, so a host whose proxy is down, wrong or
        refusing its credential fails at startup instead of browsing direct.
        """
        authority = EGRESS_PROBE_AUTHORITY.encode()
        probe = _join_head(
            b"CONNECT " + authority + b" HTTP/1.1",
            [b"Host: " + authority, *_credential_fields(self._upstream)],
        )
        try:
            async with asyncio.timeout(_ANSWER_TIMEOUT_SECONDS):
                reader, writer = await self._dial()
                try:
                    writer.write(probe)
                    await writer.drain()
                    status = _status_of(await reader.readuntil(_HEAD_END))
                finally:
                    await _close(writer)
        except (OSError, TimeoutError, asyncio.IncompleteReadError) as exc:
            raise EgressProxyError(
                f"the egress proxy at {self._upstream.address} did not answer: {type(exc).__name__}"
            ) from exc
        if status != _TUNNEL_ESTABLISHED:
            raise EgressProxyError(
                f"the egress proxy at {self._upstream.address} refused a tunnel to "
                f"{EGRESS_PROBE_AUTHORITY} with status {status}"
            )

    async def _dial(self) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        # pragma: no mutate start — host None dials loopback, where every test upstream listens
        return await asyncio.open_connection(
            self._upstream.host, self._upstream.port, limit=_HEAD_LIMIT_BYTES
        )
        # pragma: no mutate end

    async def _relay(self, client: asyncio.StreamReader, to_client: asyncio.StreamWriter) -> None:
        try:
            await self._forward(client, to_client)
        finally:
            await _close(to_client)  # pragma: no mutate — asyncio closes it too when this raises

    async def _forward(self, client: asyncio.StreamReader, to_client: asyncio.StreamWriter) -> None:
        try:
            async with asyncio.timeout(_HEAD_TIMEOUT_SECONDS):
                head = await client.readuntil(_HEAD_END)
        except (
            asyncio.IncompleteReadError,
            asyncio.LimitOverrunError,
            TimeoutError,
            ConnectionError,
        ):
            return
        outgoing = proxy_request(head, self._upstream)
        if outgoing is None:
            to_client.write(_BAD_REQUEST)
            return
        try:
            async with asyncio.timeout(_ANSWER_TIMEOUT_SECONDS):
                upstream, to_upstream = await self._dial()
        except (OSError, TimeoutError) as exc:
            log.warning(
                f"{LogTag.BROWSER} egress proxy unreachable",
                error_type=type(exc).__name__,
                browser={"operation": "egress_relay", "upstream": self._upstream.address},
            )
            to_client.write(_BAD_GATEWAY)
            return
        try:
            to_upstream.write(outgoing.head)
            # The body goes up while the answer is awaited: a POST's answer follows its body.
            await pump_until_first_close(
                _pipe(client, to_upstream), self._answer(upstream, to_client, outgoing.tunnel)
            )
        except (
            asyncio.IncompleteReadError,
            asyncio.LimitOverrunError,
            TimeoutError,
            ConnectionError,
        ):
            return
        finally:
            await _close(to_upstream)

    async def _answer(
        self, upstream: asyncio.StreamReader, to_client: asyncio.StreamWriter, tunnel: bool
    ) -> None:
        """Pass the upstream's answer to the client; one refusing the credential is logged, as it breaks every page."""
        async with asyncio.timeout(_ANSWER_TIMEOUT_SECONDS):
            head = await upstream.readuntil(_HEAD_END)
        if _status_of(head) == _PROXY_AUTH_REQUIRED:
            log.error(
                f"{LogTag.BROWSER} egress proxy refused the host's credential",
                error_type="EgressProxyAuthRequired",
                browser={"operation": "egress_relay", "upstream": self._upstream.address},
            )
        to_client.write(head if tunnel else close_response_head(head))
        await _pipe(upstream, to_client)


async def open_relays(urls: SecretStr) -> list[EgressProxy]:
    """Open a relay to every whitespace-separated proxy in urls that opens a tunnel; raise when none does.

    One that does not is left out with an error: its users move to another address.
    """
    relays: list[EgressProxy] = []
    failure: EgressProxyError | None = None
    for url in urls.get_secret_value().split():
        relay = await EgressProxy.open(EgressUpstream.parse(SecretStr(url)))
        try:
            await relay.check()
        except EgressProxyError as exc:
            relay.close()
            failure = exc
            log.error(
                f"{LogTag.BROWSER} egress proxy left out",
                error_type=type(exc).__name__,
                browser={"operation": "egress_check", "upstream": relay.upstream.address},
            )
        except BaseException:
            for opened in (relay, *relays):
                opened.close()
            raise
        else:
            relays.append(relay)
    if not relays:
        raise failure or EgressProxyError(_MALFORMED)
    return relays


def relay_for(user_id: str, relays: Sequence[EgressProxy]) -> EgressProxy:
    """Return the relay a user always browses through; adding or removing another moves only the users it gains or had."""
    return max(
        relays,
        key=lambda relay: hashlib.sha256(f"{user_id}|{relay.upstream.address}".encode()).digest(),
    )
