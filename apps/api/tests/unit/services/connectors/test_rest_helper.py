"""The REST helper run as the runner runs it, with the env GAIA's binding gives it, against a local HTTPS server."""

import base64
from collections.abc import Callable, Iterator
import contextlib
from dataclasses import dataclass, field
import datetime
import gzip
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import json
from pathlib import Path
import socket
import ssl
import subprocess
import sys
import threading
from typing import Any
import zlib

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
import pytest

from app.models.connector_credentials import (
    KeyCredential,
)
from app.models.connector_models import ConnectorSpec
from app.services.connectors.binding import bind
from app.services.connectors.rest_helper import REST_HELPER_SOURCE
from app.services.connectors.scripts import gaia_rest
from app.services.connectors.scripts.gaia_rest import AUTH_ENV, BASE_URL_ENV, PROXY_ENV
from tests.connector_factories import make_connector_spec

_SECRET = "sk-live-0123456789"  # pragma: allowlist secret
_LOCALHOST = "127.0.0.1"
_RESEND = make_connector_spec("rest")
_ALGOLIA = make_connector_spec("rest_account")
_ALGOLIA_VALUES = {"app_id": "LATENCY", "api_key": _SECRET}


_ENCODERS: dict[str, Callable[[bytes], bytes]] = {
    "gzip": gzip.compress,
    "deflate": zlib.compress,
    # Named but not applied: what a broken server sends.
    "br": lambda payload: payload,
}


def _rest_key(**binding: Any) -> ConnectorSpec:
    key = {"kind": "key", "fields": [{"name": "api_key", "label": "k"}], **binding}
    return make_connector_spec("rest", auth=[key])


_QUERY_AUTH = _rest_key(query={"api_key": "{api_key}"})


@dataclass
class _Seen:
    method: str
    path: str
    headers: dict[str, str]
    body: bytes


@dataclass
class _Server:
    base_url: str
    cert_file: Path
    seen: list[_Seen] = field(default_factory=list)


def _self_signed(tmp_path: Path) -> tuple[Path, Path]:
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, _LOCALHOST)])
    now = datetime.datetime.now(datetime.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(hours=1))
        .add_extension(
            x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address(_LOCALHOST))]),
            critical=False,
        )
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    cert_file, key_file = tmp_path / "cert.pem", tmp_path / "key.pem"
    cert_file.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_file.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return cert_file, key_file


@pytest.fixture
def server(tmp_path: Path) -> Iterator[_Server]:
    cert_file, key_file = _self_signed(tmp_path)
    seen: list[_Seen] = []

    class Handler(BaseHTTPRequestHandler):
        def _answer(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            seen.append(_Seen(self.command, self.path, dict(self.headers), self.rfile.read(length)))
            if self.path.startswith("/v1/redirect"):
                self.send_response(302)
                self.send_header("Location", "https://evil.example.org/steal")
                self.end_headers()
                return
            status = 404 if self.path.startswith("/v1/missing") else 200
            status = 300 if self.path.startswith("/v1/choices") else status
            payload = json.dumps({"path": self.path}).encode()
            self.send_response(status)
            encoding = self.path.removeprefix("/v1/encoded/")
            if encoding in _ENCODERS:
                payload = _ENCODERS[encoding](payload)
                self.send_header("Content-Encoding", encoding)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        do_GET = do_POST = do_DELETE = _answer

        def log_message(self, *args: object) -> None:
            del args

    httpd = ThreadingHTTPServer((_LOCALHOST, 0), Handler)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert_file, key_file)
    httpd.socket = context.wrap_socket(httpd.socket, server_side=True)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield _Server(f"https://{_LOCALHOST}:{httpd.server_address[1]}/v1", cert_file, seen)
    finally:
        httpd.shutdown()
        httpd.server_close()


@dataclass(frozen=True)
class _Ran:
    returncode: int
    stdout: str
    stderr: str


def _env(server: _Server, spec: ConnectorSpec, values: dict[str, str] | None) -> dict[str, str]:
    """Return the env bind() gives spec's key, pointed at the local server and trusting its cert."""
    bound = bind(spec, KeyCredential(values=values or {"api_key": _SECRET}))
    return {
        **bound.env,
        BASE_URL_ENV: server.base_url,
        "SSL_CERT_FILE": str(server.cert_file),
    }


