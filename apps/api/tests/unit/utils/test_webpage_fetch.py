"""Webpage fetch failover behaviour and the httpx engine's HTML->markdown parse."""

from collections.abc import Callable
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
import respx

from app.constants.search import (
    CRAWL4AI_PAGE_TIMEOUT_MS,
    CRAWL4AI_SINGLE_TOTAL_TIMEOUT_SECONDS,
)
from app.services.run_timings import run_timings_scope
from app.utils import webpage_fetch
from app.utils.crawl4ai_utils import CrawlBatchParams
from app.utils.exceptions import FetchError
from app.utils.webpage_fetch import (
    Crawl4aiFetcher,
    FirecrawlFetcher,
    HttpxFetcher,
    WebpageFetcher,
    _extract_youtube_video_id,
    _extract_yt_initial_player_response,
    _fetch_first_success,
    _parse_caption_payload,
    _pick_caption_track,
    default_fetchers,
    domain_bot_wall_scope,
    reset_bot_wall_memory,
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
    """Binary image responses must fail loud with an actionable vision inspection hint."""
    respx.get("https://example.com/photo.jpg").mock(
        return_value=httpx.Response(
            200,
            headers={"content-type": "image/jpeg"},
            content=b"\xff\xd8\xff\xe0" + b"\x00" * 512,
        )
    )

    with pytest.raises(FetchError) as exc_info:
        await HttpxFetcher().fetch("https://example.com/photo.jpg")

    assert exc_info.value.message == (
        "binary image content-type 'image/jpeg' cannot be decoded as text; "
        "download it to ./scratch/ via bash and inspect with read() to view the pixels directly"
    )


@respx.mock
@pytest.mark.parametrize("content_type", ["audio/mpeg", "video/mp4"])
async def test_httpx_fetcher_rejects_audio_and_video_content_types(content_type: str) -> None:
    """Non-image binary media responses still fail loud with the generic binary message."""
    respx.get("https://example.com/media.bin").mock(
        return_value=httpx.Response(
            200,
            headers={"content-type": content_type},
            content=b"\x00" * 128,
        )
    )

    with pytest.raises(FetchError, match=f"binary content-type '{content_type}'"):
        await HttpxFetcher().fetch("https://example.com/media.bin")


@respx.mock
async def test_httpx_fetcher_preserves_http_images_and_strips_data_uris() -> None:
    """Real HTTP(S) images and alt-text survive markdown conversion while data URIs are stripped."""
    html = """
    <html><body><main>
      <h1>Marie Curie</h1>
      <img src="https://upload.wikimedia.org/wikipedia/commons/curie.jpg" alt="Portrait of Marie Curie">
      <img src="//upload.wikimedia.org/wikipedia/commons/thumb/lab.png" alt="Lab\nphoto">
      <img src="/static/diagram.png" alt="Relative diagram">
      <img src="data:image/svg+xml;base64,PHN2Zz48L3N2Zz4=" alt="inline svg icon">
      <img src="  DATA:image/png;base64,iVBORw0KGgo=" alt="uppercase data icon">
      <img src="javascript:alert(1)" alt="script image">
      <img alt="missing src">
      <p>Nobel laureate in physics and chemistry.</p>
    </main></body></html>
    """
    respx.get("https://en.wikipedia.org/wiki/Marie_Curie").mock(
        return_value=httpx.Response(200, text=html)
    )

    with patch("app.utils.url_safety._resolve", _resolver({"en.wikipedia.org": "208.80.154.224"})):
        markdown = await HttpxFetcher().fetch("https://en.wikipedia.org/wiki/Marie_Curie")

    assert (
        "![Portrait of Marie Curie](https://upload.wikimedia.org/wikipedia/commons/curie.jpg)"
        in markdown
    )
    assert "![Lab photo](https://upload.wikimedia.org/wikipedia/commons/thumb/lab.png)" in markdown
    assert "![Relative diagram](https://en.wikipedia.org/static/diagram.png)" in markdown
    assert "data:image/" not in markdown.lower()
    assert "inline svg icon" not in markdown
    assert "uppercase data icon" not in markdown
    assert "javascript:" not in markdown
    assert "missing src" not in markdown
    assert "Nobel laureate in physics and chemistry." in markdown


@respx.mock
async def test_httpx_fetcher_resolves_relative_images_against_redirected_url() -> None:
    """Relative image paths resolve against the post-redirect URL rather than the entry URL."""
    respx.get("https://short.test/doc").mock(
        return_value=httpx.Response(302, headers={"location": "https://docs.test/guide/page.html"})
    )
    respx.get("https://docs.test/guide/page.html").mock(
        return_value=httpx.Response(
            200,
            text='<html><body><main><img src="assets/fig1.png" alt="Figure 1"><p>Body</p></main></body></html>',
        )
    )

    resolver = _resolver({"short.test": "93.184.216.34", "docs.test": "93.184.216.35"})
    with patch("app.utils.url_safety._resolve", resolver):
        markdown = await HttpxFetcher().fetch("https://short.test/doc")

    assert "![Figure 1](https://docs.test/guide/assets/fig1.png)" in markdown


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


# ---------------------------------------------------------------------------
# Native YouTube extraction in HttpxFetcher
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("url", "expected_id"),
    [
        ("https://www.youtube.com/watch?v=L1vXCYZAYYM", "L1vXCYZAYYM"),
        ("https://youtube.com/watch?v=aircAruvnKk&t=42s", "aircAruvnKk"),
        ("https://m.youtube.com/watch?v=jNQXAC9IVRw", "jNQXAC9IVRw"),
        ("https://youtu.be/dQw4w9WgXcQ?si=abc", "dQw4w9WgXcQ"),
        ("https://www.youtube.com/shorts/L1vXCYZAYYM", "L1vXCYZAYYM"),
        ("https://www.youtube.com/@3blue1brown", None),
        ("https://www.youtube.com/watch?v=short", None),
        ("https://example.com/watch?v=L1vXCYZAYYM", None),
    ],
)
def test_extract_youtube_video_id(url: str, expected_id: str | None) -> None:
    assert _extract_youtube_video_id(url) == expected_id


