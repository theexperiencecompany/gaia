"""Unit tests for app.utils.internet_utils — URL validation, scraping, and metadata fetching."""

import socket
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import HTTPException
import httpx
import pytest

from app.models.search_models import SearchUrlDocument, URLResponse
from app.utils.internet_utils import (
    fetch_url_metadata,
    scrape_url_metadata,
)
from tests.helpers import last_await, unchecked

_SCRAPED = URLResponse(
    title="Scraped Title",
    description="Scraped Desc",
    favicon="https://example.com/scraped-fav.ico",
    website_name="ScrapedSite",
    website_image="https://example.com/scraped.png",
    url="https://example.com",
)

# ---------------------------------------------------------------------------
# scrape_url_metadata
# ---------------------------------------------------------------------------


FULL_HTML = """
<html>
<head>
    <title>  Test Page  </title>
    <meta name="description" content="A test description">
    <meta property="og:site_name" content="TestSite">
    <meta property="og:image" content="https://example.com/og.png">
    <link rel="icon" href="/favicon.ico">
</head>
<body></body>
</html>
"""

HTML_RELATIVE_FAVICON = """
<html>
<head>
    <title>Relative Favicon</title>
    <link rel="icon" href="/static/icon.png">
</head>
<body></body>
</html>
"""

HTML_NO_TITLE = """
<html>
<head>
    <meta name="description" content="desc">
</head>
<body></body>
</html>
"""

HTML_OG_IMAGE_AS_WEBSITE_IMAGE = """
<html>
<head>
    <title>OG Page</title>
    <meta property="og:image" content="https://example.com/og-img.jpg">
</head>
<body></body>
</html>
"""

HTML_LOGO_TAG = """
<html>
<head>
    <title>Logo Page</title>
    <meta property="og:logo" content="/logo.svg">
    <meta property="og:image" content="https://example.com/og-img.jpg">
</head>
<body></body>
</html>
"""

HTML_OG_DESCRIPTION_ONLY = """
<html>
<head>
    <title>OG Desc</title>
    <meta property="og:description" content="OG description text">
</head>
<body></body>
</html>
"""

HTML_APPLICATION_NAME = """
<html>
<head>
    <title>App Name</title>
    <meta name="application-name" content="MyApp">
</head>
<body></body>
</html>
"""

HTML_SHORTCUT_ICON = """
<html>
<head>
    <title>Shortcut</title>
    <link rel="shortcut icon" href="/shortcut.ico">
</head>
<body></body>
</html>
"""

HTML_APPLE_TOUCH_ICON = """
<html>
<head>
    <title>Apple Touch</title>
    <link rel="apple-touch-icon" href="https://example.com/apple-touch.png">
</head>
<body></body>
</html>
"""

HTML_LOGO_LINK_TAG = """
<html>
<head>
    <title>Logo Link</title>
    <link rel="logo" href="/link-logo.png">
</head>
<body></body>
</html>
"""

HTML_EMPTY = """
<html>
<head></head>
<body></body>
</html>
"""


def _mock_response(text: str, status_code: int = 200) -> MagicMock:
    """Create a mock httpx.Response."""
    response = MagicMock(spec=httpx.Response)
    response.text = text
    # Production code uses response.content[:MAX] for BeautifulSoup — supply bytes.
    response.content = text.encode()
    response.status_code = status_code
    # Production code uses manual redirect loop with follow_redirects=False.
    # Set is_redirect=False so the loop exits immediately on the first response.
    response.is_redirect = False
    response.raise_for_status = MagicMock()
    if status_code >= 400:
        response.raise_for_status.side_effect = httpx.HTTPStatusError(
            message="Error",
            request=MagicMock(spec=httpx.Request),
            response=response,
        )
    return response


