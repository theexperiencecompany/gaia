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
from dataclasses import dataclass
from urllib.parse import unquote, urlsplit

from pydantic import SecretStr

from app.browser_host.pumps import pump_until_first_close
from app.constants.log_tags import LogTag
from shared.py.wide_events import log

_LOOPBACK = "127.0.0.1"
_UPSTREAM_SCHEME = "http"
_HEAD_END = b"\r\n\r\n"
_CRLF = "\r\n"
# Larger than any browser's request head; a longer one is refused, not buffered.
_HEAD_LIMIT_BYTES = 64 * 1024
_HEAD_TIMEOUT_SECONDS = 30.0
_CONNECT_TIMEOUT_SECONDS = 15.0
_PIPE_CHUNK_BYTES = 64 * 1024
_CONNECT_METHOD = "CONNECT"
_ABSOLUTE_FORM_PREFIX = "http://"
# Headers about the hop to the proxy: the client's are dropped, this relay writes its own.
_HOP_HEADERS = frozenset({"proxy-authorization", "proxy-connection", "connection", "keep-alive"})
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
        parts = urlsplit(url.get_secret_value())
        try:
            port = parts.port
        except ValueError:
            port = None
        if parts.scheme != _UPSTREAM_SCHEME or not parts.hostname or port is None:
            raise EgressProxyError(
                "BROWSER_HOST_EGRESS_PROXY must be http://[user:password@]host:port"
            )
        authorization = None
        if parts.username is not None:
            credential = f"{unquote(parts.username)}:{unquote(parts.password or '')}"
            authorization = f"Basic {base64.b64encode(credential.encode()).decode()}"
        return cls(host=parts.hostname, port=port, authorization=authorization)


def _credential_lines(upstream: EgressUpstream) -> list[str]:
    """Return the header line carrying the upstream's credential, or none when it takes none."""
    if upstream.authorization is None:
        return []
    return [f"Proxy-Authorization: {upstream.authorization}"]


def rewrite_request_head(head: bytes, upstream: EgressUpstream) -> bytes | None:
    """Return the head to send upstream, or None for a request that is not a proxy request.

    The client's hop headers give way to this relay's credential; a plain-HTTP
    request is sent with Connection: close, so every request on the upstream
    connection is one this relay wrote a credential into.
    """
    request_line, *header_lines = head.decode("latin-1").removesuffix(_CRLF * 2).split(_CRLF)
    method, _, rest = request_line.partition(" ")
    target = rest.partition(" ")[0]
    tunnel = method == _CONNECT_METHOD
    if not (tunnel or target.startswith(_ABSOLUTE_FORM_PREFIX)):
        return None
    kept = [
        line for line in header_lines if line.partition(":")[0].strip().lower() not in _HOP_HEADERS
    ]
    kept.extend(_credential_lines(upstream))
    if not tunnel:
        kept.append("Connection: close")
    return _CRLF.join([request_line, *kept, "", ""]).encode("latin-1")


def close_response_head(head: bytes) -> bytes:
    """Mark a plain-HTTP response Connection: close, so the client never reuses the connection."""
    status_line, *header_lines = head.decode("latin-1").removesuffix(_CRLF * 2).split(_CRLF)
    kept = [
        line for line in header_lines if line.partition(":")[0].strip().lower() not in _HOP_HEADERS
    ]
    return _CRLF.join([status_line, *kept, "Connection: close", "", ""]).encode("latin-1")


def _status_of(head: bytes) -> int | None:
    """Read a response head's status code; None when it is not one."""
    fields = head.split(b" ", 2)
    return int(fields[1]) if len(fields) > 1 and fields[1].isdigit() else None