def test_extract_yt_initial_player_response_handles_nested_braces_in_strings() -> None:
    payload = {
        "videoDetails": {
            "title": 'Brace {test} "quoted" \\} end',
            "author": "Channel",
            "lengthSeconds": "95",
        }
    }
    html = (
        f"<html><script>var ytInitialPlayerResponse = {json.dumps(payload)};"
        "var other = {not: 'included'};</script></html>"
    )

    extracted = _extract_yt_initial_player_response(html)

    assert extracted == payload
    assert _extract_yt_initial_player_response("<html><body>no player json</body></html>") is None


def test_pick_caption_track_prefers_manual_english_then_asr_then_first() -> None:
    fr = {"languageCode": "fr", "baseUrl": "https://www.youtube.com/api/timedtext?lang=fr"}
    en_asr = {
        "languageCode": "en",
        "kind": "asr",
        "baseUrl": "https://www.youtube.com/api/timedtext?lang=en&kind=asr",
    }
    en_manual = {
        "languageCode": "en-US",
        "baseUrl": "https://www.youtube.com/api/timedtext?lang=en-US",
    }

    assert _pick_caption_track([fr, en_asr, en_manual]) == en_manual
    assert _pick_caption_track([fr, en_asr]) == en_asr
    assert _pick_caption_track([fr]) == fr
    assert _pick_caption_track([]) is None