class TestScrapeUrlMetadata:
    """Tests for scrape_url_metadata."""

    @patch("app.utils.internet_utils.httpx.AsyncClient")
    async def test_full_html_success(self, mock_client_cls: MagicMock) -> None:
        """Full HTML with title, description, favicon, og:image returns populated dict."""
        mock_client = AsyncMock()
        mock_client.get.return_value = _mock_response(FULL_HTML)
        mock_client_cls.return_value.__aenter__.return_value = mock_client

        result = await scrape_url_metadata("https://example.com")

        assert result.title == "Test Page"
        assert result.description == "A test description"
        assert result.favicon == "https://example.com/favicon.ico"
        assert result.website_name == "TestSite"
        # og:image becomes website_image when no logo tag is present
        assert result.website_image == "https://example.com/og.png"
        assert result.url == "https://example.com"

    @patch("app.utils.internet_utils.httpx.AsyncClient")
    async def test_http_error_returns_empty_metadata(self, mock_client_cls: MagicMock) -> None:
        """HTTP error (4xx/5xx) returns dict with all-None fields except url."""
        mock_client = AsyncMock()
        mock_client.get.return_value = _mock_response("", status_code=500)
        mock_client_cls.return_value.__aenter__.return_value = mock_client

        result = await scrape_url_metadata("https://example.com/fail")

        assert result.title is None
        assert result.description is None
        assert result.favicon is None
        assert result.website_name is None
        assert result.website_image is None
        assert result.url == "https://example.com/fail"

    @patch("app.utils.internet_utils.httpx.AsyncClient")
    async def test_timeout_returns_empty_metadata(self, mock_client_cls: MagicMock) -> None:
        """Timeout during request returns dict with all-None fields except url."""
        mock_client = AsyncMock()
        mock_client.get.side_effect = httpx.TimeoutException("timed out")
        mock_client_cls.return_value.__aenter__.return_value = mock_client

        result = await scrape_url_metadata("https://slow.example.com")

        assert result.title is None
        assert result.description is None
        assert result.favicon is None
        assert result.website_name is None
        assert result.website_image is None
        assert result.url == "https://slow.example.com"

    @patch("app.utils.internet_utils.httpx.AsyncClient")
    async def test_connection_error_returns_empty_metadata(
        self, mock_client_cls: MagicMock
    ) -> None:
        """Connection error returns dict with all-None fields except url."""
        mock_client = AsyncMock()
        mock_client.get.side_effect = httpx.ConnectError("connection refused")
        mock_client_cls.return_value.__aenter__.return_value = mock_client

        result = await scrape_url_metadata("https://down.example.com")

        assert result.title is None
        assert result.url == "https://down.example.com"

    @patch("app.utils.internet_utils.httpx.AsyncClient")
    async def test_missing_title(self, mock_client_cls: MagicMock) -> None:
        """HTML without a <title> tag yields None title."""
        mock_client = AsyncMock()
        mock_client.get.return_value = _mock_response(HTML_NO_TITLE)
        mock_client_cls.return_value.__aenter__.return_value = mock_client

        result = await scrape_url_metadata("https://example.com")

        assert result.title is None
        assert result.description == "desc"

    @patch("app.utils.internet_utils.httpx.AsyncClient")
    async def test_relative_favicon_converted_to_absolute(self, mock_client_cls: MagicMock) -> None:
        """Relative favicon href is joined with the base URL to form an absolute path."""
        mock_client = AsyncMock()
        mock_client.get.return_value = _mock_response(HTML_RELATIVE_FAVICON)
        mock_client_cls.return_value.__aenter__.return_value = mock_client

        result = await scrape_url_metadata("https://example.com/page")

        assert result.favicon == "https://example.com/static/icon.png"

    @patch("app.utils.internet_utils.httpx.AsyncClient")
    async def test_og_image_used_as_website_image(self, mock_client_cls: MagicMock) -> None:
        """When no logo tag is present, og:image is used as website_image."""
        mock_client = AsyncMock()
        mock_client.get.return_value = _mock_response(HTML_OG_IMAGE_AS_WEBSITE_IMAGE)
        mock_client_cls.return_value.__aenter__.return_value = mock_client

        result = await scrape_url_metadata("https://example.com")

        assert result.website_image == "https://example.com/og-img.jpg"

    @patch("app.utils.internet_utils.httpx.AsyncClient")
    async def test_logo_tag_takes_precedence_over_og_image(
        self, mock_client_cls: MagicMock
    ) -> None:
        """When og:logo meta tag is present, it is used as website_image instead of og:image."""
        mock_client = AsyncMock()
        mock_client.get.return_value = _mock_response(HTML_LOGO_TAG)
        mock_client_cls.return_value.__aenter__.return_value = mock_client

        result = await scrape_url_metadata("https://example.com")

        assert result.website_image == "https://example.com/logo.svg"

    @patch("app.utils.internet_utils.httpx.AsyncClient")
    async def test_og_description_fallback(self, mock_client_cls: MagicMock) -> None:
        """og:description is used when meta name=description is absent."""
        mock_client = AsyncMock()
        mock_client.get.return_value = _mock_response(HTML_OG_DESCRIPTION_ONLY)
        mock_client_cls.return_value.__aenter__.return_value = mock_client

        result = await scrape_url_metadata("https://example.com")

        assert result.description == "OG description text"

    @patch("app.utils.internet_utils.httpx.AsyncClient")
    async def test_application_name_fallback(self, mock_client_cls: MagicMock) -> None:
        """application-name meta tag is used when og:site_name is absent."""
        mock_client = AsyncMock()
        mock_client.get.return_value = _mock_response(HTML_APPLICATION_NAME)
        mock_client_cls.return_value.__aenter__.return_value = mock_client

        result = await scrape_url_metadata("https://example.com")

        assert result.website_name == "MyApp"

    @patch("app.utils.internet_utils.httpx.AsyncClient")
    async def test_shortcut_icon_fallback(self, mock_client_cls: MagicMock) -> None:
        """Shortcut icon link tag is used when rel=icon is absent."""
        mock_client = AsyncMock()
        mock_client.get.return_value = _mock_response(HTML_SHORTCUT_ICON)
        mock_client_cls.return_value.__aenter__.return_value = mock_client

        result = await scrape_url_metadata("https://example.com")

        assert result.favicon == "https://example.com/shortcut.ico"

    @patch("app.utils.internet_utils.httpx.AsyncClient")
    async def test_apple_touch_icon_fallback(self, mock_client_cls: MagicMock) -> None:
        """apple-touch-icon link tag is used when other icon tags are absent."""
        mock_client = AsyncMock()
        mock_client.get.return_value = _mock_response(HTML_APPLE_TOUCH_ICON)
        mock_client_cls.return_value.__aenter__.return_value = mock_client

        result = await scrape_url_metadata("https://example.com")

        assert result.favicon == "https://example.com/apple-touch.png"

    @patch("app.utils.internet_utils.httpx.AsyncClient")
    async def test_logo_link_tag_used_as_website_image(self, mock_client_cls: MagicMock) -> None:
        """Link rel=logo tag href is used as website_image."""
        mock_client = AsyncMock()
        mock_client.get.return_value = _mock_response(HTML_LOGO_LINK_TAG)
        mock_client_cls.return_value.__aenter__.return_value = mock_client

        result = await scrape_url_metadata("https://example.com")

        assert result.website_image == "https://example.com/link-logo.png"

    @patch("app.utils.internet_utils.httpx.AsyncClient")
    async def test_empty_html_returns_all_none(self, mock_client_cls: MagicMock) -> None:
        """Completely empty HTML returns all-None fields except url."""
        mock_client = AsyncMock()
        mock_client.get.return_value = _mock_response(HTML_EMPTY)
        mock_client_cls.return_value.__aenter__.return_value = mock_client

        result = await scrape_url_metadata("https://example.com")

        assert result.title is None
        assert result.description is None
        assert result.favicon is None
        assert result.website_name is None
        assert result.website_image is None
        assert result.url == "https://example.com"

    @patch("app.utils.internet_utils.httpx.AsyncClient")
    async def test_og_image_used_as_favicon_fallback(self, mock_client_cls: MagicMock) -> None:
        """When no favicon link tag exists, og:image is used as favicon fallback."""
        mock_client = AsyncMock()
        mock_client.get.return_value = _mock_response(HTML_OG_IMAGE_AS_WEBSITE_IMAGE)
        mock_client_cls.return_value.__aenter__.return_value = mock_client

        result = await scrape_url_metadata("https://example.com")

        # favicon = favicon or og_image — since no favicon link tag, og_image is used
        assert result.favicon == "https://example.com/og-img.jpg"

    @patch("app.utils.internet_utils.httpx.AsyncClient")
    async def test_unexpected_exception_returns_empty_metadata(
        self, mock_client_cls: MagicMock
    ) -> None:
        """Unexpected exceptions (e.g. parsing errors) are caught and return empty metadata."""
        mock_client = AsyncMock()
        mock_client.get.side_effect = RuntimeError("unexpected")
        mock_client_cls.return_value.__aenter__.return_value = mock_client

        result = await scrape_url_metadata("https://example.com")

        assert result.title is None
        assert result.url == "https://example.com"