@pytest.fixture
def run(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], server: _Server
) -> Callable[..., _Ran]:
    """Run the helper's main in this process, with only the env the runner gives it."""

    def _run(
        *args: str,
        spec: ConnectorSpec = _RESEND,
        values: dict[str, str] | None = None,
        **env: str | None,
    ) -> _Ran:
        """Run with the bound env; a keyword sets (or, as None, unsets) one more variable."""
        for name in (BASE_URL_ENV, AUTH_ENV, PROXY_ENV, PROXY_ENV.lower()):
            monkeypatch.delenv(name, raising=False)
        for name, value in {**_env(server, spec, values), **env}.items():
            if value is None:
                monkeypatch.delenv(name, raising=False)
            else:
                monkeypatch.setenv(name, value)
        returncode = gaia_rest.main(list(args))
        out, err = capsys.readouterr()
        return _Ran(returncode, out, err)

    return _run


def test_the_shipped_source_runs_standalone_as_the_runner_runs_it(
    tmp_path: Path, server: _Server
) -> None:
    helper = tmp_path / "gaia_rest.py"
    helper.write_text(REST_HELPER_SOURCE)

    ran = subprocess.run(
        [sys.executable, "-I", str(helper), "GET", "/user"],
        env=_env(server, _RESEND, None),
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )

    assert ran.returncode == 0, ran.stderr
    assert json.loads(ran.stdout) == {"path": "/v1/user"}
    assert ran.stderr == "HTTP 200\n"


def test_a_get_sends_the_key_in_the_auth_header_and_prints_the_body(
    run: Callable[..., _Ran], server: _Server
) -> None:
    ran = run("GET", "/user", "--query", "per_page=5")

    assert ran.returncode == 0, ran.stderr
    assert json.loads(ran.stdout) == {"path": "/v1/user?per_page=5"}
    assert ran.stderr == "HTTP 200\n"
    assert [s.headers["Authorization"] for s in server.seen] == [f"Bearer {_SECRET}"]


def test_basic_auth_sends_its_two_fields_base64_encoded(
    run: Callable[..., _Ran], server: _Server
) -> None:
    spec = make_connector_spec(
        "rest",
        auth=[
            {
                "kind": "key",
                "fields": [
                    {"name": "account_sid", "label": "SID", "input": "text"},
                    {"name": "auth_token", "label": "Token"},
                ],
                "basic": {"username": "{account_sid}", "password": "{auth_token}"},
            }
        ],
    )

    ran = run("GET", "/user", spec=spec, values={"account_sid": "AC123", "auth_token": _SECRET})

    assert ran.returncode == 0, ran.stderr
    expected = base64.b64encode(f"AC123:{_SECRET}".encode()).decode()
    assert [s.headers["Authorization"] for s in server.seen] == [f"Basic {expected}"]


def test_two_fields_go_in_their_own_headers(run: Callable[..., _Ran], server: _Server) -> None:
    ran = run("GET", "/user", spec=_ALGOLIA, values=_ALGOLIA_VALUES)

    assert ran.returncode == 0, ran.stderr
    (seen,) = server.seen
    assert seen.headers["X-Algolia-API-Key"] == _SECRET
    assert seen.headers["X-Algolia-Application-Id"] == "LATENCY"


def test_an_auth_header_cannot_be_set_by_the_call(
    run: Callable[..., _Ran], server: _Server
) -> None:
    ran = run(
        "GET",
        "/user",
        "--header",
        "X-Algolia-Application-Id:OTHER",
        spec=_ALGOLIA,
        values=_ALGOLIA_VALUES,
    )

    assert (ran.returncode, ran.stderr) == (
        2,
        "gaia_rest.py: --header may not set X-Algolia-Application-Id\n",
    )
    assert server.seen == []


def test_query_auth_puts_the_key_in_its_parameter_not_a_header(
    run: Callable[..., _Ran], server: _Server
) -> None:
    ran = run("GET", "/user", spec=_QUERY_AUTH)

    assert ran.returncode == 0, ran.stderr
    (seen,) = server.seen
    assert seen.path == f"/v1/user?api_key={_SECRET}"
    assert "Authorization" not in seen.headers


