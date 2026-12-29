"""Webpage fetch failover behaviour and the httpx engine's HTML->markdown parse."""

from collections.abc import Callable
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
import respx

from app.constants.search import (
    CRAWL4AI_PAGE_TIMEOUT_MS,
    CRAWL4AI_SINGLE_TOTAL_TIMEOUT_SECONDS,
)
from app.utils import webpage_fetch
from app.utils.crawl4ai_utils import CrawlBatchParams
from app.utils.exceptions import FetchError
from app.utils.webpage_fetch import (
    Crawl4aiFetcher,
    FirecrawlFetcher,
    HttpxFetcher,
    WebpageFetcher,
    _fetch_first_success,
    default_fetchers,
)
from tests.helpers import InMemoryCredentialStore


def _resolver(host_to_ip: dict[str, str]) -> Callable[[str, int], list[str]]:
    """Build a fake DNS resolver that maps host -> single IP for the SSRF guard."""

    def _fake(host: str, port: int) -> list[str]:
        return [host_to_ip[host]]

    return _fake


class FakeFetcher(WebpageFetcher):
    def __init__(self, name: str, *, configured: bool = True, result: str | None = None) -> None:
        self.name = name
        self._configured = configured
        self._result = result
        self.called = False

    def is_configured(self) -> bool:
        return self._configured

    async def fetch(self, url: str) -> str:
        self.called = True
        if self._result is None:
            raise FetchError(f"{self.name} failed", url=url)
        return self._result


async def test_returns_first_successful_engine() -> None:
    primary = FakeFetcher("primary", result="# content")
    secondary = FakeFetcher("secondary", result="should not run")

    result = await _fetch_first_success("https://example.com", fetchers=[primary, secondary])

    assert result == "# content"
    assert secondary.called is False


async def test_fails_over_to_next_engine() -> None:
    broken = FakeFetcher("broken", result=None)
    backup = FakeFetcher("backup", result="recovered")

    result = await _fetch_first_success("https://example.com", fetchers=[broken, backup])

    assert broken.called is True
    assert result == "recovered"


async def test_skips_unconfigured_engine() -> None:
    disabled = FakeFetcher("disabled", configured=False, result="never")
    backup = FakeFetcher("backup", result="ok")

    result = await _fetch_first_success("https://example.com", fetchers=[disabled, backup])

    assert disabled.called is False
    assert result == "ok"


async def test_raises_when_all_engines_fail() -> None:
    fetchers: list[WebpageFetcher] = [FakeFetcher("a", result=None), FakeFetcher("b", result=None)]

    with pytest.raises(FetchError):
        await _fetch_first_success("https://example.com", fetchers=fetchers)


# ---------------------------------------------------------------------------
# Firecrawl credential resolution (store → env)
# ---------------------------------------------------------------------------


async def test_default_fetchers_resolve_the_firecrawl_key_from_the_store(
    selfhost_credential_store: InMemoryCredentialStore,
) -> None:
    """Reach the engine with the store-configured key; the runtime reads no env var directly."""
    selfhost_credential_store.save("firecrawl", api_key="fc-stored")  # pragma: allowlist secret
    fetchers = await default_fetchers()

    firecrawl = next(f for f in fetchers if isinstance(f, FirecrawlFetcher))
    assert firecrawl.is_configured() is True
    with patch("app.utils.webpage_fetch.FirecrawlApp", return_value=MagicMock()) as mock_app:
        firecrawl._get_client()
    assert mock_app.call_args.kwargs["api_key"] == "fc-stored"


async def test_unconfigured_firecrawl_engine_is_skipped_not_broken() -> None:
    # resolve() returning None means neither store nor env has a key; the
    # chain must record the engine as unconfigured and move on to the backup.
    firecrawl = FirecrawlFetcher(None)
    assert firecrawl.is_configured() is False

    backup = FakeFetcher("backup", result="ok")
    result = await _fetch_first_success("https://example.com", fetchers=[firecrawl, backup])
    assert result == "ok"


async def test_crawl4ai_fetcher_returns_content_and_passes_exact_batch_params() -> None:
    url = "https://example.com/page"
    mock_batch = AsyncMock(return_value=({url: "# content"}, {}))
    fetcher = Crawl4aiFetcher()

    assert fetcher.is_configured() is True

    with patch("app.utils.webpage_fetch.batch_fetch_with_crawl4ai", mock_batch):
        result = await fetcher.fetch(url)

    assert result == "# content"
    mock_batch.assert_awaited_once()
    call_args = mock_batch.call_args
    assert call_args.args[0] == [url]
    params = call_args.args[1]
    assert isinstance(params, CrawlBatchParams)
    assert params == CrawlBatchParams(
        page_timeout_ms=CRAWL4AI_PAGE_TIMEOUT_MS,
        total_timeout_seconds=CRAWL4AI_SINGLE_TOTAL_TIMEOUT_SECONDS,
        semaphore_count=1,
        context_name="webpage_fetch",
        thorough=True,
    )


