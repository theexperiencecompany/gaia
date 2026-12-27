"""Webpage fetching with automatic engine failover.

A URL is rendered to markdown by the first engine that succeeds:
    Crawl4AI (free headless render) -> Firecrawl (managed, free credits) -> httpx
httpx has no external dependency, so it is always the final backstop. The chain
result is cached, so repeated fetches of the same URL never re-hit any engine.

Full page content is returned untruncated; callers decide on any length limits.
"""

from abc import ABC, abstractmethod
import asyncio
import time
from typing import Any, cast, override
from urllib.parse import urlparse

from bs4 import BeautifulSoup
from firecrawl import FirecrawlApp
import html2text
import httpx

from app.constants.cache import WEBPAGE_FETCH_CACHE_TTL
from app.constants.providers import CredentialProviderName
from app.constants.search import (
    CRAWL4AI_PAGE_TIMEOUT_MS,
    CRAWL4AI_SINGLE_TOTAL_TIMEOUT_SECONDS,
)
from app.decorators.caching import Cacheable
from app.services.providers.provider_credentials_service import (
    ProviderConfig,
    resolve as resolve_firecrawl_config,
)
from app.utils.configured import configured
from app.utils.crawl4ai_utils import CrawlBatchParams, batch_fetch_with_crawl4ai
from app.utils.exceptions import FetchError
from app.utils.url_safety import assert_public_http_url, checked_transport, open_public_http_url
from shared.py.wide_events import log

_BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.5",
}
_HTTPX_TIMEOUT = 15.0
_MAX_RESPONSE_BYTES = 2 * 1024 * 1024
_FIRECRAWL_BLOCK_MARKERS = ("401", "403", "500", "blocked", "bot", "timeout")
_NON_CONTENT_TAGS = ["script", "style", "nav", "footer", "aside", "iframe", "noscript", "head"]


def _elapsed_ms(start: float) -> float:
    return round((time.monotonic() - start) * 1000, 1)


async def _ensure_url_allowed(url: str) -> None:
    """SSRF guard for the agent-controlled fetch URL (delegates to the shared policy).

    Raises FetchError if the URL isn't HTTP(S) or resolves to a non-public
    address (loopback, private, link-local incl. cloud metadata, or reserved).
    """
    try:
        await assert_public_http_url(url)
    except ValueError as e:
        raise FetchError(str(e), url=url) from e


class WebpageFetcher(ABC):
    """One webpage-fetching engine. fetch returns markdown or raises FetchError."""

    name: str

    @abstractmethod
    def is_configured(self) -> bool:
        """Whether this engine has what it needs to run."""

    @abstractmethod
    async def fetch(self, url: str) -> str:
        """Render url to markdown, raising FetchError on failure."""


class Crawl4aiFetcher(WebpageFetcher):
    """Headless-Chromium fetcher (primary; free, renders JS)."""

    name = "crawl4ai"

    @override
    def is_configured(self) -> bool:
        """Return True unconditionally — no external credentials required."""
        return True

    @override
    async def fetch(self, url: str) -> str:
        """Render the page with crawl4ai and return its markdown."""
        contents, errors = await batch_fetch_with_crawl4ai(
            [url],
            CrawlBatchParams(
                page_timeout_ms=CRAWL4AI_PAGE_TIMEOUT_MS,
                total_timeout_seconds=CRAWL4AI_SINGLE_TOTAL_TIMEOUT_SECONDS,
                semaphore_count=1,
                context_name="webpage_fetch",
                thorough=True,
            ),
        )
        content = contents.get(url, "")
        if content.strip():
            return content
        raise FetchError(errors.get(url, "crawl4ai returned no content"), url=url)


class FirecrawlFetcher(WebpageFetcher):
    """Managed scraper fallback (free credits; good against bot-walls)."""

    name = "firecrawl"

    def __init__(self, api_key: str | None) -> None:
        # Resolved per fetch chain by default_fetchers: credential store →
        # env (resolve applies the env fallback itself).
        self._api_key = api_key
        self._client: FirecrawlApp | None = None

    @override
    def is_configured(self) -> bool:
        """Report whether a Firecrawl API key is configured.

        The resolved key, not the env var: a key saved in the credential store
        reaches this fetcher through default_fetchers and would otherwise be
        reported unconfigured.
        """
        return bool(self._api_key)

    def _get_client(self) -> FirecrawlApp:
        if self._client is None:
            self._client = FirecrawlApp(api_key=configured(self._api_key, "FIRECRAWL_API_KEY"))
        return self._client

    @override
    async def fetch(self, url: str) -> str:
        """Scrape the page via Firecrawl, retrying once through the stealth proxy."""
        client = self._get_client()
        try:
            document = await asyncio.to_thread(client.scrape, url, formats=["markdown"])
        except Exception as e:
            # Retry once through the stealth proxy when the failure looks like a block.
            if not any(marker in str(e).lower() for marker in _FIRECRAWL_BLOCK_MARKERS):
                raise FetchError(f"firecrawl error: {e}", url=url) from e
            document = await asyncio.to_thread(
                client.scrape, url, formats=["markdown"], proxy="stealth"
            )
        markdown = cast("str | None", getattr(document, "markdown", None))
        if markdown:
            return markdown
        raise FetchError("firecrawl returned no markdown", url=url)


