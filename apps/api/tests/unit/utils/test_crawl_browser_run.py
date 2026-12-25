"""Crawls through Cloudflare Browser Run: the real crawl4ai, with only Cloudflare's HTTP answer faked."""

import json

import httpx
import pytest
import respx

from app.config.settings import settings
from app.constants.browser import BrowserProvider
from app.constants.search import BROWSER_RUN_MAX_CONCURRENT_PAGES
from app.utils.crawl4ai_utils import (
    CrawlBatchParams,
    batch_fetch_with_crawl4ai,
    get_browser_semaphore,
)

_CONTENT_URL = "https://api.cloudflare.com/client/v4/accounts/acct/browser-run/content"
_PARAGRAPH = "Otters hold hands while they sleep so that they do not drift apart. " * 6


@pytest.fixture(autouse=True)
def _on_browser_run(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "CRAWL_BROWSER_PROVIDER", BrowserProvider.CLOUDFLARE)
    monkeypatch.setattr(settings, "CLOUDFLARE_BROWSER_RUN_ACCOUNT_ID", "acct")
    monkeypatch.setattr(settings, "CLOUDFLARE_BROWSER_RUN_TOKEN", "tok")


def _params(*, thorough: bool = False) -> CrawlBatchParams:
    return CrawlBatchParams(
        page_timeout_ms=30_000, total_timeout_seconds=30, semaphore_count=5, thorough=thorough
    )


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
    body = json.loads(request.content)
    assert (body["url"], body["gotoOptions"]) == (
        url,
        {"waitUntil": "domcontentloaded", "timeout": 30_000},
    )


@respx.mock
async def test_a_thorough_read_waits_for_what_the_page_loads_late() -> None:
    url = "https://otters.example/"
    route = respx.post(_CONTENT_URL).mock(return_value=_page(f"<p>{_PARAGRAPH}</p>", url=url))

    await batch_fetch_with_crawl4ai([url], _params(thorough=True))

    assert json.loads(route.calls.last.request.content)["gotoOptions"]["waitUntil"] == (
        "networkidle2"
    )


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
    assert get_browser_semaphore()._value == BROWSER_RUN_MAX_CONCURRENT_PAGES
