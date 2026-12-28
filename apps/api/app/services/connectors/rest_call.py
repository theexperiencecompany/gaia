"""A REST connector's call: from this process to a host GAIA ships, else from a throwaway runner.

A shipped connector names a host nobody can change, and there is no third-party code to contain, so
its call needs no runner. A host a user or the agent named is dialed from a runner, which on Cloud is
a machine outside GAIA's network (RUNNER_ARGV). Either way the request is built and checked here,
and no redirect is followed. From this process every resolved address is held to the deployment's
policy and the checked address is the one dialed, so a name re-pointed in between changes nothing.
"""

import argparse
import asyncio
import base64
import codecs
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import lru_cache
import json
from pathlib import Path
import ssl
import time
from typing import NoReturn, override
from urllib.parse import urlencode, urlsplit

import httpx

from app.config.settings import settings
from app.services.connectors.runner import (
    CappedOutput,
    RunOutcome,
    RunResult,
    call_timed_out,
    capped,
    run_result,
)
from app.services.connectors.scripts import send_request
from app.services.connectors.scripts.send_request import (
    EXIT_HTTP_ERROR,
    EXIT_NO_RESPONSE,
    EXIT_OK,
    REQUEST_ENV,
    SentRequest,
)
from app.utils.narrowing import is_json_object
from app.utils.url_safety import resolve_endpoint_addresses

EXIT_USAGE = 2
# Passed whole on the command line, so a runner needs nothing of GAIA's installed.
RUNNER_ARGV = (
    "python3",
    "-I",
    "-c",
    Path(send_request.__file__).read_text(encoding="utf-8"),
)

# Headers that would change where or as whom the request goes, or how its reply is read.
RESERVED_HEADERS = frozenset(
    {
        "host",
        "authorization",
        "proxy-authorization",
        "cookie",
        "content-length",
        "transfer-encoding",
        "accept-encoding",
        # Turn a GET the gate read as safe into another method on the server.
        "x-http-method-override",
        "x-http-method",
        "x-method-override",
    }
)
# The query and form field Rails, Laravel and WordPress read another method from.
_METHOD_OVERRIDE_FIELD = "_method"
# What httpx decodes; some providers compress every reply, whatever the request accepts.
_READABLE_ENCODINGS = frozenset({"", "identity", "gzip", "deflate"})
_SCHEME = "https"
_TEXT_DECODER = codecs.getincrementaldecoder("utf-8")


class RestUsageError(ValueError):
    """Raised for a request GAIA refuses before opening any connection."""


@dataclass(frozen=True)
class RestAuth:
    """Where a REST connector's calls go and the credential each carries, already rendered."""

    base_url: str
    headers: Mapping[str, str] = field(default_factory=dict, repr=False)
    query: Mapping[str, str] = field(default_factory=dict, repr=False)


@dataclass(frozen=True)
class PreparedRequest:
    """One request, already bound to base_url's host and port."""

    method: str
    host: str
    port: int
    target: str = field(repr=False)
    headers: Mapping[str, str] = field(repr=False)
    body: bytes | None


class _Parser(argparse.ArgumentParser):
    @override
    def error(self, message: str) -> NoReturn:
        raise RestUsageError(message)


def build_request(argv: Sequence[str], auth: RestAuth) -> PreparedRequest:
    """Parse METHOD PATH [--query K=V]... [--json BODY | --form K=V...] [--header K:V]... into one request."""
    # An abbreviated flag (--jso) would send a body the approval card never showed.
    # None is as falsy as False.
    parser = _Parser(add_help=False, allow_abbrev=False)  # pragma: no mutate
    parser.add_argument("method")
    parser.add_argument("path")
    parser.add_argument("--query", action="append", default=[])
    parser.add_argument("--header", action="append", default=[])
    body_kind = parser.add_mutually_exclusive_group()
    body_kind.add_argument("--json", dest="json_body")
    body_kind.add_argument("--form", action="append")
    args = parser.parse_args(list(argv))

    base = urlsplit(auth.base_url)
    if base.scheme != "https" or not base.hostname or base.username or base.password:
        raise RestUsageError("the base URL must be an https URL with a host")
    if base.query or base.fragment:
        raise RestUsageError("the base URL may not carry a query or fragment")
    base_path = base.path.rstrip("/")
    _check_path(args.path)
    _check_relative_to_base(args.path, base_path, auth.base_url.rstrip("/"))

    query = [_split_pair(item, "=", "--query") for item in args.query]
    _refuse_method_override(dict(query), "--query")
    if taken := {key for key, _ in query} & set(auth.query):
        raise RestUsageError(f"--query may not set the auth parameter {sorted(taken)[0]}")
    query += list(auth.query.items())

    body, content_type = _body(args.json_body, args.form)
    headers = _headers(args.header, auth)
    if content_type and "content-type" not in {name.lower() for name in headers}:
        headers["Content-Type"] = content_type

    target = base_path + args.path + (f"?{urlencode(query)}" if query else "")
    return PreparedRequest(args.method, base.hostname, base.port or 443, target, headers, body)