def test_parse_caption_payload_handles_xml_and_json3() -> None:
    srv1_xml = (
        '<?xml version="1.0" encoding="utf-8"?>'
        "<transcript>"
        '<text start="1.5" dur="2.0">Hello &amp;amp; welcome</text>'
        '<text start="4.0" dur="2.0">to the demo.</text>'
        "</transcript>"
    )
    assert _parse_caption_payload(srv1_xml) == "[0:01] Hello & welcome to the demo."

    srv3_xml = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<timedtext format="3"><body>'
        '<p t="65000" d="1200"><s>Line</s><s> one</s></p>'
        "</body></timedtext>"
    )
    assert _parse_caption_payload(srv3_xml) == "[1:05] Line one"

    json3 = json.dumps(
        {
            "events": [
                {"tStartMs": 12000, "segs": [{"utf8": "First "}, {"utf8": "part."}]},
                {"tStartMs": 50000, "segs": [{"utf8": "Next paragraph."}]},
            ]
        }
    )
    assert _parse_caption_payload(json3) == "[0:12] First part.\n\n[0:50] Next paragraph."


@respx.mock
async def test_httpx_fetcher_extracts_youtube_metadata_and_transcript() -> None:
    player_response = {
        "videoDetails": {
            "title": "Neural Networks Explained",
            "author": "Test Channel",
            "lengthSeconds": "125",
            "shortDescription": "Intro to neural nets.",
        },
        "captions": {
            "playerCaptionsTracklistRenderer": {
                "captionTracks": [
                    {
                        "languageCode": "en",
                        "baseUrl": "https://www.youtube.com/api/timedtext?v=aircAruvnKk&lang=en",
                    }
                ]
            }
        },
    }
    watch_html = f"<html><script>var ytInitialPlayerResponse = {json.dumps(player_response)};</script></html>"
    caption_xml = (
        '<transcript><text start="4.2" dur="2.0">This is a 3.</text>'
        '<text start="7.0" dur="3.0">It&#39;s handwritten.</text></transcript>'
    )
    respx.get("https://www.youtube.com/watch?v=aircAruvnKk").mock(
        return_value=httpx.Response(200, text=watch_html)
    )
    respx.get("https://www.youtube.com/api/timedtext?v=aircAruvnKk&lang=en").mock(
        return_value=httpx.Response(200, text=caption_xml)
    )

    with patch("app.utils.url_safety._resolve", _resolver({"www.youtube.com": "142.250.190.78"})):
        markdown = await HttpxFetcher().fetch("https://youtu.be/aircAruvnKk")

    assert "# Neural Networks Explained" in markdown
    assert (
        "Channel: Test Channel | Duration: 2:05 | URL: https://www.youtube.com/watch?v=aircAruvnKk"
        in markdown
    )
    assert "## Description\nIntro to neural nets." in markdown
    assert "## Transcript\n[0:04] This is a 3. It's handwritten." in markdown


@respx.mock
async def test_httpx_fetcher_retries_youtube_captions_via_innertube_on_empty_web_body() -> None:
    web_player = {
        "videoDetails": {"title": "Innertube Fallback", "author": "Author", "lengthSeconds": "60"},
        "captions": {
            "playerCaptionsTracklistRenderer": {
                "captionTracks": [
                    {
                        "languageCode": "en",
                        "baseUrl": "https://www.youtube.com/api/timedtext?v=jNQXAC9IVRw&web=1",
                    }
                ]
            }
        },
    }
    android_player = {
        "captions": {
            "playerCaptionsTracklistRenderer": {
                "captionTracks": [
                    {
                        "languageCode": "en",
                        "baseUrl": "https://www.youtube.com/api/timedtext?v=jNQXAC9IVRw&android=1",
                    }
                ]
            }
        }
    }
    watch_html = (
        f'<html><script>"INNERTUBE_API_KEY":"fake-key";'
        f"var ytInitialPlayerResponse = {json.dumps(web_player)};</script></html>"
    )
    respx.get("https://www.youtube.com/watch?v=jNQXAC9IVRw").mock(
        return_value=httpx.Response(200, text=watch_html)
    )
    respx.get("https://www.youtube.com/api/timedtext?v=jNQXAC9IVRw&web=1").mock(
        return_value=httpx.Response(200, text="")
    )
    respx.post("https://www.youtube.com/youtubei/v1/player?key=fake-key").mock(
        return_value=httpx.Response(200, json=android_player)
    )
    respx.get("https://www.youtube.com/api/timedtext?v=jNQXAC9IVRw&android=1").mock(
        return_value=httpx.Response(
            200,
            text='<timedtext format="3"><body><p t="1000">From android client.</p></body></timedtext>',
        )
    )

    with patch("app.utils.url_safety._resolve", _resolver({"www.youtube.com": "142.250.190.78"})):
        markdown = await HttpxFetcher().fetch("https://www.youtube.com/watch?v=jNQXAC9IVRw")

    assert "## Transcript\n[0:01] From android client." in markdown


