"""GAIA's REST request helper, run inside a connector runner: the key only reaches base_url's host.

Usage: gaia_rest.py METHOD PATH [--query K=V]... [--json BODY | --form K=V...]
[--header K:V]...
Prints the body to stdout and "HTTP <status>" to stderr. Exits 0 on 2xx, 22 on
any other status, 1 when the request got no response, 2 on a usage error.
The connection goes to base_url's host, directly or through a CONNECT tunnel on the
runner's egress proxy, and follows no redirect, so neither the path nor a 3xx can carry
the key elsewhere.
"""

import argparse
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
import gzip
import http.client
import json
import os
import ssl
import sys
from typing import NoReturn, TypedDict
from urllib.parse import urlencode, urlsplit
import zlib

BASE_URL_ENV = "GAIA_CONNECTOR_BASE_URL"
# The credential as GAIA already rendered it: {"headers": {...}, "query": {...}}.
AUTH_ENV = "GAIA_CONNECTOR_AUTH"
# The runner's egress proxy, when it has one (docker_egress sets it).
PROXY_ENV = "HTTPS_PROXY"

EXIT_OK = 0
EXIT_NO_RESPONSE = 1
EXIT_USAGE = 2
EXIT_HTTP_ERROR = 22

METHODS = ("GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS")
# Headers that would change where or as whom the request goes.
RESERVED_HEADERS = frozenset(
    {"host", "authorization", "proxy-authorization", "cookie", "content-length"}
)
REQUEST_TIMEOUT_SECONDS = 60
# Some providers compress every reply, whatever the request accepts.
DECODERS: dict[str, Callable[[bytes], bytes]] = {
    "gzip": gzip.decompress,
    "deflate": zlib.decompress,
}


class UsageError(Exception):
    """A request the helper refuses before opening any connection."""


@dataclass(frozen=True)
class PreparedRequest:
    """One request, already bound to base_url's host and port."""

    method: str
    host: str
    port: int | None
    target: str
    headers: Mapping[str, str]
    body: bytes | None


class Auth(TypedDict):
    """The rendered credential GAIA hands the helper in AUTH_ENV."""

    headers: dict[str, str]
    query: dict[str, str]


@dataclass(frozen=True)
class _AuthConfig:
    host: str
    port: int | None
    base_url: str
    base_path: str
    headers: Mapping[str, str]
    query: Mapping[str, str]


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        raise UsageError(message)


def build_request(argv: Sequence[str], env: Mapping[str, str]) -> PreparedRequest:
    """Parse the call and the runner's env into one request for base_url's host."""
    parser = _Parser(add_help=False)  # pragma: no mutate — None is as falsy as False
    parser.add_argument("method")
    parser.add_argument("path")
    parser.add_argument("--query", action="append", default=[])
    parser.add_argument("--header", action="append", default=[])
    body_kind = parser.add_mutually_exclusive_group()
    body_kind.add_argument("--json", dest="json_body")
    body_kind.add_argument("--form", action="append")
    args = parser.parse_args(list(argv))

    method = args.method.upper()
    if method not in METHODS:
        raise UsageError(f"method must be one of {', '.join(METHODS)}")
    auth = _auth_config(env)
    _check_path(args.path)
    _check_relative_to_base(args.path, auth)

    query = [_split_pair(item, "=", "--query") for item in args.query]
    if taken := {key for key, _ in query} & set(auth.query):
        raise UsageError(f"--query may not set the auth parameter {sorted(taken)[0]}")
    query += list(auth.query.items())

    headers = {"Accept": "application/json", "User-Agent": "gaia-connector"}
    auth_headers = {h.lower() for h in auth.headers}
    for item in args.header:
        name, value = _split_pair(item, ":", "--header")
        lowered = name.lower()
        if lowered in RESERVED_HEADERS or lowered in auth_headers:
            raise UsageError(f"--header may not set {name}")
        if not _is_printable_ascii(name + value):
            raise UsageError("--header names and values must be printable ASCII")
        headers[name] = value.strip()
    headers.update(auth.headers)

    body, content_type = _body(args.json_body, args.form)
    if content_type and "content-type" not in {name.lower() for name in headers}:
        headers["Content-Type"] = content_type

    target = auth.base_path + args.path + (f"?{urlencode(query)}" if query else "")
    return PreparedRequest(method, auth.host, auth.port, target, headers, body)


def _body(json_body: str | None, form: list[str] | None) -> tuple[bytes | None, str | None]:
    """Return the body to send and the content type it has unless the call names its own."""
    if json_body is not None:
        try:
            json.loads(json_body)
        except json.JSONDecodeError as error:
            raise UsageError(f"--json is not valid JSON: {error}") from error
        return json_body.encode(), "application/json"
    if form is not None:
        fields = [_split_pair(item, "=", "--form") for item in form]
        return urlencode(fields).encode(), "application/x-www-form-urlencoded"
    return None, None


