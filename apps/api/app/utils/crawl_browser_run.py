"""crawl4ai's crawler strategy for Cloudflare Browser Run: Cloudflare renders the page, crawl4ai reads it.

Only the page's HTML comes from Cloudflare. crawl4ai turns it into markdown exactly as it
does for a browser of its own, so a caller cannot tell which one rendered the page.
"""

from __future__ import annotations

from types import TracebackType
from typing import Self, override

from crawl4ai import CrawlerRunConfig
from crawl4ai.async_crawler_strategy import AsyncCrawlerStrategy
from crawl4ai.models import AsyncCrawlResponse
import httpx
from pydantic import BaseModel, Field, ValidationError

from app.utils.browser_run import browser_run_content_url, browser_run_headers

#: The longest page load Browser Run accepts.
_MAX_PAGE_TIMEOUT_MS = 60_000
#: What a page draws after it loads. Waiting for a quiet network instead took up to 30 s and
#: still read Substack and Reddit empty; 2 s read them (12 sites, measured 2026-12-25).
_SETTLE_MS = 2_000
#: How long past the page's own timeout the answer may take: opening a browser and sending the HTML.
_ANSWER_MARGIN_SECONDS = 15.0
#: Fetched by a page but never part of its text.
_UNREAD_RESOURCES = ("image", "media", "font")

#: What crawl4ai itself uses when a caller gives no config.
_CRAWL4AI_DEFAULTS = CrawlerRunConfig()


class _ApiError(BaseModel):
    code: int
    message: str


class _PageMeta(BaseModel):
    status: int
    final_url: str = Field(alias="finalUrl")
    headers: dict[str, str] = Field(default_factory=dict)


class _ContentAnswer(BaseModel):
    success: bool
    result: str | None = None
    errors: list[_ApiError] = Field(default_factory=list)
    meta: _PageMeta | None = None


class BrowserRunError(RuntimeError):
    """Browser Run did not return the page: why, in its own words."""


class BrowserRunCrawlerStrategy(AsyncCrawlerStrategy):
    """Reads each page through Browser Run's /content; one HTTP client for the crawler's life."""

    def __init__(self) -> None:
        self._http = httpx.AsyncClient(headers=browser_run_headers())

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self._http.aclose()

    @override
    async def crawl(
        self, url: str, *, config: CrawlerRunConfig = _CRAWL4AI_DEFAULTS, **_: object
    ) -> AsyncCrawlResponse:
        """Return the page's HTML after its scripts ran, with the site's own status and final address."""
        timeout_ms = min(int(config.page_timeout), _MAX_PAGE_TIMEOUT_MS)
        response = await self._http.post(
            browser_run_content_url(),
            json={
                "url": url,
                "rejectResourceTypes": _UNREAD_RESOURCES,
                "gotoOptions": {"waitUntil": "domcontentloaded", "timeout": timeout_ms},
                "waitForTimeout": _SETTLE_MS,
                # A page that loads too slowly is still read as far as it got.
                "bestAttempt": True,
            },
            timeout=timeout_ms / 1000 + _ANSWER_MARGIN_SECONDS,
        )
        return _page(response)


def _page(response: httpx.Response) -> AsyncCrawlResponse:
    try:
        answer = _ContentAnswer.model_validate_json(response.content)
    except ValidationError as exc:
        raise BrowserRunError(f"Browser Run answered {response.status_code} unreadably") from exc
    if not answer.success or answer.result is None or answer.meta is None:
        reason = "; ".join(error.message for error in answer.errors) or "no page returned"
        raise BrowserRunError(f"Browser Run answered {response.status_code}: {reason}")
    return AsyncCrawlResponse(
        html=answer.result,
        response_headers=answer.meta.headers,
        status_code=answer.meta.status,
        redirected_url=answer.meta.final_url,
    )