# ---------------------------------------------------------------------------
# fetch_url_metadata
# ---------------------------------------------------------------------------


class TestFetchUrlMetadata:
    """Tests for fetch_url_metadata."""

    async def test_invalid_url_raises_http_exception(self) -> None:
        """Invalid URL raises HTTPException with 400 status."""
        with pytest.raises(Exception) as exc_info:
            await fetch_url_metadata("ftp://bad.example.com")

        from fastapi import HTTPException

        assert isinstance(exc_info.value, HTTPException)
        assert exc_info.value.status_code == 400
        # ftp:// triggers the scheme guard, not the parse guard
        assert "Only http(s) URLs are allowed" in exc_info.value.detail

    @patch("app.utils.internet_utils.set_cache", new_callable=AsyncMock)
    @patch("app.utils.internet_utils.search_url_repository")
    @patch("app.utils.internet_utils.get_cache", new_callable=AsyncMock)
    async def test_cache_hit_returns_cached_data(
        self,
        mock_get_cache: AsyncMock,
        mock_repo: MagicMock,
        mock_set_cache: AsyncMock,
    ) -> None:
        """When cache has the URL metadata, it is returned directly without DB or scrape."""
        cached_data = {
            "title": "Cached Title",
            "description": "Cached Desc",
            "favicon": "https://example.com/fav.ico",
            "website_name": "CachedSite",
            "website_image": "https://example.com/img.png",
            "url": "https://example.com",
        }
        mock_get_cache.return_value = cached_data
        mock_repo.get_by_url = AsyncMock()

        result = await fetch_url_metadata("https://example.com")

        mock_get_cache.assert_awaited_once_with("url_metadata:https://example.com")
        # DB should not be queried when cache hits.
        mock_repo.get_by_url.assert_not_awaited()
        mock_set_cache.assert_not_awaited()
        assert result.title == "Cached Title"
        # URLResponse.url is a plain str — no trailing-slash normalisation
        assert result.url == "https://example.com"

    @patch("app.utils.internet_utils.set_cache", new_callable=AsyncMock)
    @patch("app.utils.internet_utils.search_url_repository")
    @patch("app.utils.internet_utils.get_cache", new_callable=AsyncMock)
    async def test_db_hit_returns_db_data(
        self,
        mock_get_cache: AsyncMock,
        mock_repo: MagicMock,
        mock_set_cache: AsyncMock,
    ) -> None:
        """When cache misses but DB has the data, it is returned from the repository."""
        mock_get_cache.return_value = None

        stored = SearchUrlDocument(
            url="https://example.com",
            title="DB Title",
            description="DB Desc",
            favicon="https://example.com/db-fav.ico",
            website_name="DBSite",
            website_image=None,
        )
        mock_repo.get_by_url = AsyncMock(return_value=stored)

        result = await fetch_url_metadata("https://example.com")

        mock_get_cache.assert_awaited_once()
        mock_repo.get_by_url.assert_awaited_once_with("https://example.com")
        # Should not re-scrape or re-cache
        mock_set_cache.assert_not_awaited()
        assert result.title == "DB Title"

    @patch("app.utils.internet_utils.set_cache", new_callable=AsyncMock)
    @patch("app.utils.internet_utils.search_url_repository")
    @patch("app.utils.internet_utils.get_cache", new_callable=AsyncMock)
    @patch("app.utils.internet_utils.scrape_url_metadata", new_callable=AsyncMock)
    async def test_cache_and_db_miss_scrapes_stores_and_caches(
        self,
        mock_scrape: AsyncMock,
        mock_get_cache: AsyncMock,
        mock_repo: MagicMock,
        mock_set_cache: AsyncMock,
    ) -> None:
        """When both cache and DB miss, scrapes the URL, stores it, caches, and returns."""
        mock_get_cache.return_value = None
        mock_repo.get_by_url = AsyncMock(return_value=None)
        mock_repo.store_if_absent = AsyncMock()

        mock_scrape.return_value = _SCRAPED

        result = await fetch_url_metadata("https://example.com")

        mock_scrape.assert_awaited_once_with("https://example.com", hop_allowed=None)
        stored = last_await(mock_repo.store_if_absent).args[0]
        assert isinstance(stored, SearchUrlDocument)
        assert stored.url == "https://example.com" and stored.title == "Scraped Title"
        # The cached value stays the plain dict the frontend contract expects.
        mock_set_cache.assert_awaited_once_with(
            "url_metadata:https://example.com",
            {
                "title": "Scraped Title",
                "description": "Scraped Desc",
                "favicon": "https://example.com/scraped-fav.ico",
                "website_name": "ScrapedSite",
                "website_image": "https://example.com/scraped.png",
                "url": "https://example.com",
            },
            864000,
        )
        assert result.title == "Scraped Title"
        assert result.website_image == "https://example.com/scraped.png"

    async def test_empty_string_url_raises_http_exception(self) -> None:
        """Empty string URL raises HTTPException."""
        with pytest.raises(Exception) as exc_info:
            await fetch_url_metadata("")

        from fastapi import HTTPException

        assert isinstance(exc_info.value, HTTPException)
        assert exc_info.value.status_code == 400

    async def test_none_url_raises_http_exception(self) -> None:
        """None URL raises HTTPException."""
        with pytest.raises(Exception) as exc_info:
            await fetch_url_metadata(unchecked(None))

        from fastapi import HTTPException

        assert isinstance(exc_info.value, HTTPException)
        assert exc_info.value.status_code == 400

    @patch("app.utils.internet_utils._validate_url_for_fetch", new_callable=AsyncMock)
    @patch("app.utils.internet_utils.set_cache", new_callable=AsyncMock)
    @patch("app.utils.internet_utils.search_url_repository")
    @patch("app.utils.internet_utils.get_cache", new_callable=AsyncMock)
    async def test_cache_key_format(
        self,
        mock_get_cache: AsyncMock,
        mock_repo: MagicMock,
        mock_set_cache: AsyncMock,
        mock_validate: AsyncMock,
    ) -> None:
        """Cache key follows the 'url_metadata:{url}' format."""
        cached_data = {
            "title": "T",
            "description": None,
            "favicon": None,
            "website_name": None,
            "website_image": None,
            "url": "https://specific.example.com/path?q=1",
        }
        mock_get_cache.return_value = cached_data

        await fetch_url_metadata("https://specific.example.com/path?q=1")

        mock_get_cache.assert_awaited_once_with(
            "url_metadata:https://specific.example.com/path?q=1"
        )

    @patch("app.utils.internet_utils.set_cache", new_callable=AsyncMock)
    @patch("app.utils.internet_utils.search_url_repository")
    @patch("app.utils.internet_utils.get_cache", new_callable=AsyncMock)
    @patch("app.utils.internet_utils.scrape_url_metadata", new_callable=AsyncMock)
    async def test_cache_ttl_is_864000(
        self,
        mock_scrape: AsyncMock,
        mock_get_cache: AsyncMock,
        mock_repo: MagicMock,
        mock_set_cache: AsyncMock,
    ) -> None:
        """Cache TTL is set to 864000 seconds (10 days)."""
        mock_get_cache.return_value = None
        mock_repo.get_by_url = AsyncMock(return_value=None)
        mock_repo.store_if_absent = AsyncMock()
        mock_scrape.return_value = URLResponse(url="https://example.com")

        await fetch_url_metadata("https://example.com")

        # Third positional arg to set_cache is the TTL
        call_args = mock_set_cache.call_args
        assert call_args[0][2] == 864000


