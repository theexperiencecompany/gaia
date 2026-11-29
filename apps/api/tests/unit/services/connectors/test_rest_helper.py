"""The REST helper run as the runner runs it, against a local HTTPS server that records every request."""

import base64
from collections.abc import Callable, Iterator
import contextlib
from dataclasses import dataclass, field
import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import json
from pathlib import Path
import socket
import ssl
import subprocess
import sys
import threading

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
import pytest

from app.services.connectors.rest_helper import REST_HELPER_SOURCE
from app.services.connectors.scripts import gaia_rest
from app.services.connectors.scripts.gaia_rest import (
    ACCOUNT_HEADER_ENV,
    AUTH_HEADER_ENV,
    AUTH_QUERY_ENV,
    AUTH_TEMPLATE_ENV,
    BASE_URL_ENV,
    PROXY_ENV,
    SECRET_ENV,
)

_SECRET = "sk-live-0123456789"  # pragma: allowlist secret
_LOCALHOST = "127.0.0.1"
_HELPER_ENV = (
    ACCOUNT_HEADER_ENV,
    AUTH_HEADER_ENV,
    AUTH_QUERY_ENV,
    AUTH_TEMPLATE_ENV,
    BASE_URL_ENV,
    SECRET_ENV,
)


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


def _env(server: _Server, auth: dict[str, str] | None) -> dict[str, str]:
    return {
        BASE_URL_ENV: server.base_url,
        SECRET_ENV: _SECRET,
        AUTH_TEMPLATE_ENV: "Bearer {secret}",
        "SSL_CERT_FILE": str(server.cert_file),
        **(auth if auth is not None else {AUTH_HEADER_ENV: "Authorization"}),
    }


@pytest.fixture
def run(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], server: _Server
) -> Callable[..., _Ran]:
    """Run the helper's main in this process, with only the env the runner gives it."""

    def _run(*args: str, auth: dict[str, str] | None = None, **env: str | None) -> _Ran:
        """Run with the server's env; a keyword sets (or, as None, unsets) one more variable."""
        for name in (*_HELPER_ENV, PROXY_ENV, PROXY_ENV.lower()):
            monkeypatch.delenv(name, raising=False)
        for name, value in {**_env(server, auth), **env}.items():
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
        env=_env(server, None),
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
    assert ran.stderr.strip() == "HTTP 200"
    assert [s.headers["Authorization"] for s in server.seen] == [f"Bearer {_SECRET}"]


def test_a_basic_auth_template_sends_the_pasted_user_and_password_base64_encoded(
    run: Callable[..., _Ran], server: _Server
) -> None:
    auth = {AUTH_HEADER_ENV: "Authorization", AUTH_TEMPLATE_ENV: "Basic {secret_base64}"}

    ran = run("GET", "/user", auth=auth)

    assert ran.returncode == 0, ran.stderr
    expected = base64.b64encode(_SECRET.encode()).decode()
    assert [s.headers["Authorization"] for s in server.seen] == [f"Basic {expected}"]


_ACCOUNT_AUTH = {
    AUTH_HEADER_ENV: "X-Algolia-API-Key",
    AUTH_TEMPLATE_ENV: "{secret_password}",
    ACCOUNT_HEADER_ENV: "X-Algolia-Application-Id",
}


def test_a_two_part_key_sends_its_account_half_and_key_half_in_their_own_headers(
    run: Callable[..., _Ran], server: _Server
) -> None:
    ran = run("GET", "/user", auth=_ACCOUNT_AUTH, **{SECRET_ENV: f"LATENCY:{_SECRET}"})

    assert ran.returncode == 0, ran.stderr
    (seen,) = server.seen
    assert seen.headers["X-Algolia-API-Key"] == _SECRET
    assert seen.headers["X-Algolia-Application-Id"] == "LATENCY"


