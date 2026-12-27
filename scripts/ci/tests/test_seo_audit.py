"""The SEO audit, run for real against a local site that has one of each defect."""

from __future__ import annotations

from collections.abc import Generator, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import json
import os
from pathlib import Path
import socket
import struct
import subprocess
import sys
import threading
from types import ModuleType

from http_stub import Routes, serve
import pytest

AUDIT = Path(__file__).resolve().parents[1] / "lib" / "seo_audit.py"
SNIPPET = Path(__file__).resolve().parents[3] / "apps/web/src/config/seoSnippet.json"
NAMED = "https://heygaia.test"


@dataclass(frozen=True)
class Head:
    """The head tags a test page varies; the defaults make a clean page."""

    canonical: str | None = None
    robots: str = ""
    og_image: str = "/og.png"
    description: str = (
        "A description long enough to sit inside the snippet window of a search result, "
        "saying what the page does in one or two short sentences."
    )


CLEAN_HEAD = Head()


def _page(base: str, path: str, head: Head = CLEAN_HEAD, body: str = "") -> str:
    canonical = head.canonical if head.canonical is not None else base + path
    robots_tag = f'<meta name="robots" content="{head.robots}">' if head.robots else ""
    return (
        "<html><head><svg><title>Icon</title></svg>"
        f"<title>A page whose title names {path}</title>"
        f'<meta name="description" content="{head.description}">'
        f'<link rel="canonical" href="{canonical}">{robots_tag}'
        f'<meta property="og:image" content="{base}{head.og_image}">'
        f"</head><body><h1>{path}</h1>{body}</body></html>"
    )


def _site(base: str) -> Routes:
    pages = ["/", "/good", "/elsewhere", "/hidden", "/broken-jsonld"]
    sitemap = "".join(f"<url><loc>{base}{p}</loc></url>" for p in [*pages, "/gone"])
    return {
        "/sitemap.xml": (
            200,
            {},
            f"<sitemapindex><sitemap><loc>{base}/sitemap/0.xml</loc></sitemap></sitemapindex>",
        ),
        "/sitemap/0.xml": (200, {}, f"<urlset>{sitemap}</urlset>"),
        "/": (
            200,
            {},
            _page(
                base,
                "/",
                body='<a href="/good">ok</a><a href="/moved">old</a><a href="/missing">x</a><a href="/discord">d</a>',
            ),
        ),
        "/good": (200, {}, _page(base, "/good")),
        "/og.png": (200, {"Content-Type": "image/png"}, "png"),
        "/og-broken.png": (500, {"Content-Type": "text/plain"}, "Internal Server Error"),
        "/elsewhere": (200, {}, _page(base, "/elsewhere", Head(canonical=f"{base}/good"))),
        "/hidden": (
            200,
            {},
            _page(base, "/hidden", Head(robots="noindex", og_image="/og-broken.png")),
        ),
        "/broken-jsonld": (
            200,
            {},
            _page(base, "/broken-jsonld", body='<script type="application/ld+json">{nope</script>'),
        ),
        "/gone": (404, {}, ""),
        "/moved": (308, {"Location": "/good"}, ""),
        "/discord": (200, {}, "<html>soft redirect</html>"),
    }


@pytest.fixture
def site() -> Iterator[str]:
    routes: Routes = {}
    with serve(routes) as base:
        routes.update(_site(base))
        yield base


def _audit(base: str, *extra: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-I", str(AUDIT), "--base", base, "--workers", "2", *extra],
        env={**os.environ, "SEO_AUDIT_RETRY_BASE_S": "0"},
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )


def test_every_defect_is_an_error_and_fails_the_run(site: str) -> None:
    result = _audit(site, "--vanity=/discord")

    assert result.returncode == 1, result.stdout
    for line in (
        "ERROR sitemap URL not 200: 1",
        "ERROR canonical points elsewhere: 1",
        "ERROR sitemap URL is noindex: 1",
        "ERROR invalid JSON-LD: 1",
        "ERROR internal link to a redirect: 1",
        "ERROR internal link answers 404: 1",
        "ERROR vanity path does not redirect: 1",
        "ERROR og:image is not an image: 1",
    ):
        assert line in result.stdout, result.stdout