@respx.mock
async def test_httpx_fetcher_youtube_without_captions_notes_unavailable() -> None:
    player_response = {
        "videoDetails": {
            "title": "Silent Video",
            "author": "Creator",
            "lengthSeconds": "30",
            "shortDescription": "",
        }
    }
    watch_html = f"<html><script>var ytInitialPlayerResponse = {json.dumps(player_response)};</script></html>"
    respx.get("https://www.youtube.com/watch?v=L1vXCYZAYYM").mock(
        return_value=httpx.Response(200, text=watch_html)
    )

    with patch("app.utils.url_safety._resolve", _resolver({"www.youtube.com": "142.250.190.78"})):
        markdown = await HttpxFetcher().fetch("https://www.youtube.com/shorts/L1vXCYZAYYM")

    assert "# Silent Video" in markdown
    assert "## Description" not in markdown
    assert "## Transcript\n[Transcript unavailable on this video]" in markdown


@respx.mock
async def test_httpx_fetcher_youtube_falls_through_when_player_response_missing() -> None:
    html = "<html><body><main><h1>Fallback Page</h1><p>Regular HTML body.</p></main></body></html>"
    respx.get("https://www.youtube.com/watch?v=L1vXCYZAYYM").mock(
        return_value=httpx.Response(200, text=html)
    )

    with patch("app.utils.url_safety._resolve", _resolver({"www.youtube.com": "142.250.190.78"})):
        markdown = await HttpxFetcher().fetch("https://www.youtube.com/watch?v=L1vXCYZAYYM")

    assert "Regular HTML body." in markdown


@respx.mock
async def test_httpx_fetcher_rejects_angular_app_root_spa_shell() -> None:
    html = (
        "<html><head><title>Profile</title><script src='/main.js'></script></head>"
        "<body><app-root>Loading profile data...</app-root></body></html>"
    )
    respx.get("https://spa.example/profile").mock(return_value=httpx.Response(200, text=html))

    with (
        patch("app.utils.url_safety._resolve", _resolver({"spa.example": "93.184.216.34"})),
        pytest.raises(FetchError, match="JS-only"),
    ):
        await HttpxFetcher().fetch("https://spa.example/profile")


@respx.mock
async def test_httpx_fetcher_uses_identifying_user_agent_for_wikimedia() -> None:
    html = "<html><body><main><h1>Lego</h1><p>Brick history.</p></main></body></html>"
    route = respx.get("https://en.wikipedia.org/wiki/Lego").mock(
        return_value=httpx.Response(200, text=html)
    )

    with patch("app.utils.url_safety._resolve", _resolver({"en.wikipedia.org": "208.80.154.224"})):
        markdown = await HttpxFetcher().fetch("https://en.wikipedia.org/wiki/Lego")

    assert "Brick history." in markdown
    assert route.calls.last.request.headers["User-Agent"].startswith("GAIA-Assistant/")


# ---------------------------------------------------------------------------
# In-run domain bot-wall memory
# ---------------------------------------------------------------------------


