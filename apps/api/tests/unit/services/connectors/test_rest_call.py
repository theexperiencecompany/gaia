"""A REST call sent for real, with the credential GAIA's binding renders, against a local HTTPS server."""

import asyncio
import base64
from collections.abc import Callable, Iterator
from contextlib import suppress
from dataclasses import dataclass, field, replace
import datetime
from functools import partial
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
import httpx
import pytest

from app.config.settings import settings
from app.constants.connectors import CONNECTOR_RAW_OUTPUT_MAX_BYTES
from app.models.connector_credentials import (
    KeyCredential,
)
from app.models.connector_models import ConnectorSpec
from app.services.connectors.binding import bind
from app.services.connectors.rest_call import (
    RUNNER_ARGV,
    PreparedRequest,
    RestUsageError,
    build_request,
    call_rest,
    runner_env,
    usage_refused,
)
from app.services.connectors.runner import RunOutcome, RunResult
from tests._harness.waits import hold_the_loop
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
        def _drip(self) -> None:
            """Never go quiet, and never finish within a test's deadline."""
            self.send_response(200)
            self.end_headers()
            with suppress(OSError):
                for _ in range(30):
                    self.wfile.write(b".")
                    hold_the_loop(0.1)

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
            if self.path == "/v1/bytes":
                payload = b"ok \xff \xe2\x82"
            if self.path == "/v1/drip":
                self._drip()
                return
            if self.path == "/v1/huge":
                payload = b"x" * (CONNECTOR_RAW_OUTPUT_MAX_BYTES + 10)
            self.send_response(status)
            encoding = self.path.removeprefix("/v1/encoded/")
            if encoding in _ENCODERS:
                payload = _ENCODERS[encoding](payload)
                self.send_header("Content-Encoding", encoding)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            with suppress(OSError):
                self.wfile.write(payload)

        do_GET = do_POST = do_DELETE = _answer

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002 -- the base class names it
            del args

    httpd = ThreadingHTTPServer((_LOCALHOST, 0), Handler)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert_file, key_file)
    httpd.socket = context.wrap_socket(httpd.socket, server_side=True)
    thread = threading.Thread(target=httpd.serve_forever, args=(0.01,), daemon=True)
    thread.start()
    try:
        yield _Server(f"https://{_LOCALHOST}:{httpd.server_address[1]}/v1", cert_file, seen)
    finally:
        httpd.shutdown()
        httpd.server_close()


Run = Callable[..., RunResult]


@pytest.fixture
def run(monkeypatch: pytest.MonkeyPatch, server: _Server) -> Run:
    """Send one call to the local server from this process, on a deployment that may dial its own network."""
    monkeypatch.setattr(settings, "CONNECTOR_SIM_CA_PATH", str(server.cert_file))
    monkeypatch.setattr(settings, "ENV", "development")
    return partial(_run, server, _here)


def _run(
    server: _Server,
    send: Callable[[PreparedRequest, int], RunResult],
    *args: str,
    spec: ConnectorSpec = _RESEND,
    values: dict[str, str] | None = None,
    base_url: str | None = None,
    timeout: int = 10,
) -> RunResult:
    auth = bind(spec, KeyCredential(values=values or {"api_key": _SECRET})).rest
    assert auth is not None
    target = replace(auth, base_url=server.base_url if base_url is None else base_url)
    try:
        return send(build_request(args, target), timeout)
    except RestUsageError as error:
        return usage_refused(error)


def _here(request: PreparedRequest, timeout: int) -> RunResult:
    return asyncio.run(call_rest(request, timeout))