def test_a_json_body_is_sent_with_its_content_type(
    run: Callable[..., _Ran], server: _Server
) -> None:
    ran = run("post", "/items", "--json", '{"name": "x"}')

    assert ran.returncode == 0, ran.stderr
    (seen,) = server.seen
    assert (seen.method, seen.body) == ("POST", b'{"name": "x"}')
    assert seen.headers["Content-Type"] == "application/json"


def test_a_call_may_name_its_own_json_content_type(
    run: Callable[..., _Ran], server: _Server
) -> None:
    ran = run("POST", "/items", "--json", "{}", "--header", "content-type:application/vnd.api+json")

    assert ran.returncode == 0, ran.stderr
    (seen,) = server.seen
    sent = [value for name, value in seen.headers.items() if name.lower() == "content-type"]
    assert sent == ["application/vnd.api+json"]


def test_form_fields_are_sent_url_encoded_and_repeat(
    run: Callable[..., _Ran], server: _Server
) -> None:
    ran = run("POST", "/items", "--form", "To=+1 555", "--form", "Body=a=b&c", "--form", "To=x")

    assert ran.returncode == 0, ran.stderr
    (seen,) = server.seen
    assert seen.body == b"To=%2B1+555&Body=a%3Db%26c&To=x"
    assert seen.headers["Content-Type"] == "application/x-www-form-urlencoded"


# Mailchimp gzips every reply, whatever Accept-Encoding asked for.
@pytest.mark.parametrize("encoding", ["gzip", "deflate"])
def test_a_reply_compressed_unasked_is_printed_decoded(
    run: Callable[..., _Ran], encoding: str
) -> None:
    ran = run("GET", f"/encoded/{encoding}")

    assert ran.returncode == 0, ran.stderr
    assert json.loads(ran.stdout) == {"path": f"/v1/encoded/{encoding}"}


def test_a_reply_in_an_encoding_the_helper_cannot_read_says_so(run: Callable[..., _Ran]) -> None:
    ran = run("GET", "/encoded/br")

    assert (ran.returncode, ran.stdout) == (1, "")
    assert ran.stderr == "request failed: the reply is br-encoded, which GAIA cannot read\n"


def test_an_http_error_exits_22_with_its_body_and_status(
    run: Callable[..., _Ran], server: _Server
) -> None:
    ran = run("GET", "/missing")

    assert ran.returncode == 22
    assert json.loads(ran.stdout) == {"path": "/v1/missing"}
    assert ran.stderr == "HTTP 404\n"


def test_a_redirect_is_never_followed_so_the_key_cannot_follow_it(
    run: Callable[..., _Ran], server: _Server
) -> None:
    ran = run("GET", "/redirect")

    assert ran.returncode == 22
    assert ran.stderr == "HTTP 302\n"
    assert len(server.seen) == 1


@pytest.mark.parametrize(
    "path",
    [
        "user",
        "//evil.example.org/x",
        "/https://evil.example.org/x",
        "/a\\b",
        "/@evil.example.org",
        "/user?token=x",
        "/user#frag",
        "/user name",
        "/user\r\nHost: evil.example.org",
        "/ünïcode",
    ],
)
def test_a_path_that_could_escape_the_base_host_is_refused_before_any_request(
    run: Callable[..., _Ran], server: _Server, path: str
) -> None:
    ran = run("GET", path)

    assert ran.returncode == 2
    assert ran.stdout == ""
    assert server.seen == []


@pytest.mark.parametrize(
    "header",
    ["Authorization: Bearer other", "authorization:x", "Host: evil.example.org", "Cookie: a=b"],
)
def test_a_header_that_overrides_auth_or_host_is_refused(
    run: Callable[..., _Ran], server: _Server, header: str
) -> None:
    ran = run("GET", "/user", "--header", header)

    assert ran.returncode == 2
    assert server.seen == []


def test_a_custom_auth_header_cannot_be_overridden_either(
    run: Callable[..., _Ran], server: _Server
) -> None:
    ran = run(
        "GET",
        "/user",
        "--header",
        "X-Api-Key: mine",
        spec=_rest_key(headers={"X-API-Key": "{api_key}"}),
    )

    assert ran.returncode == 2
    assert server.seen == []