async def _pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    """Copy reader to writer until either side ends; a peer reset is an ordinary end."""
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

    def __init__(self, upstream: EgressUpstream) -> None:
        self._upstream = upstream
        self._server: asyncio.Server | None = None
        self._port: int | None = None
        # Every connection being relayed, so stop() can end the long-lived tunnels too.
        self._relays: set[asyncio.Task[None]] = set()

    @property
    def upstream(self) -> EgressUpstream:
        """The proxy this relay forwards to."""
        return self._upstream

    @property
    def url(self) -> str:
        """The relay's own address for an engine's proxy setting: loopback, no credential."""
        if self._port is None:
            raise RuntimeError("the egress proxy relay is not started")
        # Loopback relay inside the host's own container: plain HTTP by design.
        return f"http://{_LOOPBACK}:{self._port}"  # NOSONAR python:S5332

    async def start(self) -> None:
        """Listen on a free loopback port."""
        self._server = await asyncio.start_server(
            self._relay, _LOOPBACK, 0, limit=_HEAD_LIMIT_BYTES
        )
        self._port = self._server.sockets[0].getsockname()[1]

    async def stop(self) -> None:
        """Stop listening and end every open relay."""
        if self._server is None:
            return
        self._server.close()
        for relay in list(self._relays):
            relay.cancel()
        await asyncio.gather(*self._relays, return_exceptions=True)
        await self._server.wait_closed()
        self._server = self._port = None

    async def check(self) -> None:
        """Ask the upstream for a tunnel to EGRESS_PROBE_AUTHORITY with the credential; raise unless it opens one.

        Run before any engine launches, so a host whose proxy is down, wrong or
        refusing its credential fails at startup instead of browsing direct.
        """
        address = self._upstream.address
        request = _CRLF.join(
            [
                f"CONNECT {EGRESS_PROBE_AUTHORITY} HTTP/1.1",
                f"Host: {EGRESS_PROBE_AUTHORITY}",
                *_credential_lines(self._upstream),
                "",
                "",
            ]
        ).encode("latin-1")
        try:
            reader, writer = await self._dial_upstream()
            try:
                async with asyncio.timeout(_CONNECT_TIMEOUT_SECONDS):
                    writer.write(request)
                    await writer.drain()
                    status = _status_of(await reader.readuntil(_HEAD_END))
            finally:
                await _close(writer)
        except (OSError, TimeoutError, asyncio.IncompleteReadError) as exc:
            raise EgressProxyError(
                f"the egress proxy at {address} did not answer: {type(exc).__name__}"
            ) from exc
        if status != _TUNNEL_ESTABLISHED:
            raise EgressProxyError(
                f"the egress proxy at {address} refused a tunnel to {EGRESS_PROBE_AUTHORITY} "
                f"with status {status}"
            )

    async def _dial_upstream(self) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        async with asyncio.timeout(_CONNECT_TIMEOUT_SECONDS):
            return await asyncio.open_connection(
                self._upstream.host, self._upstream.port, limit=_HEAD_LIMIT_BYTES
            )

    async def _relay(self, client: asyncio.StreamReader, to_client: asyncio.StreamWriter) -> None:
        relay = asyncio.current_task()
        if relay is None:
            raise RuntimeError("a relay runs as the server's connection task")
        self._relays.add(relay)
        try:
            await self._forward(client, to_client)
        finally:
            await _close(to_client)
            self._relays.discard(relay)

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
        request = rewrite_request_head(head, self._upstream)
        if request is None:
            to_client.write(b"HTTP/1.1 400 Bad Request\r\nConnection: close\r\n\r\n")
            return
        try:
            upstream, to_upstream = await self._dial_upstream()
        except (OSError, TimeoutError) as exc:
            log.warning(
                f"{LogTag.BROWSER} egress proxy unreachable",
                error_type=type(exc).__name__,
                browser={"operation": "egress_relay", "upstream": self._upstream.address},
            )
            to_client.write(b"HTTP/1.1 502 Bad Gateway\r\nConnection: close\r\n\r\n")
            return
        try:
            to_upstream.write(request)
            await self._relay_response_head(request, upstream, to_client)
            await pump_until_first_close(_pipe(client, to_upstream), _pipe(upstream, to_client))
        except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, ConnectionError):
            return
        finally:
            await _close(to_upstream)

    async def _relay_response_head(
        self, request: bytes, upstream: asyncio.StreamReader, to_client: asyncio.StreamWriter
    ) -> None:
        """Pass the upstream's answer head on; one refusing the credential is logged, as it breaks every page."""
        head = await upstream.readuntil(_HEAD_END)
        if _status_of(head) == _PROXY_AUTH_REQUIRED:
            log.error(
                f"{LogTag.BROWSER} egress proxy refused the host's credential",
                error_type="EgressProxyAuthRequired",
                browser={"operation": "egress_relay", "upstream": self._upstream.address},
            )
        tunnel = request.startswith(_CONNECT_METHOD.encode())
        to_client.write(head if tunnel else close_response_head(head))
        await to_client.drain()