@pytest.fixture(params=["here", "runner"])
def either(request: pytest.FixtureRequest, run: Run, server: _Server) -> Run:
    """Send one call each way a REST call travels: from this process, and as a runner runs it."""

    def in_runner(prepared: PreparedRequest, timeout: int) -> RunResult:
        env = {**runner_env(prepared), "SSL_CERT_FILE": str(server.cert_file)}
        ran = subprocess.run(
            [sys.executable, *RUNNER_ARGV[1:]],
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        outcome = RunOutcome.OK if ran.returncode == 0 else RunOutcome.EXIT_NONZERO
        return RunResult(outcome, ran.returncode, ran.stdout, ran.stderr)

    return run if request.param == "here" else partial(_run, server, in_runner)


def test_a_get_sends_the_key_in_the_auth_header_and_prints_the_body(
    either: Run, server: _Server
) -> None:
    ran = either("GET", "/user", "--query", "per_page=5")

    assert ran.exit_code == 0, ran.stderr
    assert json.loads(ran.stdout) == {"path": "/v1/user?per_page=5"}
    assert ran.stderr == "HTTP 200\n"
    assert [s.headers["Authorization"] for s in server.seen] == [f"Bearer {_SECRET}"]


def test_basic_auth_sends_its_two_fields_base64_encoded(run: Run, server: _Server) -> None:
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

    assert ran.exit_code == 0, ran.stderr
    expected = base64.b64encode(f"AC123:{_SECRET}".encode()).decode()
    assert [s.headers["Authorization"] for s in server.seen] == [f"Basic {expected}"]


def test_two_fields_go_in_their_own_headers(run: Run, server: _Server) -> None:
    ran = run("GET", "/user", spec=_ALGOLIA, values=_ALGOLIA_VALUES)

    assert ran.exit_code == 0, ran.stderr
    (seen,) = server.seen
    assert seen.headers["X-Algolia-API-Key"] == _SECRET
    assert seen.headers["X-Algolia-Application-Id"] == "LATENCY"


def test_an_auth_header_cannot_be_set_by_the_call(run: Run, server: _Server) -> None:
    ran = run(
        "GET",
        "/user",
        "--header",
        "X-Algolia-Application-Id:OTHER",
        spec=_ALGOLIA,
        values=_ALGOLIA_VALUES,
    )

    assert (ran.exit_code, ran.stderr) == (
        2,
        "--header may not set X-Algolia-Application-Id\n",
    )
    assert server.seen == []


def test_query_auth_puts_the_key_in_its_parameter_not_a_header(
    either: Run, server: _Server
) -> None:
    ran = either("GET", "/user", spec=_QUERY_AUTH)

    assert ran.exit_code == 0, ran.stderr
    (seen,) = server.seen
    assert seen.path == f"/v1/user?api_key={_SECRET}"
    assert "Authorization" not in seen.headers


def test_a_json_body_is_sent_with_its_content_type(either: Run, server: _Server) -> None:
    ran = either("POST", "/items", "--json", '{"name": "x"}')

    assert ran.exit_code == 0, ran.stderr
    (seen,) = server.seen
    assert (seen.method, seen.body) == ("POST", b'{"name": "x"}')
    assert seen.headers["Content-Type"] == "application/json"


def test_a_call_may_name_its_own_json_content_type(run: Run, server: _Server) -> None:
    ran = run("POST", "/items", "--json", "{}", "--header", "content-type:application/vnd.api+json")

    assert ran.exit_code == 0, ran.stderr
    (seen,) = server.seen
    sent = [value for name, value in seen.headers.items() if name.lower() == "content-type"]
    assert sent == ["application/vnd.api+json"]


def test_form_fields_are_sent_url_encoded_and_repeat(either: Run, server: _Server) -> None:
    ran = either("POST", "/items", "--form", "To=+1 555", "--form", "Body=a=b&c", "--form", "To=x")

    assert ran.exit_code == 0, ran.stderr
    (seen,) = server.seen
    assert seen.body == b"To=%2B1+555&Body=a%3Db%26c&To=x"
    assert seen.headers["Content-Type"] == "application/x-www-form-urlencoded"


# Mailchimp gzips every reply, whatever Accept-Encoding asked for.
@pytest.mark.parametrize("encoding", ["gzip", "deflate"])
def test_a_reply_compressed_unasked_is_printed_decoded(either: Run, encoding: str) -> None:
    ran = either("GET", f"/encoded/{encoding}")

    assert ran.exit_code == 0, ran.stderr
    assert json.loads(ran.stdout) == {"path": f"/v1/encoded/{encoding}"}


def test_a_reply_in_an_encoding_the_helper_cannot_read_says_so(either: Run) -> None:
    ran = either("GET", "/encoded/br")

    assert (ran.exit_code, ran.stdout) == (1, "")
    assert ran.stderr == "request failed: the reply is br-encoded, which GAIA cannot read\n"


def test_an_http_error_exits_22_with_its_body_and_status(either: Run, server: _Server) -> None:
    ran = either("GET", "/missing")

    assert ran.exit_code == 22
    assert json.loads(ran.stdout) == {"path": "/v1/missing"}
    assert ran.stderr == "HTTP 404\n"


def test_a_redirect_is_never_followed_so_the_key_cannot_follow_it(
    either: Run, server: _Server
) -> None:
    ran = either("GET", "/redirect")

    assert ran.exit_code == 22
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
    run: Run, server: _Server, path: str
) -> None:
    ran = run("GET", path)

    assert ran.exit_code == 2
    assert ran.stdout == ""
    assert server.seen == []