def test_the_auth_query_parameter_cannot_be_set_by_the_caller(
    run: Callable[..., _Ran], server: _Server
) -> None:
    ran = run("GET", "/user", "--query", "api_key=x", spec=_QUERY_AUTH)

    assert ran.returncode == 2
    assert server.seen == []


@pytest.mark.parametrize(
    "args",
    [
        ("TRACE", "/user"),
        ("GET",),
        ("GET", "/user", "--json", "{not json"),
        ("GET", "/user", "--query", "novalue"),
        ("POST", "/user", "--form", "novalue"),
        ("POST", "/user", "--form", "a=b", "--json", "{}"),
        ("GET", "/user", "--unknown"),
    ],
)
def test_a_malformed_call_is_a_usage_error(
    run: Callable[..., _Ran], server: _Server, args: tuple[str, ...]
) -> None:
    ran = run(*args)

    assert ran.returncode == 2
    assert server.seen == []


@pytest.mark.parametrize(
    "base_url",
    ["http://127.0.0.1:1/v1", "https://user:pw@127.0.0.1:1/v1", "https://127.0.0.1:1/v1?x=1", ""],
)
def test_a_base_url_that_is_not_plain_https_is_refused(
    run: Callable[..., _Ran], server: _Server, base_url: str
) -> None:
    server.base_url = base_url

    ran = run("GET", "/user")

    assert ran.returncode == 2
    assert server.seen == []


@pytest.mark.parametrize("auth", ["", "not json", json.dumps({"headers": {}, "query": {}})])
def test_a_call_with_no_credential_to_send_is_a_usage_error(
    run: Callable[..., _Ran], server: _Server, auth: str
) -> None:
    ran = run("GET", "/user", **{AUTH_ENV: auth})

    assert ran.returncode == 2
    assert server.seen == []


def test_an_unreachable_host_exits_1(run: Callable[..., _Ran], server: _Server) -> None:
    server.base_url = "https://127.0.0.1:9/v1"

    ran = run("GET", "/user")

    assert ran.returncode == 1
    assert ran.stderr.startswith("request failed: ")


@dataclass
class _Proxy:
    url: str
    connects: list[str] = field(default_factory=list)


def _pipe(source: socket.socket, sink: socket.socket) -> None:
    with contextlib.suppress(OSError):
        while data := source.recv(65536):
            sink.sendall(data)
    with contextlib.suppress(OSError):
        sink.shutdown(socket.SHUT_WR)


@pytest.fixture
def proxy() -> Iterator[_Proxy]:
    """Serve a CONNECT-only forward proxy, as the runner's egress proxy is, recording each target."""
    listener = socket.create_server((_LOCALHOST, 0))
    seen = _Proxy(f"http://{_LOCALHOST}:{listener.getsockname()[1]}")

    def serve() -> None:
        with contextlib.suppress(OSError):
            while True:
                client, _ = listener.accept()
                head = b""
                while b"\r\n\r\n" not in head:
                    head += client.recv(4096)
                method, target, _ = head.split(b"\r\n", 1)[0].decode().split(" ")
                seen.connects.append(f"{method} {target}")
                host, port = target.rsplit(":", 1)
                upstream = socket.create_connection((host, int(port)))
                client.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n")
                threading.Thread(target=_pipe, args=(upstream, client), daemon=True).start()
                threading.Thread(target=_pipe, args=(client, upstream), daemon=True).start()

    threading.Thread(target=serve, daemon=True).start()
    try:
        yield seen
    finally:
        listener.close()


def test_with_a_runner_proxy_the_request_tunnels_to_the_base_host_only(
    run: Callable[..., _Ran], server: _Server, proxy: _Proxy
) -> None:
    ran = run("GET", "/user", **{PROXY_ENV: proxy.url})

    assert ran.returncode == 0, ran.stderr
    port = server.base_url.split(":")[2].split("/")[0]
    assert proxy.connects == [f"CONNECT {_LOCALHOST}:{port}"]
    assert [s.headers["Authorization"] for s in server.seen] == [f"Bearer {_SECRET}"]