def _decoded(body: bytes, encoding: str) -> bytes:
    if not encoding or not body:
        return body
    if (decode := DECODERS.get(encoding)) is None:
        raise http.client.HTTPException(f"the reply is {encoding}-encoded, which GAIA cannot read")
    return decode(body)


def _auth_config(env: Mapping[str, str]) -> _AuthConfig:
    # Any non-https default fails one check.
    base = urlsplit(env.get(BASE_URL_ENV, ""))  # pragma: no mutate
    if base.scheme != "https" or not base.hostname or base.username or base.password:
        raise UsageError(f"{BASE_URL_ENV} must be an https URL with a host")
    if base.query or base.fragment:
        raise UsageError(f"{BASE_URL_ENV} may not carry a query or fragment")
    try:
        # Any default is not JSON, so a missing value reads as unset.
        auth: Auth = json.loads(env.get(AUTH_ENV, ""))  # pragma: no mutate
    except json.JSONDecodeError as error:
        raise UsageError(f"{AUTH_ENV} is not set to the credential's JSON") from error
    if not (auth["headers"] or auth["query"]):
        raise UsageError(f"{AUTH_ENV} carries no header or query to authenticate with")
    if not all(_is_printable_ascii(name + value) for name, value in auth["headers"].items()):
        raise UsageError(f"{AUTH_ENV} headers must be printable ASCII")
    return _AuthConfig(
        host=base.hostname,
        port=base.port,
        base_url=base.geturl().rstrip("/"),
        base_path=base.path.rstrip("/"),
        headers=auth["headers"],
        query=auth["query"],
    )


def _check_relative_to_base(path: str, auth: _AuthConfig) -> None:
    """Refuse a path that restarts base_url's own prefix, which would double it in the target."""
    prefix = auth.base_path.partition("/")[2].partition("/")[0]
    if prefix and path.removeprefix("/").partition("/")[0] == prefix:
        raise UsageError(
            f"path {path} repeats /{prefix}: paths are relative to {auth.base_url}, "
            "so write the part after it"
        )


def _check_path(path: str) -> None:
    """Refuse any path that could name another host, carry a query, or smuggle bytes."""
    if not path.startswith("/") or path.startswith("//"):
        raise UsageError("path must start with a single /")
    if "://" in path or "\\" in path:
        raise UsageError("path may not contain :// or a backslash")
    if "@" in path.split("/", 2)[1]:  # pragma: no mutate — only [1] is read
        raise UsageError("path may not contain @ in its first segment")
    if not _is_printable_ascii(path) or " " in path or "?" in path or "#" in path:
        raise UsageError("path must be printable ASCII (percent-encode the rest), without ? or #")


def _is_printable_ascii(text: str) -> bool:
    return all(0x20 <= ord(ch) < 0x7F for ch in text)


def _split_pair(item: str, sep: str, flag: str) -> tuple[str, str]:
    key, found, value = item.partition(sep)
    if not found or not key.strip():
        raise UsageError(f"{flag} takes NAME{sep}VALUE, got {item!r}")
    return key.strip(), value


def _connection(request: PreparedRequest, proxy_url: str | None) -> http.client.HTTPSConnection:
    """Connect to the host, or tunnel through the runner's egress proxy when one is set."""
    # Pinned to the verified default context, so dropping it changes nothing a test can see.
    context = ssl.create_default_context()  # pragma: no mutate
    # The pinned context equals http.client's default, so its mutants (and an unreachable empty
    # proxy host: docker_egress always sets one) are equivalent.
    if not proxy_url:
        return http.client.HTTPSConnection(  # pragma: no mutate
            request.host, request.port, timeout=REQUEST_TIMEOUT_SECONDS, context=context
        )
    proxy = urlsplit(proxy_url)
    connection = http.client.HTTPSConnection(  # pragma: no mutate
        proxy.hostname or "", proxy.port, timeout=REQUEST_TIMEOUT_SECONDS, context=context
    )
    connection.set_tunnel(request.host, request.port)
    return connection


def send(request: PreparedRequest) -> int:
    """Send the request, print the body and status, and return the exit code."""
    connection = _connection(request, os.environ.get(PROXY_ENV))
    try:
        connection.request(request.method, request.target, request.body, dict(request.headers))
        response = connection.getresponse()
        body = _decoded(response.read(), response.headers.get("Content-Encoding", "").lower())
    except (OSError, EOFError, zlib.error, http.client.HTTPException) as error:
        print(f"request failed: {error}", file=sys.stderr)
        return EXIT_NO_RESPONSE
    finally:
        connection.close()
    sys.stdout.buffer.write(body)
    sys.stdout.flush()
    print(f"HTTP {response.status}", file=sys.stderr)
    return EXIT_OK if 200 <= response.status < 300 else EXIT_HTTP_ERROR


def main(argv: Sequence[str]) -> int:
    """Run one REST call from the command line."""
    try:
        request = build_request(argv, os.environ)
    except UsageError as error:
        print(f"gaia_rest.py: {error}", file=sys.stderr)
        return EXIT_USAGE
    return send(request)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