class _ScriptedFetcher(WebpageFetcher):
    """Test fetcher recording every URL it was asked to fetch and scripted outcomes."""

    def __init__(
        self,
        name: str,
        *,
        configured: bool = True,
        behavior: Callable[[str], str | Exception] | None = None,
    ) -> None:
        self.name = name
        self._configured = configured
        self._behavior = behavior
        self.urls_called: list[str] = []

    def is_configured(self) -> bool:
        return self._configured

    async def fetch(self, url: str) -> str:
        self.urls_called.append(url)
        if self._behavior is None:
            return f"{self.name}:{url}"
        outcome = self._behavior(url)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def _http_status_error(
    url: str, status_code: int, headers: dict[str, str] | None = None
) -> httpx.HTTPStatusError:
    req = httpx.Request("GET", url)
    resp = httpx.Response(status_code, headers=headers or {}, request=req)
    return httpx.HTTPStatusError(f"Client error '{status_code}'", request=req, response=resp)


async def test_bot_wall_memory_skips_httpx_on_same_domain_and_escalates_to_crawl4ai() -> None:
    """After httpx hits a 403/JS bot-wall on domain D, the next URL on D skips httpx straight to crawl4ai."""
    httpx_fetcher = _ScriptedFetcher(
        "httpx",
        behavior=lambda url: (
            _http_status_error(url, 403) if "walled.example" in url else f"fast-httpx:{url}"
        ),
    )
    crawl4ai_fetcher = _ScriptedFetcher("crawl4ai", behavior=lambda url: f"rendered:{url}")

    with domain_bot_wall_scope():
        first = await _fetch_first_success(
            "https://walled.example/article-1",
            fetchers=[httpx_fetcher, crawl4ai_fetcher],
        )
        second = await _fetch_first_success(
            "https://walled.example/article-2",
            fetchers=[httpx_fetcher, crawl4ai_fetcher],
        )
        # Different domain still uses fast httpx normally.
        other = await _fetch_first_success(
            "https://open.example/page",
            fetchers=[httpx_fetcher, crawl4ai_fetcher],
        )

    assert first == "rendered:https://walled.example/article-1"
    assert second == "rendered:https://walled.example/article-2"
    assert other == "fast-httpx:https://open.example/page"
    assert httpx_fetcher.urls_called == [
        "https://walled.example/article-1",
        "https://open.example/page",
    ]
    assert crawl4ai_fetcher.urls_called == [
        "https://walled.example/article-1",
        "https://walled.example/article-2",
    ]


async def test_bot_wall_memory_fast_escalates_to_browser_open_when_both_httpx_and_crawl4ai_blocked() -> (
    None
):
    """When both httpx and crawl4ai hit bot-walls on domain D, subsequent URLs on D fail fast pointing to browser_open."""
    httpx_fetcher = _ScriptedFetcher(
        "httpx",
        behavior=lambda url: FetchError("httpx returned a JS-only or blocked shell", url=url),
    )
    crawl4ai_fetcher = _ScriptedFetcher(
        "crawl4ai",
        behavior=lambda url: FetchError("Verifying your browser - Cloudflare", url=url),
    )
    unconfigured_firecrawl = FirecrawlFetcher(None)

    with domain_bot_wall_scope():
        with pytest.raises(FetchError):
            await _fetch_first_success(
                "https://cf-locked.example/p1",
                fetchers=[httpx_fetcher, crawl4ai_fetcher, unconfigured_firecrawl],
            )

        with pytest.raises(FetchError) as exc_info:
            await _fetch_first_success(
                "https://cf-locked.example/p2",
                fetchers=[httpx_fetcher, crawl4ai_fetcher, unconfigured_firecrawl],
            )

    assert "anti-bot" in exc_info.value.message.lower()
    assert "browser_open" in exc_info.value.message
    # Neither engine was invoked a second time on the blocked domain.
    assert httpx_fetcher.urls_called == ["https://cf-locked.example/p1"]
    assert crawl4ai_fetcher.urls_called == ["https://cf-locked.example/p1"]