def test_a_clean_page_set_passes(site: str) -> None:
    result = _audit(site, "--vanity=/moved")

    assert "ERROR internal link to a redirect" not in result.stdout
    assert "vanity path does not redirect" not in result.stdout
    # Each page's own title, not the icon <title> inside its <svg>.
    assert "duplicate title" not in result.stdout


@pytest.fixture
def renamed_site() -> Iterator[str]:
    named = "https://heygaia.test"
    sitemap = (
        f"<urlset><url><loc>{named}/good</loc></url><url><loc>{named}/also</loc></url></urlset>"
    )
    with serve(
        {
            "/sitemap.xml": (200, {}, sitemap),
            "/good": (200, {}, _page(named, "/good", body='<a href="/also">a</a>')),
            "/also": (200, {}, _page(named, "/also")),
            "/og.png": (200, {"Content-Type": "image/png"}, "png"),
        }
    ) as base:
        yield base


def test_audits_a_local_build_whose_pages_name_production(renamed_site: str) -> None:
    result = _audit(renamed_site, "--site-url=https://heygaia.test", "--per-sitemap=1")

    assert result.returncode == 0, result.stdout
    assert "seo-audit: 1 sitemap URLs" in result.stdout


def _description_range() -> tuple[int, int]:
    limits = json.loads(SNIPPET.read_text())["descriptionLength"]
    return limits["min"], limits["max"]


def _snippet_site(descriptions: Mapping[str, str]) -> Routes:
    sitemap = "".join(f"<url><loc>{NAMED}{p}</loc></url>" for p in descriptions)
    pages: Routes = {
        p: (200, {}, _page(NAMED, p, Head(description=d))) for p, d in descriptions.items()
    }
    return {
        "/sitemap.xml": (200, {}, f"<urlset>{sitemap}</urlset>"),
        "/og.png": (200, {"Content-Type": "image/png"}, "png"),
        **pages,
    }


def test_a_warning_alone_fails_the_run() -> None:
    low, _ = _description_range()
    with serve(_snippet_site({"/thin": "x" * (low - 1)})) as base:
        result = _audit(base, f"--site-url={NAMED}")

    assert "WARN meta description length: 1" in result.stdout, result.stdout
    assert result.returncode == 1, result.stdout


def test_description_bounds_are_the_web_apps_snippet_config() -> None:
    low, high = _description_range()
    pages = {"/at-min": "a" * low, "/at-max": "b" * high, "/under": "c" * (low - 1)}
    pages["/over"] = "d" * (high + 1)
    with serve(_snippet_site(pages)) as base:
        result = _audit(base, f"--site-url={NAMED}")

    assert "WARN meta description length: 2" in result.stdout, result.stdout
    assert f"{low - 1} {NAMED}/under" in result.stdout
    assert f"{high + 1} {NAMED}/over" in result.stdout


def test_a_cjk_description_counts_each_character_twice_toward_the_minimum() -> None:
    low, _ = _description_range()
    half = (low + 1) // 2
    pages = {"/ja-fits": "あ" * half, "/ja-thin": "あ" * (half - 1)}
    with serve(_snippet_site(pages)) as base:
        result = _audit(base, f"--site-url={NAMED}")

    assert "WARN meta description length: 1" in result.stdout, result.stdout
    assert f"{half - 1} {NAMED}/ja-thin" in result.stdout


@contextmanager
def _truncating_site(truncated_replies: int) -> Generator[str]:
    """Serve one clean page whose first truncated_replies answers close mid chunked body."""
    truncated = [0]

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            base = f"http://{self.headers['Host']}"
            if self.path == "/sitemap.xml":
                body, kind = f"<urlset><url><loc>{base}/page</loc></url></urlset>", "text/xml"
            elif self.path == "/og.png":
                body, kind = "png", "image/png"
            else:
                body, kind = _page(base, "/page"), "text/html"
            self.send_response(200)
            self.send_header("Content-Type", kind)
            if self.path != "/page" or truncated[0] >= truncated_replies:
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body.encode())
                return
            truncated[0] += 1
            # One whole chunk, then the connection closes before the next chunk-size line.
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            self.wfile.write(f"{len(body):x}\r\n{body}\r\n".encode())

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002 -- the parent names it format
            return None

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