@pytest.mark.parametrize(
    "header",
    ["Authorization: Bearer other", "authorization:x", "Host: evil.example.org", "Cookie: a=b"],
)
def test_a_header_that_overrides_auth_or_host_is_refused(
    run: Run, server: _Server, header: str
) -> None:
    ran = run("GET", "/user", "--header", header)

    assert ran.exit_code == 2
    assert server.seen == []


def test_a_custom_auth_header_cannot_be_overridden_either(run: Run, server: _Server) -> None:
    ran = run(
        "GET",
        "/user",
        "--header",
        "X-Api-Key: mine",
        spec=_rest_key(headers={"X-API-Key": "{api_key}"}),
    )

    assert ran.exit_code == 2
    assert server.seen == []


def test_the_auth_query_parameter_cannot_be_set_by_the_caller(run: Run, server: _Server) -> None:
    ran = run("GET", "/user", "--query", "api_key=x", spec=_QUERY_AUTH)

    assert ran.exit_code == 2
    assert server.seen == []


@pytest.mark.parametrize(
    "args",
    [
        ("GET",),
        ("GET", "/user", "--json", "{not json"),
        ("GET", "/user", "--query", "novalue"),
        ("POST", "/user", "--form", "novalue"),
        ("POST", "/user", "--form", "a=b", "--json", "{}"),
        ("GET", "/user", "--unknown"),
    ],
)
def test_a_malformed_call_is_a_usage_error(
    run: Run, server: _Server, args: tuple[str, ...]
) -> None:
    ran = run(*args)

    assert ran.exit_code == 2
    assert server.seen == []


@pytest.mark.parametrize(
    "base_url",
    ["http://127.0.0.1:1/v1", "https://user:pw@127.0.0.1:1/v1", "https://127.0.0.1:1/v1?x=1", ""],
)
def test_a_base_url_that_is_not_plain_https_is_refused(
    run: Run, server: _Server, base_url: str
) -> None:
    server.base_url = base_url

    ran = run("GET", "/user")

    assert ran.exit_code == 2
    assert server.seen == []


def test_an_unreachable_host_exits_1(either: Run, server: _Server) -> None:
    server.base_url = "https://127.0.0.1:9/v1"

    ran = either("GET", "/user")

    assert ran.exit_code == 1
    assert ran.stderr.startswith("request failed: ")