def test_a_two_part_key_splits_at_its_first_colon_so_the_key_half_may_hold_more(
    run: Callable[..., _Ran], server: _Server
) -> None:
    ran = run("GET", "/user", auth=_ACCOUNT_AUTH, **{SECRET_ENV: f"LATENCY:{_SECRET}:x"})

    assert ran.returncode == 0, ran.stderr
    (seen,) = server.seen
    assert seen.headers["X-Algolia-Application-Id"] == "LATENCY"
    assert seen.headers["X-Algolia-API-Key"] == f"{_SECRET}:x"


def test_the_account_header_cannot_be_set_by_the_call(
    run: Callable[..., _Ran], server: _Server
) -> None:
    ran = run(
        "GET",
        "/user",
        "--header",
        "X-Algolia-Application-Id:OTHER",
        auth=_ACCOUNT_AUTH,
        **{SECRET_ENV: f"LATENCY:{_SECRET}"},
    )

    assert ran.returncode == 2
    assert server.seen == []


def test_query_auth_puts_the_key_in_its_parameter_not_a_header(
    run: Callable[..., _Ran], server: _Server
) -> None:
    ran = run("GET", "/user", auth={AUTH_QUERY_ENV: "api_key"})

    assert ran.returncode == 0, ran.stderr
    (seen,) = server.seen
    assert seen.path == "/v1/user?api_key=Bearer+sk-live-0123456789"
    assert "Authorization" not in seen.headers


def test_a_json_body_is_sent_with_its_content_type(
    run: Callable[..., _Ran], server: _Server
) -> None:
    ran = run("post", "/items", "--json", '{"name": "x"}')

    assert ran.returncode == 0, ran.stderr
    (seen,) = server.seen
    assert (seen.method, seen.body) == ("POST", b'{"name": "x"}')
    assert seen.headers["Content-Type"] == "application/json"


def test_an_http_error_exits_22_with_its_body_and_status(
    run: Callable[..., _Ran], server: _Server
) -> None:
    ran = run("GET", "/missing")

    assert ran.returncode == 22
    assert json.loads(ran.stdout) == {"path": "/v1/missing"}
    assert ran.stderr.strip() == "HTTP 404"


def test_a_redirect_is_never_followed_so_the_key_cannot_follow_it(
    run: Callable[..., _Ran], server: _Server
) -> None:
    ran = run("GET", "/redirect")

    assert ran.returncode == 22
    assert ran.stderr.strip() == "HTTP 302"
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
        auth={AUTH_HEADER_ENV: "X-API-Key"},
    )

    assert ran.returncode == 2
    assert server.seen == []


def test_the_auth_query_parameter_cannot_be_set_by_the_caller(
    run: Callable[..., _Ran], server: _Server
) -> None:
    ran = run("GET", "/user", "--query", "api_key=x", auth={AUTH_QUERY_ENV: "api_key"})

    assert ran.returncode == 2
    assert server.seen == []