def test_a_truncated_response_is_retried() -> None:
    with _truncating_site(truncated_replies=1) as base:
        result = _audit(base)

    assert result.returncode == 0, result.stdout + result.stderr


def test_a_response_truncated_on_every_attempt_is_a_finding_not_a_crash() -> None:
    with _truncating_site(truncated_replies=99) as base:
        result = _audit(base)

    assert result.returncode == 1, result.stdout + result.stderr
    assert "Traceback" not in result.stderr, result.stderr
    assert "ERROR sitemap URL not 200: 1" in result.stdout, result.stdout
    assert f"{base}/page -> 0" in result.stdout, result.stdout


@contextmanager
def _flaky_connection_site(dropped_connections: int) -> Generator[tuple[str, list[int]]]:
    """Serve 200 after dropped_connections connections closed unanswered; /gone is a 404."""
    requests = [0]

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            requests[0] += 1
            if self.path == "/gone":
                self.send_error(404)
            elif requests[0] <= dropped_connections:
                self.close_connection = True
            else:
                self.send_response(200)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"ok")

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002 -- the parent names it format
            return None

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}", requests
    finally:
        server.shutdown()
        server.server_close()


@contextmanager
def _resetting_site(resets: int) -> Generator[tuple[str, list[int]]]:
    """Send a body's headers and a fragment, then RST the socket; answer normally after `resets`."""
    requests = [0]

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_GET(self) -> None:
            requests[0] += 1
            if requests[0] <= resets:
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.send_header("Content-Length", "4096")
                self.end_headers()
                self.wfile.write(b"<html><title>partial</title>")
                self.wfile.flush()
                # Linger 0 turns the close into an RST, so the reader raises
                # ConnectionResetError rather than IncompleteRead on a clean EOF.
                self.connection.setsockopt(
                    socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0)
                )
                self.close_connection = True
                return
            body = b"<html><head><title>ok</title></head><body>ok</body></html>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002 -- the parent names it format
            return None

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}", requests
    finally:
        server.shutdown()
        server.server_close()


def test_a_reset_during_the_body_read_is_retried(audit_module: ModuleType) -> None:
    """ConnectionResetError is not an HTTPException, so it used to escape the retry handler."""
    with _resetting_site(resets=1) as (base, requests):
        assert audit_module.fetch(base + "/page").status == 200

    assert requests[0] == 2


def test_a_site_that_keeps_resetting_is_a_transport_finding_after_a_bounded_number_of_tries(
    audit_module: ModuleType,
) -> None:
    with _resetting_site(resets=10**6) as (base, requests):
        assert audit_module.fetch(base + "/page").status == 0

    assert requests[0] == audit_module.TRANSPORT_RETRIES + 1


@pytest.fixture
def audit_module(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    spec = importlib.util.spec_from_file_location("seo_audit_under_test", AUDIT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, module)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module.time, "sleep", lambda _seconds: None)
    return module


def test_a_connection_dropped_for_several_attempts_is_retried_until_it_answers(
    audit_module: ModuleType,
) -> None:
    with _flaky_connection_site(dropped_connections=4) as (base, _requests):
        assert audit_module.fetch(base + "/page").status == 200


def test_a_connection_that_never_answers_is_a_transport_finding_after_a_bounded_number_of_tries(
    audit_module: ModuleType,
) -> None:
    with _flaky_connection_site(dropped_connections=10**6) as (base, requests):
        assert audit_module.fetch(base + "/page").status == 0

    assert requests[0] == audit_module.TRANSPORT_RETRIES + 1


def test_a_real_non_200_status_is_read_once(audit_module: ModuleType) -> None:
    with _flaky_connection_site(dropped_connections=0) as (base, requests):
        assert audit_module.fetch(base + "/gone").status == 404

    assert requests[0] == 1