@pytest.mark.parametrize(
    ("args", "spec", "base_url", "message"),
    [
        (("GET",), _RESEND, None, "the following arguments are required: path"),
        (("GET", "/u", "-h"), _RESEND, None, "unrecognized arguments: -h"),
        (("GET", "/u", "--query", "x"), _RESEND, None, "--query takes NAME=VALUE, got 'x'"),
        (("POST", "/u", "--form", "x"), _RESEND, None, "--form takes NAME=VALUE, got 'x'"),
        (("GET", "/u", "--header", "x"), _RESEND, None, "--header takes NAME:VALUE, got 'x'"),
        (("GET", "/u", "--header", "Host: e"), _RESEND, None, "--header may not set Host"),
        (
            ("GET", "/u", "--header", "X-A: café"),
            _RESEND,
            None,
            "--header names and values must be printable ASCII",
        ),
        (
            ("GET", "/u", "--header", "X-A: \x7f"),
            _RESEND,
            None,
            "--header names and values must be printable ASCII",
        ),
        (
            ("GET", "/u", "--json", "{x"),
            _RESEND,
            None,
            "--json is not valid JSON: Expecting property name enclosed in double quotes: "
            "line 1 column 2 (char 1)",
        ),
        (
            ("GET", "/u", "--query", "api_key=x"),
            _QUERY_AUTH,
            None,
            "--query may not set the auth parameter api_key",
        ),
        (("GET", "u"), _RESEND, None, "path must start with a single /"),
        (("GET", "/a\\b"), _RESEND, None, "path may not contain :// or a backslash"),
        (("GET", "/a@b/c/d"), _RESEND, None, "path may not contain @ in its first segment"),
        (
            ("GET", "/u?x"),
            _RESEND,
            None,
            "path must be printable ASCII (percent-encode the rest), without ? or #",
        ),
        (
            ("GET", "/u"),
            _RESEND,
            "",
            "the base URL must be an https URL with a host",
        ),
        (
            ("GET", "/u"),
            _RESEND,
            "https://127.0.0.1:1/v1#top",
            "the base URL may not carry a query or fragment",
        ),
    ],
)
def test_a_refused_call_tells_the_agent_exactly_why(
    run: Run,
    server: _Server,
    args: tuple[str, ...],
    spec: ConnectorSpec,
    base_url: str | None,
    message: str,
) -> None:
    ran = run(*args, spec=spec, base_url=base_url)

    assert (ran.exit_code, ran.stdout, ran.stderr) == (2, "", f"{message}\n")
    assert server.seen == []


@pytest.mark.parametrize(
    "base_url", ["https://u@127.0.0.1:1/v1", "https:///v1", "https://127.0.0.1:1/v1#x"]
)
def test_a_base_url_with_a_user_no_host_or_a_fragment_is_refused(run: Run, base_url: str) -> None:
    assert run("GET", "/u", base_url=base_url).exit_code == 2


def test_a_get_sends_the_helpers_own_headers_and_no_body(either: Run, server: _Server) -> None:
    assert either("GET", "/user").exit_code == 0

    (seen,) = server.seen
    assert (seen.headers["Accept"], seen.headers["User-Agent"]) == (
        "application/json",
        "gaia-connector",
    )
    assert seen.headers["Accept-Encoding"] == "gzip, deflate"
    assert "Content-Length" not in seen.headers


def test_every_custom_header_is_sent_with_its_value_after_the_first_colon(
    either: Run, server: _Server
) -> None:
    ran = either("GET", "/user", "--header", "X-One: a b", "--header", "X-Two: t:1")

    assert ran.exit_code == 0, ran.stderr
    (seen,) = server.seen
    assert (seen.headers["X-One"], seen.headers["X-Two"]) == ("a b", "t:1")


def test_query_auth_still_allows_a_custom_header(run: Run, server: _Server) -> None:
    ran = run("GET", "/user", "--header", "X-Trace: 1", spec=_QUERY_AUTH)

    assert ran.exit_code == 0, ran.stderr
    assert server.seen[0].headers["X-Trace"] == "1"


def test_a_base_url_with_a_trailing_slash_joins_the_path_once(run: Run, server: _Server) -> None:
    ran = run("GET", "/user", base_url=f"{server.base_url}/")

    assert ran.exit_code == 0, ran.stderr
    assert server.seen[0].path == "/v1/user"


def test_only_trailing_slashes_are_trimmed_from_the_base_path(run: Run, server: _Server) -> None:
    ran = run("GET", "/user", base_url=f"{server.base_url}/vX/")

    assert ran.exit_code == 0, ran.stderr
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
    run: Run, server: _Server, base_path: str, path: str, prefix: str
) -> None:
    host = server.base_url.removesuffix("/v1")
    ran = run("POST", path, base_url=f"{host}{base_path}")

    assert ran.exit_code == 2
    assert ran.stderr == (
        f"path {path} repeats /{prefix}: paths are relative to "
        f"{host}{base_path.rstrip('/')}, so write the part after it\n"
    )
    assert server.seen == []