# ---------------------------------------------------------------------------
# SSRF guard — DNS resolution path
# ---------------------------------------------------------------------------


class TestSsrfGuardResolution:
    """Tests for the DNS-resolution branch of the SSRF guard."""

    @patch("asyncio.get_running_loop")
    async def test_unparseable_resolved_address_rejects_url(
        self, mock_get_running_loop: MagicMock
    ) -> None:
        """A resolved address ipaddress cannot parse raises a 400 and never fetches."""
        mock_loop = MagicMock()
        mock_loop.getaddrinfo = AsyncMock(
            return_value=[
                (
                    socket.AF_INET,
                    socket.SOCK_STREAM,
                    socket.IPPROTO_TCP,
                    "",
                    ("not-an-ip-address", 0),
                )
            ]
        )
        mock_get_running_loop.return_value = mock_loop

        with pytest.raises(HTTPException) as exc_info:
            await fetch_url_metadata("http://example.com")

        assert exc_info.value.status_code == 400
        assert exc_info.value.detail == "URL host resolves to an unsupported address."
        mock_loop.getaddrinfo.assert_awaited_once()


# ---------------------------------------------------------------------------
# redirect policy: the public link-preview route allows only its own hosts per hop
# ---------------------------------------------------------------------------

_REAL_ASYNC_CLIENT = httpx.AsyncClient