async def test_crawl4ai_fetcher_raises_the_engines_own_error_on_empty_content() -> None:
    url = "https://example.com/empty"
    mock_batch = AsyncMock(return_value=({url: "   "}, {url: "blocked by robots.txt"}))
    fetcher = Crawl4aiFetcher()

    with (
        patch("app.utils.webpage_fetch.batch_fetch_with_crawl4ai", mock_batch),
        pytest.raises(FetchError) as exc_info,
    ):
        await fetcher.fetch(url)

    assert exc_info.value.message == "blocked by robots.txt"
    assert exc_info.value.url == url


async def test_crawl4ai_fetcher_raises_default_message_when_url_missing_from_errors() -> None:
    url = "https://example.com/missing"
    mock_batch = AsyncMock(return_value=({}, {}))
    fetcher = Crawl4aiFetcher()

    with (
        patch("app.utils.webpage_fetch.batch_fetch_with_crawl4ai", mock_batch),
        pytest.raises(FetchError) as exc_info,
    ):
        await fetcher.fetch(url)

    assert exc_info.value.message == "crawl4ai returned no content"
    assert exc_info.value.url == url


@respx.mock
async def test_httpx_fetcher_extracts_main_content_to_markdown() -> None:
    html = """
    <html><body>
      <nav>navigation menu</nav>
      <main><h1>Heading</h1><p>Hello world body text.</p></main>
      <footer>footer junk</footer>
    </body></html>
    """
    respx.get("https://example.com/page").mock(return_value=httpx.Response(200, text=html))

    markdown = await HttpxFetcher().fetch("https://example.com/page")

    assert "Hello world body text." in markdown
    assert "navigation menu" not in markdown
    assert "footer junk" not in markdown


@respx.mock
async def test_httpx_fetcher_rejects_binary_media_content_type() -> None:
    """Binary image/media responses must fail loud instead of being decoded as text."""
    respx.get("https://example.com/photo.jpg").mock(
        return_value=httpx.Response(
            200,
            headers={"content-type": "image/jpeg"},
            content=b"\xff\xd8\xff\xe0" + b"\x00" * 512,
        )
    )

    with pytest.raises(FetchError, match="binary content-type 'image/jpeg'"):
        await HttpxFetcher().fetch("https://example.com/photo.jpg")


def _minimal_pdf_bytes(text: str) -> bytes:
    """Generate a real single-page text PDF in memory for parser integration checks."""
    import fitz

    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 72), text)
    data = bytes(doc.tobytes())
    doc.close()
    return data


@respx.mock
async def test_httpx_fetcher_extracts_text_from_direct_pdf_url() -> None:
    """Direct PDF URLs must extract clean page text instead of feeding binary bytes to html2text."""
    pdf_bytes = _minimal_pdf_bytes("GAIA benchmark validation paper 1863")
    respx.get("https://arxiv.org/pdf/2311.12983.pdf").mock(
        return_value=httpx.Response(
            200,
            headers={"content-type": "application/pdf"},
            content=pdf_bytes,
        )
    )

    with patch("app.utils.url_safety._resolve", _resolver({"arxiv.org": "128.84.21.199"})):
        extracted = await HttpxFetcher().fetch("https://arxiv.org/pdf/2311.12983.pdf")

    assert "GAIA benchmark validation paper 1863" in extracted
    assert "%PDF-" not in extracted


@respx.mock
async def test_httpx_fetcher_detects_pdf_by_magic_bytes_on_octet_stream() -> None:
    """PDFs served with application/octet-stream are detected via magic bytes and extracted."""
    pdf_bytes = _minimal_pdf_bytes("Octet stream PDF body")
    respx.get("https://files.example.com/report").mock(
        return_value=httpx.Response(
            200,
            headers={"content-type": "application/octet-stream"},
            content=pdf_bytes,
        )
    )

    with patch("app.utils.url_safety._resolve", _resolver({"files.example.com": "93.184.216.34"})):
        extracted = await HttpxFetcher().fetch("https://files.example.com/report")

    assert "Octet stream PDF body" in extracted


@respx.mock
async def test_httpx_fetcher_rejects_non_pdf_octet_stream() -> None:
    """Non-PDF application/octet-stream responses still fail loud as binary."""
    respx.get("https://files.example.com/archive.bin").mock(
        return_value=httpx.Response(
            200,
            headers={"content-type": "application/octet-stream"},
            content=b"PK\x03\x04" + b"\x00" * 64,
        )
    )

    with (
        patch("app.utils.url_safety._resolve", _resolver({"files.example.com": "93.184.216.34"})),
        pytest.raises(FetchError, match="binary content-type 'application/octet-stream'"),
    ):
        await HttpxFetcher().fetch("https://files.example.com/archive.bin")


