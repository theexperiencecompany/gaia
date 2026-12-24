"""SSRF guards for HTTP(S) URLs; the single source of truth for SSRF policy.

A client that fetches someone else's URL takes checked_transport: it dials only an
address it has just checked, so a name that resolves differently the second time
(DNS rebinding) reaches nothing. assert_public_http_url is the early refusal with a
clear message, not the guard (assert_public_http_url_sync for callers that cannot
await, assert_safe_url_shape as the non-resolving pre-check).
open_public_http_url applies the guard across a redirect chain.

assert_endpoint_url_allowed / assert_endpoint_url_shape guard an endpoint
someone configured on purpose (an MCP server, a model provider): the caller
passes allow_private from the deployment, and link-local and metadata
addresses (NEVER_DIALED_RANGES) and URLs carrying credentials stay refused regardless.
endpoint_http_client runs that check before every request it sends.
assert_may_carry_credentials: a token travels over https, or plain http to the LAN only.
"""

import asyncio
from collections.abc import AsyncGenerator, Callable, Iterable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
import ipaddress
import socket
from typing import override

import httpcore
import httpx

from app.constants.search import MAX_HTTPX_REDIRECTS

#: The schemes of pages on the web, the only ones fetched or opened.
HTTP_SCHEMES = ("http", "https")

# Opens one hop and yields its response. Streaming or buffered is the caller's
# choice; ``client.stream("GET", url)`` is already this shape.
ResponseOpener = Callable[[str], AbstractAsyncContextManager[httpx.Response]]


class DnsResolutionFailed(ValueError):
    """The host's name did not resolve: an outage to retry, unlike a refused address."""


def _parse_http_host_port(url: str) -> tuple[str, int]:
    # Parsed with httpx.URL — the same parser the outbound connection uses —
    # so the validated host can't diverge from the dialed host (a
    # parser-differential SSRF bypass).
    try:
        parsed = httpx.URL(url)
    except httpx.InvalidURL as e:
        raise ValueError(f"malformed URL: {e}") from e
    if parsed.scheme not in HTTP_SCHEMES:
        raise ValueError(f"unsupported URL scheme: {parsed.scheme!r}")
    host = parsed.host
    if not host:
        raise ValueError("URL has no host")
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    return host, port


def http_origin(url: str) -> str:
    """Return url's origin as scheme://host:port, the port always written out.

    Parsed as the outbound connection parses it, so an allow-list compared on
    this string matches the host and port that are actually dialed.
    """
    host, port = _parse_http_host_port(url)
    scheme = httpx.URL(url).scheme
    return f"{scheme}://{f'[{host}]' if ':' in host else host}:{port}"