async def test_non_bot_wall_http_404_does_not_poison_domain_memory() -> None:
    """A 404 on one path must NOT cause httpx to be skipped for other valid pages on the same domain."""
    httpx_fetcher = _ScriptedFetcher(
        "httpx",
        behavior=lambda url: (
            _http_status_error(url, 404) if url.endswith("/missing") else f"ok:{url}"
        ),
    )
    crawl4ai_fetcher = _ScriptedFetcher("crawl4ai", behavior=lambda url: f"crawl:{url}")

    with domain_bot_wall_scope():
        await _fetch_first_success(
            "https://docs.example/missing",
            fetchers=[httpx_fetcher, crawl4ai_fetcher],
        )
        ok = await _fetch_first_success(
            "https://docs.example/valid",
            fetchers=[httpx_fetcher, crawl4ai_fetcher],
        )

    assert ok == "ok:https://docs.example/valid"
    assert httpx_fetcher.urls_called == [
        "https://docs.example/missing",
        "https://docs.example/valid",
    ]


async def test_bot_wall_memory_is_isolated_between_runs_and_shared_across_gather() -> None:
    """Run B must not inherit Run A's bot-walled domains, while gather tasks inside Run A share memory."""
    import asyncio

    httpx_a = _ScriptedFetcher("httpx", behavior=lambda url: _http_status_error(url, 403))
    crawl_a = _ScriptedFetcher("crawl4ai", behavior=lambda url: f"crawl-a:{url}")

    with run_timings_scope():
        # First call inside a gathered child task marks the domain in Run A's shared memory.
        (first,) = await asyncio.gather(
            _fetch_first_success("https://iso.example/one", fetchers=[httpx_a, crawl_a])
        )
        # Subsequent call in Run A skips httpx.
        second = await _fetch_first_success("https://iso.example/two", fetchers=[httpx_a, crawl_a])

    assert first == "crawl-a:https://iso.example/one"
    assert second == "crawl-a:https://iso.example/two"
    assert httpx_a.urls_called == ["https://iso.example/one"]

    # Separate run (Run B) starts clean and tries httpx normally.
    httpx_b = _ScriptedFetcher("httpx", behavior=lambda url: f"httpx-b:{url}")
    crawl_b = _ScriptedFetcher("crawl4ai", behavior=lambda url: f"crawl-b:{url}")

    with run_timings_scope():
        run_b_result = await _fetch_first_success(
            "https://iso.example/two", fetchers=[httpx_b, crawl_b]
        )

    assert run_b_result == "httpx-b:https://iso.example/two"
    assert httpx_b.urls_called == ["https://iso.example/two"]
    assert crawl_b.urls_called == []


async def test_reset_bot_wall_memory_clears_unscoped_fallback() -> None:
    reset_bot_wall_memory()
    httpx_1 = _ScriptedFetcher("httpx", behavior=lambda url: _http_status_error(url, 403))
    crawl_1 = _ScriptedFetcher("crawl4ai", behavior=lambda url: f"crawl:{url}")

    await _fetch_first_success("https://fallback.example/a", fetchers=[httpx_1, crawl_1])
    await _fetch_first_success("https://fallback.example/b", fetchers=[httpx_1, crawl_1])
    assert httpx_1.urls_called == ["https://fallback.example/a"]

    reset_bot_wall_memory()
    httpx_2 = _ScriptedFetcher("httpx", behavior=lambda url: f"fresh:{url}")
    result = await _fetch_first_success("https://fallback.example/c", fetchers=[httpx_2, crawl_1])
    assert result == "fresh:https://fallback.example/c"
    assert httpx_2.urls_called == ["https://fallback.example/c"]
    reset_bot_wall_memory()