@respx.mock
async def test_httpx_fetcher_caps_pdf_responses_at_pdf_limit() -> None:
    """Direct PDF downloads enforce the dedicated 10 MB PDF size cap."""
    oversized = b"%PDF-1.4\n" + b"0" * webpage_fetch._MAX_PDF_RESPONSE_BYTES
    respx.get("https://arxiv.org/pdf/huge.pdf").mock(
        return_value=httpx.Response(
            200,
            headers={"content-type": "application/pdf"},
            content=oversized,
        )
    )

    with (
        patch("app.utils.url_safety._resolve", _resolver({"arxiv.org": "128.84.21.199"})),
        pytest.raises(FetchError, match="response exceeded size limit"),
    ):
        await HttpxFetcher().fetch("https://arxiv.org/pdf/huge.pdf")


@respx.mock
async def test_httpx_fetcher_fails_loud_on_corrupt_pdf() -> None:
    """Malformed PDF bytes raise FetchError instead of returning garbage."""
    respx.get("https://arxiv.org/pdf/broken.pdf").mock(
        return_value=httpx.Response(
            200,
            headers={"content-type": "application/pdf"},
            content=b"%PDF-1.4\nnot a valid pdf structure",
        )
    )

    with (
        patch("app.utils.url_safety._resolve", _resolver({"arxiv.org": "128.84.21.199"})),
        pytest.raises(FetchError),
    ):
        await HttpxFetcher().fetch("https://arxiv.org/pdf/broken.pdf")


@respx.mock
async def test_httpx_fetcher_blocks_private_first_url() -> None:
    # The entry URL itself resolves to loopback: the fetch must be refused
    # before any outbound request is made (no SSRF to an internal service).
    route = respx.get("https://internal.test/").mock(return_value=httpx.Response(200, text="x"))

    with patch("app.utils.url_safety._resolve", _resolver({"internal.test": "127.0.0.1"})):
        with pytest.raises(FetchError):
            await HttpxFetcher().fetch("https://internal.test/")

    assert route.called is False


@respx.mock
async def test_httpx_fetcher_blocks_redirect_to_private_address() -> None:
    # A public entry URL that 302s to an internal address must be refused at
    # the redirect hop, not followed. httpx's own follow_redirects is disabled;
    # each hop is re-validated by the SSRF guard.
    respx.get("https://public.test/").mock(
        return_value=httpx.Response(302, headers={"location": "https://internal.test/secret"})
    )
    internal = respx.get("https://internal.test/secret").mock(
        return_value=httpx.Response(200, text="secret")
    )

    resolver = _resolver({"public.test": "93.184.216.34", "internal.test": "127.0.0.1"})
    with patch("app.utils.url_safety._resolve", resolver):
        with pytest.raises(FetchError):
            await HttpxFetcher().fetch("https://public.test/")

    assert internal.called is False


@respx.mock
async def test_httpx_fetcher_follows_public_redirect() -> None:
    # Control case: a redirect to another public host is followed normally.
    respx.get("https://public.test/").mock(
        return_value=httpx.Response(302, headers={"location": "https://other-public.test/page"})
    )
    respx.get("https://other-public.test/page").mock(
        return_value=httpx.Response(200, text="<html><body><main>ok</main></body></html>")
    )

    resolver = _resolver({"public.test": "93.184.216.34", "other-public.test": "93.184.216.35"})
    with patch("app.utils.url_safety._resolve", resolver):
        markdown = await HttpxFetcher().fetch("https://public.test/")

    assert "ok" in markdown


@respx.mock
async def test_httpx_fetcher_caps_streamed_response_body() -> None:
    html = (
        b"<html><body><main>"
        + b"a" * (webpage_fetch._MAX_RESPONSE_BYTES + 1)
        + b"</main></body></html>"
    )
    respx.get("https://example.com/huge").mock(return_value=httpx.Response(200, content=html))
    with (
        patch("app.utils.url_safety._resolve", _resolver({"example.com": "93.184.216.34"})),
        pytest.raises(FetchError) as exc_info,
    ):
        await HttpxFetcher().fetch("https://example.com/huge")
    assert exc_info.value.message == "response exceeded size limit"
    assert exc_info.value.url == "https://example.com/huge"