@pytest.mark.parametrize(
    ("args", "spec", "env", "message"),
    [
        (
            ("TRACE", "/u"),
            _RESEND,
            {},
            "method must be one of GET, HEAD, POST, PUT, PATCH, DELETE, OPTIONS",
        ),
        (("GET",), _RESEND, {}, "the following arguments are required: path"),
        (("GET", "/u", "-h"), _RESEND, {}, "unrecognized arguments: -h"),
        (("GET", "/u", "--query", "x"), _RESEND, {}, "--query takes NAME=VALUE, got 'x'"),
        (("GET", "/u", "--header", "x"), _RESEND, {}, "--header takes NAME:VALUE, got 'x'"),
        (("GET", "/u", "--header", "Host: e"), _RESEND, {}, "--header may not set Host"),
        (
            ("GET", "/u", "--header", "X-A: café"),
            _RESEND,
            {},
            "--header names and values must be printable ASCII",
        ),
        (
            ("GET", "/u", "--header", "X-A: \x7f"),
            _RESEND,
            {},
            "--header names and values must be printable ASCII",
        ),
        (
            ("GET", "/u", "--json", "{x"),
            _RESEND,
            {},
            "--json is not valid JSON: Expecting property name enclosed in double quotes: "
            "line 1 column 2 (char 1)",
        ),
        (
            ("GET", "/u", "--query", "api_key=x"),
            _QUERY_AUTH,
            {},
            "--query may not set the auth parameter api_key",
        ),
        (("GET", "u"), _RESEND, {}, "path must start with a single /"),
        (("GET", "/a\\b"), _RESEND, {}, "path may not contain :// or a backslash"),
        (("GET", "/a@b/c/d"), _RESEND, {}, "path may not contain @ in its first segment"),
        (
            ("GET", "/u?x"),
            _RESEND,
            {},
            "path must be printable ASCII (percent-encode the rest), without ? or #",
        ),
        (
            ("GET", "/u"),
            _RESEND,
            {BASE_URL_ENV: None},
            "GAIA_CONNECTOR_BASE_URL must be an https URL with a host",
        ),
        (
            ("GET", "/u"),
            _RESEND,
            {BASE_URL_ENV: "https://127.0.0.1:1/v1#top"},
            "GAIA_CONNECTOR_BASE_URL may not carry a query or fragment",
        ),
        (
            ("GET", "/u"),
            _RESEND,
            {AUTH_ENV: None},
            "GAIA_CONNECTOR_AUTH is not set to the credential's JSON",
        ),
        (
            ("GET", "/u"),
            _RESEND,
            {AUTH_ENV: json.dumps({"headers": {}, "query": {}})},
            "GAIA_CONNECTOR_AUTH carries no header or query to authenticate with",
        ),
        (
            ("GET", "/u"),
            _RESEND,
            {AUTH_ENV: json.dumps({"headers": {"X-Key": "café"}, "query": {}})},
            "GAIA_CONNECTOR_AUTH headers must be printable ASCII",
        ),
    ],
)
def test_a_refused_call_tells_the_agent_exactly_why(
    run: Callable[..., _Ran],
    server: _Server,
    args: tuple[str, ...],
    spec: ConnectorSpec,
    env: dict[str, str | None],
    message: str,
) -> None:
    ran = run(*args, spec=spec, **env)

    assert (ran.returncode, ran.stdout, ran.stderr) == (2, "", f"gaia_rest.py: {message}\n")
    assert server.seen == []


@pytest.mark.parametrize(
    "base_url", ["https://u@127.0.0.1:1/v1", "https:///v1", "https://127.0.0.1:1/v1#x"]
)
def test_a_base_url_with_a_user_no_host_or_a_fragment_is_refused(
    run: Callable[..., _Ran], base_url: str
) -> None:
    assert run("GET", "/u", **{BASE_URL_ENV: base_url}).returncode == 2


def test_a_get_sends_the_helpers_own_headers_and_no_body(
    run: Callable[..., _Ran], server: _Server
) -> None:
    assert run("GET", "/user").returncode == 0

    (seen,) = server.seen
    assert (seen.headers["Accept"], seen.headers["User-Agent"]) == (
        "application/json",
        "gaia-connector",
    )
    assert "Content-Length" not in seen.headers


def test_every_custom_header_is_sent_with_its_value_after_the_first_colon(
    run: Callable[..., _Ran], server: _Server
) -> None:
    ran = run("GET", "/user", "--header", "X-One: a b", "--header", "X-Two: t:1")

    assert ran.returncode == 0, ran.stderr
    (seen,) = server.seen
    assert (seen.headers["X-One"], seen.headers["X-Two"]) == ("a b", "t:1")


