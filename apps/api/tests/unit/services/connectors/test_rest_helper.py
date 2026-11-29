"""The REST helper run as the runner runs it, against a local HTTPS server that records every request."""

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
    AUTH_HEADER_ENV,
    AUTH_QUERY_ENV,
    AUTH_TEMPLATE_ENV,
    BASE_URL_ENV,
    PROXY_ENV,
    SECRET_ENV,
)

_SECRET = "sk-live-0123456789"  # pragma: allowlist secret
_LOCALHOST = "127.0.0.1"
_HELPER_ENV = (AUTH_HEADER_ENV, AUTH_QUERY_ENV, AUTH_TEMPLATE_ENV, BASE_URL_ENV, SECRET_ENV)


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

    def _run(*args: str, auth: dict[str, str] | None = None, proxy: str | None = None) -> _Ran:
        for name in (*_HELPER_ENV, PROXY_ENV, PROXY_ENV.lower()):
            monkeypatch.delenv(name, raising=False)
        if proxy is not None:
            monkeypatch.setenv(PROXY_ENV, proxy)
        for name, value in _env(server, auth).items():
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
    ran = run("GET", "/user", proxy=proxy.url)

    assert ran.returncode == 0, ran.stderr
    port = server.base_url.split(":")[2].split("/")[0]
    assert proxy.connects == [f"CONNECT {_LOCALHOST}:{port}"]
    assert [s.headers["Authorization"] for s in server.seen] == [f"Bearer {_SECRET}"]