def _headers(items: list[str], auth: RestAuth) -> dict[str, str]:
    """Return GAIA's own headers, then the call's, then the credential's, which no call may set."""
    if not all(_is_printable_ascii(name + value) for name, value in auth.headers.items()):
        raise RestUsageError("the key may hold printable ASCII only")
    headers = {
        "Accept": "application/json",
        "Accept-Encoding": "gzip, deflate",
        "User-Agent": "gaia-connector",
    }
    auth_headers = {name.lower() for name in auth.headers}
    for item in items:
        name, value = _split_pair(item, ":", "--header")
        lowered = name.lower()
        if lowered in RESERVED_HEADERS or lowered in auth_headers:
            raise RestUsageError(f"--header may not set {name}")
        if not _is_printable_ascii(name + value):
            raise RestUsageError("--header names and values must be printable ASCII")
        headers[name] = value.strip()
    return {**headers, **auth.headers}


def _body(json_body: str | None, form: list[str] | None) -> tuple[bytes | None, str | None]:
    """Return the body to send and the content type it has unless the call names its own."""
    if json_body is not None:
        try:
            parsed: object = json.loads(json_body)
        except json.JSONDecodeError as error:
            raise RestUsageError(f"--json is not valid JSON: {error}") from error
        if is_json_object(parsed):
            _refuse_method_override(parsed, "--json")
        return json_body.encode(), "application/json"
    if form is not None:
        fields = [_split_pair(item, "=", "--form") for item in form]
        _refuse_method_override(dict(fields), "--form")
        return urlencode(fields).encode(), "application/x-www-form-urlencoded"
    return None, None


def _refuse_method_override(names: Iterable[str], flag: str) -> None:
    """Refuse the field some frameworks read another method from: the user approved the one shown."""
    if any(name.lower() == _METHOD_OVERRIDE_FIELD for name in names):
        raise RestUsageError(f"{flag} may not set {_METHOD_OVERRIDE_FIELD}: use the method itself")


def _check_relative_to_base(path: str, base_path: str, base_url: str) -> None:
    """Refuse a path that restarts base_url's own prefix, which would double it in the target."""
    prefix = base_path.partition("/")[2].partition("/")[0]
    if prefix and path.removeprefix("/").partition("/")[0] == prefix:
        raise RestUsageError(
            f"path {path} repeats /{prefix}: paths are relative to {base_url}, "
            "so write the part after it"
        )


def _check_path(path: str) -> None:
    """Refuse any path that could name another host, carry a query, or smuggle bytes."""
    if not path.startswith("/") or path.startswith("//"):
        raise RestUsageError("path must start with a single /")
    if "://" in path or "\\" in path:
        raise RestUsageError("path may not contain :// or a backslash")
    if "@" in path.split("/", 2)[1]:  # pragma: no mutate — only [1] is read
        raise RestUsageError("path may not contain @ in its first segment")
    if not _is_printable_ascii(path) or " " in path or "?" in path or "#" in path:
        raise RestUsageError(
            "path must be printable ASCII (percent-encode the rest), without ? or #"
        )


def _is_printable_ascii(text: str) -> bool:
    return all(0x20 <= ord(ch) < 0x7F for ch in text)


def _split_pair(item: str, sep: str, flag: str) -> tuple[str, str]:
    key, found, value = item.partition(sep)
    if not found or not key.strip():
        raise RestUsageError(f"{flag} takes NAME{sep}VALUE, got {item!r}")
    return key.strip(), value


@lru_cache(maxsize=1)
def _tls_context(extra_ca: str | None) -> ssl.SSLContext:
    context = httpx.create_ssl_context()
    if extra_ca is not None:
        context.load_verify_locations(extra_ca)
    return context