def _only_github(url: str) -> bool:
    return httpx.URL(url).host == "github.com"


def _serve(pages: dict[str, httpx.Response], requested: list[str]) -> MagicMock:
    """Answer httpx requests from pages by URL, recording every URL asked for."""

    def answer(request: httpx.Request) -> httpx.Response:
        requested.append(str(request.url))
        return pages[str(request.url)]

    def client(
        *, transport: httpx.AsyncHTTPTransport, timeout: httpx.Timeout, follow_redirects: bool
    ) -> httpx.AsyncClient:
        del transport  # the network is what these pages stand in for
        assert (timeout, follow_redirects) == (httpx.Timeout(10.0, connect=5.0), False)
        return _REAL_ASYNC_CLIENT(
            transport=httpx.MockTransport(answer),
            timeout=timeout,
            follow_redirects=follow_redirects,
        )

    return MagicMock(side_effect=client)


async def test_a_redirect_off_the_policy_is_refused_without_fetching_it():
    requested: list[str] = []
    pages = {
        "https://github.com/old": httpx.Response(
            302, headers={"location": "https://evil.example/x"}
        ),
    }
    with (
        patch("app.utils.internet_utils.httpx.AsyncClient", _serve(pages, requested)),
        patch("app.utils.internet_utils._validate_url_for_fetch", new_callable=AsyncMock),
    ):
        with pytest.raises(HTTPException) as refused:
            await scrape_url_metadata("https://github.com/old", hop_allowed=_only_github)

    assert refused.value.status_code == 400
    assert refused.value.detail == "Redirect target is not allowed."
    assert requested == ["https://github.com/old"]