def test_query_auth_still_allows_a_custom_header(run: Callable[..., _Ran], server: _Server) -> None:
    ran = run("GET", "/user", "--header", "X-Trace: 1", spec=_QUERY_AUTH)

    assert ran.returncode == 0, ran.stderr
    assert server.seen[0].headers["X-Trace"] == "1"


def test_a_base_url_with_a_trailing_slash_joins_the_path_once(
    run: Callable[..., _Ran], server: _Server
) -> None:
    ran = run("GET", "/user", **{BASE_URL_ENV: f"{server.base_url}/"})

    assert ran.returncode == 0, ran.stderr
    assert server.seen[0].path == "/v1/user"


def test_only_trailing_slashes_are_trimmed_from_the_base_path(
    run: Callable[..., _Ran], server: _Server
) -> None:
    ran = run("GET", "/user", **{BASE_URL_ENV: f"{server.base_url}/vX/"})

    assert ran.returncode == 0, ran.stderr
    assert server.seen[0].path == "/v1/vX/user"


@pytest.mark.parametrize(
    ("base_path", "path", "prefix"),
    [
        ("/v1", "/v1/user", "v1"),
        ("/v1/", "/v1/user", "v1"),
        ("/vX/", "/vX/user", "vX"),
        ("/api/v1", "/api/v2/query", "api"),
        ("/api/v1", "/api", "api"),
    ],
)
def test_a_path_that_repeats_the_base_prefix_is_refused_not_doubled(
    run: Callable[..., _Ran], server: _Server, base_path: str, path: str, prefix: str
) -> None:
    host = server.base_url.removesuffix("/v1")
    ran = run("POST", path, **{BASE_URL_ENV: f"{host}{base_path}"})

    assert ran.returncode == 2
    assert ran.stderr == (
        f"gaia_rest.py: path {path} repeats /{prefix}: paths are relative to "
        f"{host}{base_path.rstrip('/')}, so write the part after it\n"
    )
    assert server.seen == []


def test_a_path_that_only_starts_like_the_base_prefix_is_joined(
    run: Callable[..., _Ran], server: _Server
) -> None:
    ran = run("GET", "/v1beta/user")

    assert ran.returncode == 0, ran.stderr
    assert server.seen[0].path == "/v1/v1beta/user"


def test_a_300_is_an_http_error(run: Callable[..., _Ran]) -> None:
    ran = run("GET", "/choices")

    assert (ran.returncode, ran.stderr) == (22, "HTTP 300\n")


@pytest.fixture
def silent() -> Iterator[str]:
    """Accept connections and never answer, as a stalled host or proxy does."""
    listener = socket.create_server((_LOCALHOST, 0))
    try:
        yield f"{_LOCALHOST}:{listener.getsockname()[1]}"
    finally:
        listener.close()


@pytest.mark.parametrize("via_proxy", [False, True])
def test_a_host_or_proxy_that_never_answers_times_out_as_no_response(
    run: Callable[..., _Ran], monkeypatch: pytest.MonkeyPatch, silent: str, via_proxy: bool
) -> None:
    monkeypatch.setattr(gaia_rest, "REQUEST_TIMEOUT_SECONDS", 0.3)
    env = {PROXY_ENV: f"http://{silent}"} if via_proxy else {BASE_URL_ENV: f"https://{silent}/v1"}

    ran = run("GET", "/user", **env)

    assert ran.returncode == 1
    assert ran.stderr.startswith("request failed: ")


@pytest.mark.parametrize(
    ("proxy_url", "dialled"),
    [(None, ("api.resend.com", 8443)), ("http://proxy.internal:3128", ("proxy.internal", 3128))],
)
def test_a_connection_dials_the_host_or_tunnels_through_the_proxy_with_the_timeout(
    proxy_url: str | None, dialled: tuple[str, int]
) -> None:
    request = gaia_rest.PreparedRequest("GET", "api.resend.com", 8443, "/emails", {}, None)

    connection = gaia_rest._connection(request, proxy_url)

    assert (connection.host, connection.port, connection.timeout) == (
        *dialled,
        gaia_rest.REQUEST_TIMEOUT_SECONDS,
    )