async def _dial_addresses(request: PreparedRequest) -> list[tuple[str, int]]:
    """Return the checked addresses to dial; a dev stack's provider simulator stands in for every host."""
    if settings.CONNECTOR_SIM_ADDRESS:
        host, port = settings.CONNECTOR_SIM_ADDRESS.split(":")
        return [(host, int(port))]
    addresses = await resolve_endpoint_addresses(
        f"https://{request.host}:{request.port}",
        allow_private=settings.deployment.private_network_endpoints,
    )
    return [(address, request.port) for address in addresses]


async def _open(client: httpx.AsyncClient, request: PreparedRequest) -> httpx.Response:
    """Send the request to the first address that accepts a connection; nothing is sent before one does."""
    refused: httpx.ConnectError | None = None  # pragma: no mutate — only its truth is read
    named_port = "" if request.port == 443 else f":{request.port}"
    for address, port in await _dial_addresses(request):
        outgoing = httpx.Request(
            request.method,
            httpx.URL(scheme=_SCHEME, host=address, port=port),
            headers={"Host": f"{request.host}{named_port}", **request.headers},
            content=request.body,
            # The certificate is verified for the host's name, not the address dialed.
            extensions={"sni_hostname": request.host, "target": request.target.encode()},
        )
        try:
            return await client.send(outgoing, stream=True)
        except httpx.ConnectError as error:
            refused = error
    raise refused or httpx.ConnectError(f"{request.host} has no address")


async def _read(response: httpx.Response, stdout: CappedOutput) -> None:
    """Read the decoded reply up to the output cap."""
    encoding = response.headers.get("Content-Encoding", "").lower()
    if encoding not in _READABLE_ENCODINGS:
        raise httpx.DecodingError(f"the reply is {encoding}-encoded, which GAIA cannot read")
    text = _TEXT_DECODER(errors="replace")
    async for chunk in response.aiter_bytes():
        stdout.add(text.decode(chunk))
        if stdout.capped:
            return
    stdout.add(text.decode(b"", final=True))


def usage_refused(error: RestUsageError) -> RunResult:
    """Return the result of a request GAIA refused to send, with why on stderr for the agent."""
    return run_result(
        RunOutcome.EXIT_NONZERO,
        EXIT_USAGE,
        CappedOutput(),
        capped(f"{error}\n"),
        time.monotonic(),
    )


def runner_env(request: PreparedRequest) -> dict[str, str]:
    """Return the env RUNNER_ARGV reads the prepared request from."""
    body = None if request.body is None else base64.b64encode(request.body).decode()
    sent = SentRequest(
        method=request.method,
        host=request.host,
        port=request.port,
        target=request.target,
        headers=dict(request.headers),
        body=body,
    )
    return {REQUEST_ENV: json.dumps(sent)}


async def call_rest(request: PreparedRequest, timeout_seconds: int) -> RunResult:
    """Send one call and return its body as stdout and its status as stderr, like any connector's run.

    Exits 0 on 2xx, 22 on any other status, 1 when it got no response.
    """
    started = time.monotonic()
    stdout = CappedOutput()
    try:
        async with asyncio.timeout(timeout_seconds):
            # The deadline above ends a call before httpx would, and None is as falsy as False.
            async with httpx.AsyncClient(  # pragma: no mutate
                verify=_tls_context(settings.CONNECTOR_SIM_CA_PATH),
                timeout=timeout_seconds,
                trust_env=False,
            ) as client:
                response = await _open(client, request)
                try:
                    await _read(response, stdout)
                finally:
                    await response.aclose()
    except (TimeoutError, httpx.TimeoutException):
        return call_timed_out(stdout, CappedOutput(), timeout_seconds, started)
    except (httpx.HTTPError, ValueError) as error:
        # ValueError is an address this deployment never dials, or a name that did not resolve.
        return run_result(
            RunOutcome.EXIT_NONZERO,
            EXIT_NO_RESPONSE,
            CappedOutput(),
            capped(f"request failed: {error}\n"),
            started,
        )
    status = capped(f"HTTP {response.status_code}\n")
    if response.is_success:
        return run_result(RunOutcome.OK, EXIT_OK, stdout, status, started)
    return run_result(RunOutcome.EXIT_NONZERO, EXIT_HTTP_ERROR, stdout, status, started)