async def test_a_redirect_within_the_policy_is_followed():
    requested: list[str] = []
    pages = {
        "https://github.com/old": httpx.Response(301, headers={"location": "/new"}),
        "https://github.com/new": httpx.Response(200, text="<title>Moved</title>"),
    }
    with (
        patch("app.utils.internet_utils.httpx.AsyncClient", _serve(pages, requested)),
        patch("app.utils.internet_utils._validate_url_for_fetch", new_callable=AsyncMock),
    ):
        page = await scrape_url_metadata("https://github.com/old", hop_allowed=_only_github)

    assert page.title == "Moved"
    assert requested == ["https://github.com/old", "https://github.com/new"]


async def test_without_a_policy_a_redirect_to_any_public_host_is_followed():
    requested: list[str] = []
    pages = {
        "https://a.example/": httpx.Response(302, headers={"location": "https://b.example/"}),
        "https://b.example/": httpx.Response(200, text="<title>B</title>"),
    }
    with (
        patch("app.utils.internet_utils.httpx.AsyncClient", _serve(pages, requested)),
        patch("app.utils.internet_utils._validate_url_for_fetch", new_callable=AsyncMock),
    ):
        page = await scrape_url_metadata("https://a.example/")

    assert page.title == "B"


async def test_fetch_url_metadata_hands_its_redirect_policy_to_the_scraper():
    with (
        patch("app.utils.internet_utils._validate_url_for_fetch", new_callable=AsyncMock),
        patch("app.utils.internet_utils.get_cache", new_callable=AsyncMock, return_value=None),
        patch("app.utils.internet_utils.set_cache", new_callable=AsyncMock),
        patch("app.utils.internet_utils.search_url_repository") as repository,
        patch(
            "app.utils.internet_utils.scrape_url_metadata",
            new_callable=AsyncMock,
            return_value=_SCRAPED,
        ) as scrape,
    ):
        repository.get_by_url = AsyncMock(return_value=None)
        repository.store_if_absent = AsyncMock()
        await fetch_url_metadata("https://github.com/x", hop_allowed=_only_github)

    scrape.assert_awaited_once_with("https://github.com/x", hop_allowed=_only_github)
