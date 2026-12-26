"""send_request against a real HTTP server: what it sends, prints and exits with, direct and through a proxy."""

import base64
from collections.abc import Generator
from contextlib import contextmanager
import gzip
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import sys
from threading import Thread
from typing import Any
from unittest.mock import patch
import zlib

import pytest

from app.services.connectors.scripts.send_request import (
    EXIT_HTTP_ERROR,
    EXIT_NO_RESPONSE,
    EXIT_OK,
    PROXY_ENV,
    REQUEST_ENV,
    main,
)


class _Server(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request: Any, client_address: Any) -> None:
        """Say nothing of a client that hung up after its reply: the message lands in the test's own stderr."""
        if not isinstance(sys.exception(), ConnectionResetError):
            super().handle_error(request, client_address)


Seen = list[tuple[str, str, str | None, bytes]]


@contextmanager
def _server(
    status: int = 200, body: bytes = b"hi", encoding: str | None = None
) -> Generator[tuple[int, Seen]]:
    """Answer every request alike and record it; TLS is left out, so the bytes on the wire are readable."""
    seen: Seen = []

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_CONNECT(self) -> None:
            seen.append(("CONNECT", self.path, None, b""))
            self.send_response(200)
            self.end_headers()

        def do_POST(self) -> None:
            sent = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            seen.append((self.command, self.path, self.headers.get("X-Key"), sent))
            self.send_response(status)
            if encoding is not None:
                self.send_header("Content-Encoding", encoding)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        do_GET = do_POST

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002 -- the base class names it
            """Keep the server off the captured stderr."""

    server = _Server(("127.0.0.1", 0), Handler)
    Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    try:
        with patch(
            "app.services.connectors.scripts.send_request.http.client.HTTPSConnection",
            HTTPConnection,
        ):
            yield server.server_address[1], seen
    finally:
        server.shutdown()
        server.server_close()


def _env(host: str, port: int, method: str = "GET", body: bytes | None = None) -> dict[str, str]:
    request = {
        "method": method,
        "host": host,
        "port": port,
        "target": "/v1/me?page=2",
        "headers": {"X-Key": "k-1"},
        "body": None if body is None else base64.b64encode(body).decode(),
    }
    return {REQUEST_ENV: json.dumps(request)}


@pytest.mark.parametrize(
    ("status", "exit_code"),
    [
        (200, EXIT_OK),
        (299, EXIT_OK),
        (302, EXIT_HTTP_ERROR),
        (300, EXIT_HTTP_ERROR),
        (401, EXIT_HTTP_ERROR),
    ],
)
def test_the_reply_is_printed_and_its_status_decides_the_exit(
    status: int, exit_code: int, capfd: pytest.CaptureFixture[str]
) -> None:
    with _server(status, b"caf\xc3\xa9") as (port, seen):
        assert main(_env("127.0.0.1", port)) == exit_code

    assert seen == [("GET", "/v1/me?page=2", "k-1", b"")]
    assert capfd.readouterr() == ("café", f"HTTP {status}\n")


def test_a_body_is_sent_as_the_bytes_it_was() -> None:
    with _server() as (port, seen):
        main(_env("127.0.0.1", port, "POST", b'{"a": "\x00\xff"}'))

    assert seen == [("POST", "/v1/me?page=2", "k-1", b'{"a": "\x00\xff"}')]


def test_behind_a_proxy_it_tunnels_to_the_host_the_request_names() -> None:
    with _server() as (port, seen):
        env = {**_env("api.example.com", 8443), PROXY_ENV: f"http://127.0.0.1:{port}"}
        assert main(env) == EXIT_OK

    assert [(method, path) for method, path, _, _ in seen] == [
        ("CONNECT", "api.example.com:8443"),
        ("GET", "/v1/me?page=2"),
    ]


@pytest.mark.parametrize(
    ("encoding", "body"),
    [
        ("GZIP", gzip.compress(b"plain", mtime=0)),
        ("deflate", zlib.compress(b"plain")),
        ("identity", b"plain"),
    ],
)
def test_a_compressed_reply_is_printed_plain(
    encoding: str, body: bytes, capfd: pytest.CaptureFixture[str]
) -> None:
    with _server(200, body, encoding) as (port, _seen):
        assert main(_env("127.0.0.1", port)) == EXIT_OK

    assert capfd.readouterr().out == "plain"


def test_an_empty_reply_named_as_compressed_is_no_error(
    capfd: pytest.CaptureFixture[str],
) -> None:
    with _server(200, b"", "gzip") as (port, _seen):
        assert main(_env("127.0.0.1", port)) == EXIT_OK

    assert capfd.readouterr() == ("", "HTTP 200\n")


@pytest.mark.parametrize(
    ("encoding", "body", "error"),
    [
        ("br", b"x", "request failed: the reply is br-encoded, which GAIA cannot read\n"),
        ("deflate", b"not deflate", "request failed: Error -3 while decompressing data"),
        ("gzip", gzip.compress(b"plain", mtime=0)[:-4], "request failed: Compressed file ended"),
    ],
)
def test_a_reply_it_cannot_read_is_no_response(
    encoding: str, body: bytes, error: str, capfd: pytest.CaptureFixture[str]
) -> None:
    with _server(200, body, encoding) as (port, _seen):
        assert main(_env("127.0.0.1", port)) == EXIT_NO_RESPONSE

    out, err = capfd.readouterr()
    assert out == ""
    assert err.startswith(error)


def test_a_host_that_does_not_answer_is_no_response(capfd: pytest.CaptureFixture[str]) -> None:
    with _server() as (port, _seen):
        pass
    with patch(
        "app.services.connectors.scripts.send_request.http.client.HTTPSConnection", HTTPConnection
    ):
        assert main(_env("127.0.0.1", port)) == EXIT_NO_RESPONSE

    assert capfd.readouterr().err.startswith("request failed: ")