@respx.mock
async def test_httpx_fetcher_allows_a_body_at_the_cap_and_converts_in_chunks() -> None:
    prefix = b"<html><body><main>"
    suffix = b"</main></body></html>"
    body = prefix + b"a" * (webpage_fetch._MAX_RESPONSE_BYTES - len(prefix) - len(suffix)) + suffix
    assert len(body) == webpage_fetch._MAX_RESPONSE_BYTES
    respx.get("https://example.com/exact").mock(return_value=httpx.Response(200, content=body))
    with patch("app.utils.url_safety._resolve", _resolver({"example.com": "93.184.216.34"})):
        markdown = await HttpxFetcher().fetch("https://example.com/exact")
    assert "a" in markdown


@respx.mock
async def test_httpx_fetcher_decodes_the_response_charset() -> None:
    html = "<html><body><main>caf\xe9</main></body></html>".encode("latin-1")
    respx.get("https://example.com/latin").mock(
        return_value=httpx.Response(
            200, content=html, headers={"content-type": "text/html; charset=iso-8859-1"}
        )
    )
    with patch("app.utils.url_safety._resolve", _resolver({"example.com": "93.184.216.34"})):
        markdown = await HttpxFetcher().fetch("https://example.com/latin")
    assert "café" in markdown


@respx.mock
async def test_httpx_fetcher_falls_back_to_utf8_for_an_unknown_charset() -> None:
    html = "<html><body><main>café</main></body></html>".encode()
    respx.get("https://example.com/unknown-charset").mock(
        return_value=httpx.Response(
            200,
            content=html,
            headers={"content-type": "text/html; charset=not-a-codec"},
        )
    )
    with patch("app.utils.url_safety._resolve", _resolver({"example.com": "93.184.216.34"})):
        markdown = await HttpxFetcher().fetch("https://example.com/unknown-charset")
    assert "café" in markdown


class _ChunkStream(httpx.AsyncByteStream):
    def __init__(self, chunks: list[bytes]) -> None:
        self.chunks = chunks

    async def __aiter__(self):
        for chunk in self.chunks:
            yield chunk


@respx.mock
async def test_httpx_fetcher_caps_the_sum_across_streamed_chunks() -> None:
    half = webpage_fetch._MAX_RESPONSE_BYTES // 2 + 1
    stream = _ChunkStream([b"<html><body><main>", b"a" * half, b"b" * half, b"</main>"])
    respx.get("https://example.com/chunked-huge").mock(
        return_value=httpx.Response(200, stream=stream)
    )
    with (
        patch("app.utils.url_safety._resolve", _resolver({"example.com": "93.184.216.34"})),
        pytest.raises(FetchError) as exc_info,
    ):
        await HttpxFetcher().fetch("https://example.com/chunked-huge")
    assert exc_info.value.message == "response exceeded size limit"


@respx.mock
async def test_httpx_fetcher_concatenates_chunks_without_a_separator() -> None:
    stream = _ChunkStream([b"<html><body><main>hel", b"lo world</main></body></html>"])
    respx.get("https://example.com/chunked").mock(return_value=httpx.Response(200, stream=stream))

    with patch("app.utils.url_safety._resolve", _resolver({"example.com": "93.184.216.34"})):
        markdown = await HttpxFetcher().fetch("https://example.com/chunked")

    assert "hello world" in markdown
    assert "XXXX" not in markdown


@respx.mock
async def test_httpx_fetcher_replaces_invalid_utf8_bytes() -> None:
    html = b"<html><body><main>bad \xff byte</main></body></html>"
    respx.get("https://example.com/invalid-utf8").mock(
        return_value=httpx.Response(200, content=html)
    )

    with patch("app.utils.url_safety._resolve", _resolver({"example.com": "93.184.216.34"})):
        markdown = await HttpxFetcher().fetch("https://example.com/invalid-utf8")

    assert "bad \ufffd byte" in markdown


async def test_a_firecrawl_scrape_without_a_key_names_it() -> None:
    with pytest.raises(RuntimeError, match=r"^FIRECRAWL_API_KEY is not set$"):
        await FirecrawlFetcher(None).fetch("https://example.com")


def _firecrawl_returning(document: object) -> FirecrawlFetcher:
    fetcher = FirecrawlFetcher("fc-key")
    fetcher._client = MagicMock(scrape=MagicMock(return_value=document))
    return fetcher


async def test_a_firecrawl_scrape_returns_the_pages_markdown() -> None:
    fetcher = _firecrawl_returning(SimpleNamespace(markdown="# Title"))

    assert await fetcher.fetch("https://example.com") == "# Title"


@pytest.mark.parametrize("document", [SimpleNamespace(markdown=""), SimpleNamespace()])
async def test_a_firecrawl_scrape_without_markdown_fails_the_fetch(document: object) -> None:
    with pytest.raises(FetchError, match="firecrawl returned no markdown"):
        await _firecrawl_returning(document).fetch("https://example.com")