def _is_public(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    # ``is_global`` rejects private, loopback, link-local (incl.
    # 169.254.169.254), reserved, multicast, unspecified, CGNAT
    # (100.64.0.0/10) and benchmarking (198.18.0.0/15) ranges.
    return ip.is_global


def _assert_ip_public(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> None:
    if not _is_public(ip):
        raise ValueError(f"refusing to connect to non-public address {ip}")


# Resolve to the metadata service; refused before any lookup so a sync shape check sees them.
_METADATA_HOSTNAMES = frozenset({"metadata.google.internal", "metadata"})


#: Never dialed, whatever the deployment allows: "this network", link-local (cloud metadata at
#: 169.254.169.254), AWS's IPv6 metadata address, the unspecified address. The docker egress
#: proxy refuses the same ranges at dial time.
NEVER_DIALED_RANGES = (
    "0.0.0.0/8",
    "169.254.0.0/16",
    "::/128",
    "fe80::/10",
    "fd00:ec2::254/128",
)
_NEVER_DIALED_NETWORKS = tuple(ipaddress.ip_network(net) for net in NEVER_DIALED_RANGES)


def _assert_ip_allowed(
    ip: ipaddress.IPv4Address | ipaddress.IPv6Address, *, allow_private: bool
) -> None:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if ip.is_multicast or any(ip in network for network in _NEVER_DIALED_NETWORKS):
        raise ValueError(f"refusing to connect to a link-local, metadata or reserved address {ip}")
    if not allow_private:
        _assert_ip_public(ip)


def _endpoint_host_port(url: str) -> tuple[str, int]:
    host, port = _parse_http_host_port(url)
    parsed = httpx.URL(url)
    if parsed.username or parsed.password:
        raise ValueError("URL must not embed credentials")
    if host.lower().rstrip(".") in _METADATA_HOSTNAMES:
        raise ValueError(f"refusing to connect to metadata host {host}")
    return host, port


def assert_endpoint_url_shape(url: str, *, allow_private: bool) -> None:
    """Sync, non-resolving check of a configured endpoint URL; raise ValueError when refused.

    Checks scheme, host, embedded credentials, metadata hostnames and literal IP
    hosts. Hostnames are resolved and checked by assert_endpoint_url_allowed.
    """
    host, _ = _endpoint_host_port(url)
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return
    _assert_ip_allowed(ip, allow_private=allow_private)


async def resolve_endpoint_addresses(url: str, *, allow_private: bool) -> list[str]:
    """Return the addresses of an http(s) endpoint this process may dial, else raise ValueError.

    Every resolved address is checked: without allow_private all must be public;
    with it private, loopback and LAN addresses pass, link-local and metadata never.
    Dial one of these, not the name, and a re-pointed name cannot slip past the check.
    """
    host, port = _endpoint_host_port(url)
    try:
        addresses = await asyncio.to_thread(_resolve, host, port)
    except OSError as e:
        raise DnsResolutionFailed(f"DNS resolution failed: {e}") from e
    for address in addresses:
        _assert_ip_allowed(ipaddress.ip_address(address), allow_private=allow_private)
    return addresses


async def assert_endpoint_url_allowed(url: str, *, allow_private: bool) -> None:
    """Raise ValueError unless url is an http(s) endpoint this process may dial."""
    await resolve_endpoint_addresses(url, allow_private=allow_private)


class _CheckedBackend(httpcore.AsyncNetworkBackend):
    """Opens a connection only to an address it resolved and checked itself."""

    def __init__(self, sockets: httpcore.AsyncNetworkBackend, *, allow_private: bool) -> None:
        self._sockets = sockets
        self._allow_private = allow_private

    @override
    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Iterable[httpcore.SOCKET_OPTION] | None = None,
    ) -> httpcore.AsyncNetworkStream:
        try:
            addresses = await asyncio.to_thread(_resolve, host, port)
        except OSError as e:
            raise httpcore.ConnectError(f"DNS resolution failed: {e}") from e
        for address in addresses:
            _assert_ip_allowed(ipaddress.ip_address(address), allow_private=self._allow_private)
        failure = httpcore.ConnectError(f"DNS resolution returned no addresses for {host}")
        for address in addresses:
            try:
                return await self._sockets.connect_tcp(
                    address, port, timeout, local_address, socket_options
                )
            except httpcore.ConnectError as e:
                failure = e
        raise failure

    @override
    async def sleep(self, seconds: float) -> None:
        await self._sockets.sleep(seconds)


def checked_transport(*, allow_private: bool = False) -> httpx.AsyncHTTPTransport:
    """Return a transport that raises ValueError rather than dial an address the policy refuses.

    TLS and the Host header still use the URL's name. Environment proxies are not used.
    """
    transport = httpx.AsyncHTTPTransport()
    # httpx has no option for the connector, so wrap the one its pool already uses.
    pool = transport._pool
    assert isinstance(pool, httpcore.AsyncConnectionPool)
    pool._network_backend = _CheckedBackend(pool._network_backend, allow_private=allow_private)
    return transport


def endpoint_http_client(*, allow_private: bool) -> httpx.AsyncClient:
    """Return an AsyncClient that checks every request it sends, redirect hops included.

    For URLs a remote server hands back (OAuth metadata, a page's icon links).
    A refused URL raises ValueError before anything is dialed.
    """

    async def _guard(request: httpx.Request) -> None:
        await assert_endpoint_url_allowed(str(request.url), allow_private=allow_private)

    return httpx.AsyncClient(
        transport=checked_transport(allow_private=allow_private), event_hooks={"request": [_guard]}
    )


# Plain http may carry a token only inside these: RFC1918, IPv6 unique-local and
# 100.64.0.0/10 (Tailscale/WireGuard, encrypted end to end; *.ts.net resolves there).
# Loopback and link-local are matched by the ipaddress predicates.
_PRIVATE_LAN_NETWORKS = tuple(
    ipaddress.ip_network(net)
    for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10", "fc00::/7")
)
_LOCAL_HOSTNAME_SUFFIX = ".local"  # mDNS names, which only resolve on the LAN


class CredentialsNeedHttpsError(ValueError):
    """Raised when a token would travel over plain http to a host outside the local network."""

    def __init__(self) -> None:
        super().__init__(
            "This server needs a sign-in, so its URL has to start with https://. "
            "Plain http works only for a server on this machine or your local network."
        )


def _is_local_network(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return (
        ip.is_loopback
        or ip.is_link_local
        or any(ip in network for network in _PRIVATE_LAN_NETWORKS)
    )


async def assert_may_carry_credentials(url: str) -> None:
    """Raise CredentialsNeedHttpsError unless url may carry an OAuth or bearer token.

    https always may; plain http only when the host is localhost, an mDNS .local
    name, or resolves to loopback, link-local, private-LAN or tailnet addresses only.
    """
    if httpx.URL(url).scheme == "https":
        return
    host, port = _endpoint_host_port(url)
    name = host.lower().rstrip(".")
    if name == "localhost" or name.endswith(_LOCAL_HOSTNAME_SUFFIX):
        return
    try:
        addresses = [ipaddress.ip_address(host)]
    except ValueError:
        try:
            addresses = [
                ipaddress.ip_address(a) for a in await asyncio.to_thread(_resolve, host, port)
            ]
        except OSError as e:
            raise DnsResolutionFailed(f"DNS resolution failed: {e}") from e
    if not all(_is_local_network(address) for address in addresses):
        raise CredentialsNeedHttpsError


def _resolve(host: str, port: int) -> list[str]:
    return [str(info[4][0]) for info in socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)]


def assert_safe_url_shape(url: str) -> None:
    """Cheap, non-resolving SSRF pre-check for sync contexts (pydantic validators).

    Rejects non-HTTP(S) schemes, missing host, and literal private/reserved IP
    hosts without a DNS lookup (which would block the event loop). Hostnames are
    resolved and re-checked on the async connect/probe path via
    assert_public_http_url.
    """
    host, _ = _parse_http_host_port(url)
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return  # a hostname, not a literal IP — resolved and checked at connect time
    _assert_ip_public(ip)


def assert_public_http_url_sync(url: str) -> None:
    """Raise ValueError unless url is HTTP(S) and resolves only to public IPs.

    Blocking: the DNS lookup runs on the calling thread. Use this only from code
    that is already off the event loop; async callers want
    assert_public_http_url.
    """
    host, port = _parse_http_host_port(url)
    try:
        addresses = _resolve(host, port)
    except OSError as e:
        raise DnsResolutionFailed(f"DNS resolution failed: {e}") from e
    for address in addresses:
        _assert_ip_public(ipaddress.ip_address(address))


async def assert_public_http_url(url: str) -> None:
    """Raise ValueError unless url is HTTP(S) and resolves only to public IPs.

    Resolves DNS off the event loop via asyncio.to_thread.
    """
    await asyncio.to_thread(assert_public_http_url_sync, url)


async def resolve_public_addresses(host: str, port: int) -> list[str]:
    """Resolve host once and return its addresses after proving every one is public."""
    if host.lower().rstrip(".") in _METADATA_HOSTNAMES:
        raise ValueError(f"refusing to connect to metadata host {host}")
    try:
        addresses = await asyncio.to_thread(_resolve, host, port)
    except OSError as e:
        raise DnsResolutionFailed(f"DNS resolution failed: {e}") from e
    if not addresses:
        raise ValueError(f"DNS resolution returned no addresses for {host}")
    for address in addresses:
        _assert_ip_public(ipaddress.ip_address(address))
    return addresses


@asynccontextmanager
async def open_public_http_url(
    url: str,
    open_response: ResponseOpener,
    *,
    max_redirects: int = MAX_HTTPX_REDIRECTS,
) -> AsyncGenerator[httpx.Response]:
    """Yield the terminal response for url, re-checking the guard on every hop.

    httpx's own follow_redirects would dial a redirected-to internal address
    without re-validation, so the chain is walked by hand, once, here. Raises
    ValueError on a blocked hop, a broken redirect, or an over-long chain.
    """
    for _ in range(max_redirects + 1):
        await assert_public_http_url(url)
        async with open_response(url) as response:
            if not response.is_redirect:
                yield response
                return
            location = response.headers.get("location")
            if not location:
                raise ValueError(f"redirect missing location header for {url}")
            url = str(response.url.join(location))
    raise ValueError(f"too many redirects fetching {url}")