def test_a_path_that_only_starts_like_the_base_prefix_is_joined(run: Run, server: _Server) -> None:
    ran = run("GET", "/v1beta/user")

    assert ran.exit_code == 0, ran.stderr
    assert server.seen[0].path == "/v1/v1beta/user"


def test_a_300_is_an_http_error(either: Run) -> None:
    ran = either("GET", "/choices")

    assert (ran.exit_code, ran.stderr) == (22, "HTTP 300\n")


def test_a_key_that_cannot_travel_in_a_header_is_refused(run: Run, server: _Server) -> None:
    ran = run("GET", "/u", values={"api_key": "caf\u00e9"})

    assert (ran.exit_code, ran.stderr) == (2, "the key may hold printable ASCII only\n")
    assert server.seen == []


def test_a_host_that_never_answers_is_stopped_at_the_calls_deadline(run: Run) -> None:
    with socket.create_server((_LOCALHOST, 0)) as silent:
        ran = run(
            "GET", "/user", base_url=f"https://{_LOCALHOST}:{silent.getsockname()[1]}/v1", timeout=1
        )

    assert (ran.outcome, ran.exit_code) == (RunOutcome.TIMEOUT, None)
    assert "the call did not finish within 1s" in ran.stderr


def test_a_reply_past_the_output_cap_is_cut_and_flagged(run: Run) -> None:
    ran = run("GET", "/huge")

    assert ran.output_capped
    assert len(ran.stdout) == CONNECTOR_RAW_OUTPUT_MAX_BYTES


@pytest.mark.parametrize("address", ["127.0.0.1", "10.0.0.7", "169.254.169.254"])
def test_cloud_never_dials_an_internal_address_however_the_name_resolves(
    run: Run, server: _Server, monkeypatch: pytest.MonkeyPatch, address: str
) -> None:
    monkeypatch.setattr(settings, "ENV", "production")
    monkeypatch.setattr("app.utils.url_safety._resolve", lambda *_: [address])
    port = server.base_url.rsplit(":", 1)[1].split("/")[0]

    ran = run("GET", "/user", base_url=f"https://api.example.org:{port}/v1")

    assert ran.exit_code == 1
    assert ran.stderr.startswith("request failed: refusing to connect to")
    assert server.seen == []