@pytest.mark.parametrize(
    "args",
    [
        ("TRACE", "/user"),
        ("GET",),
        ("GET", "/user", "--json", "{not json"),
        ("GET", "/user", "--query", "novalue"),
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


def test_both_or_neither_auth_slot_is_a_usage_error(
    run: Callable[..., _Ran], server: _Server
) -> None:
    both = run(
        "GET",
        "/user",
        auth={AUTH_HEADER_ENV: "Authorization", AUTH_QUERY_ENV: "api_key"},
    )
    neither = run("GET", "/user", auth={})

    assert (both.returncode, neither.returncode) == (2, 2)
    assert server.seen == []


def test_an_unreachable_host_exits_1(run: Callable[..., _Ran], server: _Server) -> None:
    server.base_url = "https://127.0.0.1:9/v1"

    ran = run("GET", "/user")

    assert ran.returncode == 1
    assert "request failed" in ran.stderr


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
    ran = run("GET", "/user", HTTPS_PROXY=proxy.url)

    assert ran.returncode == 0, ran.stderr
    port = server.base_url.split(":")[2].split("/")[0]
    assert proxy.connects == [f"CONNECT {_LOCALHOST}:{port}"]
    assert [s.headers["Authorization"] for s in server.seen] == [f"Bearer {_SECRET}"]


_QUERY_AUTH = {AUTH_QUERY_ENV: "api_key"}


@pytest.mark.parametrize(
    ("args", "auth", "env", "message"),
    [
        (
            ("TRACE", "/u"),
            None,
            {},
            "method must be one of GET, HEAD, POST, PUT, PATCH, DELETE, OPTIONS",
        ),
        (("GET",), None, {}, "the following arguments are required: path"),
        (("GET", "/u", "-h"), None, {}, "unrecognized arguments: -h"),
        (("GET", "/u", "--query", "x"), None, {}, "--query takes NAME=VALUE, got 'x'"),
        (("GET", "/u", "--header", "x"), None, {}, "--header takes NAME:VALUE, got 'x'"),
        (("GET", "/u", "--header", "Host: e"), None, {}, "--header may not set Host"),
        (
            ("GET", "/u", "--header", "X-A: café"),
            None,
            {},
            "--header names and values must be printable ASCII",
        ),
        (
            ("GET", "/u", "--header", "X-A: \x7f"),
            None,
            {},
            "--header names and values must be printable ASCII",
        ),
        (
            ("GET", "/u", "--json", "{x"),
            None,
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
        (("GET", "u"), None, {}, "path must start with a single /"),
        (("GET", "/a\\b"), None, {}, "path may not contain :// or a backslash"),
        (("GET", "/a@b/c/d"), None, {}, "path may not contain @ in its first segment"),
        (
            ("GET", "/u?x"),
            None,
            {},
            "path must be printable ASCII (percent-encode the rest), without ? or #",
        ),
        (
            ("GET", "/u"),
            None,
            {BASE_URL_ENV: None},
            "GAIA_CONNECTOR_BASE_URL must be an https URL with a host",
        ),
        (
            ("GET", "/u"),
            None,
            {BASE_URL_ENV: "https://127.0.0.1:1/v1#top"},
            "GAIA_CONNECTOR_BASE_URL may not carry a query or fragment",
        ),
        (("GET", "/u"), None, {SECRET_ENV: None}, "GAIA_CONNECTOR_SECRET is not set"),
        (
            ("GET", "/u"),
            {**_ACCOUNT_AUTH, AUTH_TEMPLATE_ENV: "{secret}"},
            {},
            "GAIA_CONNECTOR_SECRET must be ID:SECRET for this connector",
        ),
        (
            ("GET", "/u"),
            {AUTH_HEADER_ENV: "Authorization", AUTH_TEMPLATE_ENV: "{secret_user}"},
            {},
            "GAIA_CONNECTOR_SECRET must be ID:SECRET for this connector",
        ),
        (
            ("GET", "/u"),
            {AUTH_HEADER_ENV: "Authorization", AUTH_TEMPLATE_ENV: "{secret_password}"},
            {},
            "GAIA_CONNECTOR_SECRET must be ID:SECRET for this connector",
        ),
        (
            ("GET", "/u"),
            {},
            {},
            "set exactly one of GAIA_CONNECTOR_AUTH_HEADER or GAIA_CONNECTOR_AUTH_QUERY",
        ),
        (
            ("GET", "/u"),
            None,
            {AUTH_TEMPLATE_ENV: None},
            "GAIA_CONNECTOR_AUTH_TEMPLATE must contain one of {secret}, {secret_base64}, "
            "{secret_user}, {secret_password}",
        ),
    ],
)
def test_a_refused_call_tells_the_agent_exactly_why(
    run: Callable[..., _Ran],
    server: _Server,
    args: tuple[str, ...],
    auth: dict[str, str] | None,
    env: dict[str, str | None],
    message: str,
) -> None:
    ran = run(*args, auth=auth, **env)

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
    ran = run("GET", "/user", "--header", "X-Trace: 1", auth=_QUERY_AUTH)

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