class HttpxFetcher(WebpageFetcher):
    """Keyless last-resort fetcher (httpx + BeautifulSoup + html2text)."""

    name = "httpx"

    @override
    def is_configured(self) -> bool:
        """Return True unconditionally — pure-Python, no external service."""
        return True

    @override
    async def fetch(self, url: str) -> str:
        """Fetch the page over HTTP and convert its main content to markdown."""
        async with httpx.AsyncClient(
            transport=checked_transport(),
            timeout=_HTTPX_TIMEOUT,
            follow_redirects=False,
            headers=_BROWSER_HEADERS,
        ) as client:
            try:
                async with open_public_http_url(
                    url, lambda hop: client.stream("GET", hop)
                ) as response:
                    response.raise_for_status()
                    content_type = (
                        (response.headers.get("content-type") or "").split(";")[0].strip().lower()
                    )
                    if (
                        content_type.startswith(("image/", "audio/", "video/"))
                        or content_type == "application/octet-stream"
                    ):
                        raise FetchError(
                            f"binary content-type '{content_type}' cannot be decoded as text",
                            url=url,
                        )
                    chunks: list[bytes] = []
                    total = 0
                    async for chunk in response.aiter_bytes():
                        total += len(chunk)
                        if total > _MAX_RESPONSE_BYTES:
                            raise FetchError("response exceeded size limit", url=url)
                        chunks.append(chunk)
                    # Typed optional, but httpx falls back to utf-8 itself.
                    encoding = cast(str, response.encoding)
                    html = b"".join(chunks).decode(encoding, errors="replace")
            except ValueError as e:
                raise FetchError(str(e), url=url) from e

        soup = BeautifulSoup(html, "lxml")
        for tag in soup(_NON_CONTENT_TAGS):
            tag.decompose()
        node = (
            soup.find("main")
            or soup.find("article")
            or soup.find(id="content")
            or soup.find(id="main-content")
            or soup.find(class_="content")
            or soup.body
        )

        converter = html2text.HTML2Text()
        converter.ignore_links = False
        converter.ignore_images = True
        converter.body_width = 0
        markdown = converter.handle(str(node) if node else str(soup)).strip()
        if not markdown:
            raise FetchError("httpx returned empty content", url=url)
        return markdown


async def default_fetchers() -> list[WebpageFetcher]:
    """Return the fetch waterfall, cheapest/most-capable first.

    The Firecrawl key resolves per chain through the credential store (with
    the service's env fallback), so a key configured in Settings works without
    a restart and wins over the environment.
    """
    config: ProviderConfig | None = await resolve_firecrawl_config(CredentialProviderName.FIRECRAWL)
    firecrawl_api_key = config.api_key if config else None
    return [Crawl4aiFetcher(), FirecrawlFetcher(firecrawl_api_key), HttpxFetcher()]


async def _fetch_first_success(url: str, fetchers: list[WebpageFetcher] | None = None) -> str:
    """Try each configured engine in order, returning the first success.

    Records every engine attempt (outcome, latency, content length) in a single
    webpage_fetch wide-event field, keyed by host for high-cardinality drill-down.
    """
    fetchers = fetchers if fetchers is not None else await default_fetchers()
    host = urlparse(url).hostname or ""
    attempts: list[dict[str, Any]] = []
    errors: list[str] = []

    for fetcher in fetchers:
        if not fetcher.is_configured():
            attempts.append({"engine": fetcher.name, "outcome": "unconfigured"})
            continue
        start = time.monotonic()
        try:
            content = await fetcher.fetch(url)
        except Exception as e:
            attempts.append(
                {
                    "engine": fetcher.name,
                    "outcome": "error",
                    "error_type": type(e).__name__,
                    "latency_ms": _elapsed_ms(start),
                }
            )
            errors.append(f"{fetcher.name}: {e}")
            log.warning(
                "fetch failed", name=fetcher.name, error=str(e), error_type=type(e).__name__
            )
            continue
        attempts.append(
            {
                "engine": fetcher.name,
                "outcome": "hit",
                "content_length": len(content),
                "latency_ms": _elapsed_ms(start),
            }
        )
        log.set(webpage_fetch={"host": host, "engine_used": fetcher.name, "attempts": attempts})
        return content

    log.set(webpage_fetch={"host": host, "engine_used": None, "attempts": attempts})
    raise FetchError("; ".join(errors) or "all fetchers failed", url=url)


@Cacheable(key_pattern="webpage:{url}", ttl=WEBPAGE_FETCH_CACHE_TTL, namespace="web")
async def fetch_webpage(url: str) -> str:
    """Fetch one URL to markdown, failing over across engines (cached)."""
    await _ensure_url_allowed(url)
    return await _fetch_first_success(url)


async def fetch_with_httpx(url: str) -> str:
    """Fetch a URL using only the httpx engine (deep-research fallback path)."""
    await _ensure_url_allowed(url)
    return await HttpxFetcher().fetch(url)