def test_the_metadata_address_is_refused_even_where_the_local_network_is_allowed(
    run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("app.utils.url_safety._resolve", lambda *_: ["169.254.169.254"])

    ran = run("GET", "/user", base_url="https://api.example.org/v1")

    assert "refusing to connect to a link-local, metadata or reserved address" in ran.stderr


def test_the_name_is_looked_up_once_and_the_checked_address_is_the_one_dialed(
    run: Run, server: _Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A name re-pointed after the check has nothing left to change: the second answer is never asked for."""
    lookups: list[str] = []

    def resolve(host: str, port: int) -> list[str]:
        lookups.append(host)
        return [_LOCALHOST] if len(lookups) == 1 else ["203.0.113.1"]

    monkeypatch.setattr("app.utils.url_safety._resolve", resolve)

    ran = run("GET", "/user")

    assert ran.exit_code == 0, ran.stderr
    assert (lookups, len(server.seen)) == ([_LOCALHOST], 1)


def test_the_certificate_must_be_the_named_hosts_not_the_dialed_addresses(
    run: Run, server: _Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("app.utils.url_safety._resolve", lambda *_: [_LOCALHOST])
    port = server.base_url.rsplit(":", 1)[1].split("/")[0]

    ran = run("GET", "/user", base_url=f"https://api.example.org:{port}/v1")

    assert ran.exit_code == 1
    assert "certificate" in ran.stderr.lower()
    assert server.seen == []


def test_the_next_address_is_tried_when_the_first_refuses_the_connection(
    run: Run, server: _Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Nothing listens on ::1 at the server's port.
    monkeypatch.setattr("app.utils.url_safety._resolve", lambda *_: ["::1", _LOCALHOST])

    ran = run("GET", "/user")

    assert ran.exit_code == 0, ran.stderr
    assert len(server.seen) == 1


def test_the_host_header_names_the_provider_and_a_nonstandard_port(
    either: Run, server: _Server
) -> None:
    assert either("GET", "/user").exit_code == 0

    assert server.seen[0].headers["Host"] == server.base_url.split("/")[2]


def test_a_dev_stacks_simulator_answers_for_every_host(
    run: Run, server: _Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "CONNECTOR_SIM_ADDRESS", server.base_url.split("/")[2])

    ran = run("GET", "/user", base_url="https://127.0.0.1/v1")

    assert ran.exit_code == 0, ran.stderr
    assert server.seen[0].headers["Host"] == _LOCALHOST


def test_a_reply_that_trickles_past_the_deadline_is_stopped_and_keeps_what_came(run: Run) -> None:
    ran = run("GET", "/drip", timeout=1)

    assert ran.outcome is RunOutcome.TIMEOUT
    assert ran.stdout.startswith(".")


def test_a_reply_that_is_not_utf8_is_read_with_its_bad_bytes_marked(run: Run) -> None:
    assert run("GET", "/bytes").stdout == "ok \ufffd \ufffd"


@pytest.mark.parametrize(
    ("args", "base_url", "outcome", "exit_code"),
    [
        (("GET", "/user"), None, RunOutcome.OK, 0),
        (("GET", "/missing"), None, RunOutcome.EXIT_NONZERO, 22),
        (("GET", "/user"), "https://127.0.0.1:9/v1", RunOutcome.EXIT_NONZERO, 1),
        (("GET", "user"), None, RunOutcome.EXIT_NONZERO, 2),
    ],
)
def test_each_ending_has_its_outcome_and_exit_code(
    run: Run, args: tuple[str, ...], base_url: str | None, outcome: RunOutcome, exit_code: int
) -> None:
    ran = run(*args, base_url=base_url)

    assert (ran.outcome, ran.exit_code) == (outcome, exit_code)


def test_a_proxy_in_this_processs_env_never_sees_the_call(
    run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:9")
    monkeypatch.setenv("ALL_PROXY", "http://127.0.0.1:9")

    assert run("GET", "/user").exit_code == 0


def test_a_name_with_no_address_says_so(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.utils.url_safety._resolve", lambda *_: [])

    ran = run("GET", "/user", base_url="https://api.example.org/v1")

    assert ran.stderr == "request failed: api.example.org has no address\n"


def test_the_connection_goes_to_the_resolved_address_under_the_hosts_name(
    run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    dialed: list[httpx.Request] = []

    async def send(client: httpx.AsyncClient, request: httpx.Request, *, stream: bool) -> None:
        dialed.append(request)
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    monkeypatch.setattr("app.utils.url_safety._resolve", lambda *_: ["203.0.114.7", "203.0.114.8"])

    ran = run("GET", "/user", base_url="https://api.example.org/v1")

    assert [str(request.url) for request in dialed] == [
        "https://203.0.114.7",
        "https://203.0.114.8",
    ]
    assert {request.extensions["sni_hostname"] for request in dialed} == {"api.example.org"}
    assert ran.stderr == "request failed: refused\n"


@pytest.mark.parametrize(
    ("options", "why"),
    [
        (["--query", "_method=DELETE"], "--query may not set _method: use the method itself"),
        (["--form", "_METHOD=DELETE"], "--form may not set _method: use the method itself"),
        (["--json", '{"_method": "DELETE"}'], "--json may not set _method: use the method itself"),
        (
            ["--header", "X-HTTP-Method-Override: DELETE"],
            "--header may not set X-HTTP-Method-Override",
        ),
        (["--header", "x-method-override: DELETE"], "--header may not set x-method-override"),
        # Abbreviated, a body would go out that the approval card never showed.
        (["--jso", "{}"], "unrecognized arguments: --jso {}"),
    ],
)
def test_a_call_cannot_ask_the_server_for_a_method_the_user_was_not_shown(
    options: list[str], why: str
) -> None:
    auth = bind(_RESEND, KeyCredential(values={"api_key": _SECRET})).rest
    assert auth is not None

    with pytest.raises(RestUsageError) as refused:
        build_request(["GET", "/posts/1", *options], auth)

    assert str(refused.value) == why
