"""Crawls through Cloudflare Browser Run: the real crawl4ai, with only Cloudflare's HTTP answer faked."""

import json

from crawl4ai import CrawlerRunConfig
import httpx
import pytest
import respx

from app.config.settings import settings
from app.constants.browser import BrowserProvider
from app.constants.search import BROWSER_RUN_MAX_CONCURRENT_PAGES
from app.utils.concurrency import loop_bound_semaphore
from app.utils.crawl4ai_utils import (
    CrawlBatchParams,
    batch_fetch_with_crawl4ai,
    get_browser_semaphore,
    managed_crawler,
)
from app.utils.crawl_browser_run import BrowserRunCrawlerStrategy, BrowserRunError

_CONTENT_URL = "https://api.cloudflare.com/client/v4/accounts/acct/browser-run/content"
_PARAGRAPH = "Otters hold hands while they sleep so that they do not drift apart. " * 6


@pytest.fixture(autouse=True)
def _on_browser_run(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "CRAWL_BROWSER_PROVIDER", BrowserProvider.CLOUDFLARE)
    monkeypatch.setattr(settings, "CLOUDFLARE_BROWSER_RUN_ACCOUNT_ID", "acct")
    monkeypatch.setattr(settings, "CLOUDFLARE_BROWSER_RUN_TOKEN", "tok")


def _params() -> CrawlBatchParams:
    return CrawlBatchParams(page_timeout_ms=30_000, total_timeout_seconds=30, semaphore_count=5)


def _page(body: str, *, url: str, status: int = 200) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "success": True,
            "result": f"<html><head><title>T</title></head><body>{body}</body></html>",
            "errors": [],
            "meta": {"status": status, "finalUrl": url, "title": "T", "headers": {}},
        },
    )


@respx.mock
async def test_a_page_rendered_by_cloudflare_comes_back_as_the_markdown_crawl4ai_makes() -> None:
    url = "https://otters.example/facts"
    route = respx.post(_CONTENT_URL).mock(
        return_value=_page(
            f"<nav>Menu</nav><main><h1>Otters</h1><p>{_PARAGRAPH}</p>"
            '<p>Read <a href="/more">more otter facts</a> on the next page of this site.</p></main>',
            url=url,
        )
    )

    contents, errors = await batch_fetch_with_crawl4ai([url], _params())

    assert errors == {}
    assert "# Otters" in contents[url]
    assert "Otters hold hands" in contents[url]
    assert "https://otters.example/more" in contents[url]
    assert "Menu" not in contents[url]
    request = route.calls.last.request
    assert request.headers["Authorization"] == "Bearer tok"
    assert json.loads(request.content) == {
        "url": url,
        "rejectResourceTypes": ["image", "media", "font"],
        "gotoOptions": {"waitUntil": "domcontentloaded", "timeout": 30_000},
        "waitForTimeout": 2_000,
        "bestAttempt": True,
    }
    # The page's own 30 s, plus 15 for the answer to come back.
    assert request.extensions["timeout"]["read"] == 45


@respx.mock
async def test_one_page_cloudflare_cannot_load_costs_the_batch_only_that_page() -> None:
    good, bad = "https://good.example/", "https://bad.example/"

    def answer(request: httpx.Request) -> httpx.Response:
        if json.loads(request.content)["url"] == bad:
            return httpx.Response(
                422, json={"success": False, "errors": [{"code": 6002, "message": "net::ERR_CERT"}]}
            )
        return _page(f"<p>{_PARAGRAPH}</p>", url=good)

    respx.post(_CONTENT_URL).mock(side_effect=answer)

    contents, errors = await batch_fetch_with_crawl4ai([good, bad], _params())

    assert list(contents) == [good]
    assert list(errors) == [bad]
    assert "Browser Run answered 422: net::ERR_CERT" in errors[bad]


@respx.mock
async def test_a_site_that_blocks_the_browser_is_an_error_so_the_next_fetcher_tries() -> None:
    url = "https://walled.example/"
    respx.post(_CONTENT_URL).mock(return_value=_page("<h1>Access Denied</h1>", url=url, status=403))

    contents, errors = await batch_fetch_with_crawl4ai([url], _params())

    assert contents == {}
    assert "Blocked by anti-bot protection" in errors[url]


@respx.mock
async def test_an_answer_that_is_not_browser_runs_is_reported_with_its_status() -> None:
    url = "https://otters.example/"
    respx.post(_CONTENT_URL).mock(return_value=httpx.Response(502, text="bad gateway"))

    contents, errors = await batch_fetch_with_crawl4ai([url], _params())

    assert contents == {}
    assert "Browser Run answered 502 unreadably" in errors[url]


async def test_a_private_address_is_refused_before_cloudflare_is_asked() -> None:
    with respx.mock(assert_all_called=False) as cloudflare:
        route = cloudflare.post(_CONTENT_URL)
        contents, errors = await batch_fetch_with_crawl4ai(["http://127.0.0.1/"], _params())

    assert (contents, route.called) == ({}, False)
    assert "refused non-public URL" in errors["http://127.0.0.1/"]


async def test_remote_pages_are_not_held_to_the_local_browser_cap() -> None:
    semaphore = get_browser_semaphore()

    assert semaphore._value == BROWSER_RUN_MAX_CONCURRENT_PAGES
    assert semaphore is loop_bound_semaphore("crawl_browser_run", BROWSER_RUN_MAX_CONCURRENT_PAGES)


@respx.mock
async def test_a_redirected_page_reports_where_it_ended_from_a_quiet_crawler() -> None:
    respx.post(_CONTENT_URL).mock(
        return_value=_page(f"<p>{_PARAGRAPH}</p>", url="https://otters.example/new")
    )

    async with managed_crawler() as crawler:
        result = await crawler.arun(
            url="https://otters.example/old", config=CrawlerRunConfig(verbose=False)
        )

    assert result.redirected_url == "https://otters.example/new"
    # Its default prints a banner into our logs for every page read.
    assert crawler.browser_config.verbose is False


_META = {"status": 200, "finalUrl": "https://otters.example/", "headers": {}}


@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        ({"success": True, "result": None, "meta": _META}, "no page returned"),
        ({"success": True, "result": "<p>x</p>", "meta": None}, "no page returned"),
        (
            {
                "success": False,
                "result": "<p>x</p>",
                "meta": _META,
                "errors": [{"code": 1, "message": "slow"}, {"code": 2, "message": "gone"}],
            },
            "slow; gone",
        ),
    ],
    ids=["no-html", "no-meta", "refused"],
)
@respx.mock
async def test_an_answer_without_a_page_says_why(answer: dict[str, object], reason: str) -> None:
    respx.post(_CONTENT_URL).mock(return_value=httpx.Response(200, json=answer))

    async with BrowserRunCrawlerStrategy() as strategy:
        with pytest.raises(BrowserRunError) as refused:
            await strategy.crawl("https://otters.example/")

    assert str(refused.value) == f"Browser Run answered 200: {reason}"
