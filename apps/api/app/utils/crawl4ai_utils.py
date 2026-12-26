import asyncio
from collections import defaultdict, deque
from collections.abc import AsyncGenerator, Awaitable, Callable, Sequence
import contextlib
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
import time
from typing import Any, Protocol, cast
from urllib.parse import urlsplit, urlunsplit

from crawl4ai import AsyncWebCrawler, BrowserConfig, CrawlerRunConfig, ProxyConfig
from crawl4ai.async_crawler_strategy import AsyncPlaywrightCrawlerStrategy
from crawl4ai.content_filter_strategy import BM25ContentFilter
from crawl4ai.markdown_generation_strategy import DefaultMarkdownGenerator
from playwright.async_api import Error as PlaywrightError

from app.config.settings import settings
from app.constants.browser import BrowserEngine, BrowserProvider
from app.constants.log_tags import LogTag
from app.constants.search import (
    BROWSER_RUN_MAX_CONCURRENT_PAGES,
    CRAWL4AI_BLOCKED_PREFIX,
    CRAWL4AI_CLOSE_TIMEOUT_SECONDS,
    CRAWL4AI_PAGE_TIMEOUT_MS,
    CRAWL4AI_PROCESSING_MARGIN_SECONDS,
    CRAWL4AI_SINGLE_TOTAL_TIMEOUT_SECONDS,
    CRAWL4AI_WAIT_UNTIL,
    CRAWL_ENGINE_BROWSER_RUN,
    PAGE_READ_REASON_MAX_CHARS,
    PageReadOutcome,
)
from app.utils.background_tasks import spawn_background_task
from app.utils.concurrency import loop_bound_semaphore
from app.utils.crawl_browser_run import BrowserRunCrawlerStrategy
from app.utils.crawl_obscura import crawl_obscura
from app.utils.crawl_proxy import crawl_egress_proxy_url
from app.utils.exceptions import FetchError
from app.utils.url_safety import assert_public_http_url, assert_safe_url_shape
from shared.py.wide_events import log

# Tags that are almost never primary content; dropped before markdown conversion.
_EXCLUDED_TAGS = ["nav", "header", "footer", "aside", "form", "script", "style", "noscript"]
_BM25_THRESHOLD = 1.0
#: How long a page's scripts get to write it once it has loaded.
_DRAWN_AFTER_SECONDS = 2.0
# crawl4ai prints a banner per crawler unless told not to, even with no browser of its own.
_REMOTE_BROWSER_CONFIG = BrowserConfig(verbose=False)


class _PlaywrightRouteRequest(Protocol):
    url: str


class _PlaywrightRoute(Protocol):
    request: _PlaywrightRouteRequest

    async def abort(self, error_code: str) -> None: ...

    async def continue_(self) -> None: ...


class _PlaywrightPage(Protocol):
    _gaia_ssrf_route_installed: bool

    async def route(
        self, url: str, handler: Callable[[_PlaywrightRoute], Awaitable[None]]
    ) -> None: ...


@dataclass(frozen=True)
class CrawlBatchParams:
    """The shared tuning knobs for a crawl4ai batch fetch, threaded as one bundle."""

    page_timeout_ms: int
    total_timeout_seconds: float
    semaphore_count: int
    max_content_chars: int | None = None
    context_name: str = "crawl4ai"
    content_query: str | None = None
    thorough: bool = False


def _build_markdown_generator(content_query: str | None = None) -> DefaultMarkdownGenerator:
    """Build a markdown generator tuned for clean, LLM-ready output.

    Plain fetch keeps the full raw markdown (links/emails preserved, boilerplate stripped via excluded_tags); a content_query switches to BM25, keeping only passages relevant to the topic — a pruning filter was dropping inline links, so it isn't used for plain fetch.
    """
    content_filter = (
        BM25ContentFilter(user_query=content_query, bm25_threshold=_BM25_THRESHOLD)
        if content_query
        else None
    )
    return DefaultMarkdownGenerator(
        content_source="cleaned_html",
        content_filter=content_filter,
        options={
            "ignore_links": False,
            "ignore_images": True,
            "skip_internal_links": True,
            "body_width": 0,
            "escape_html": False,
        },
    )


def _build_run_config(params: CrawlBatchParams) -> CrawlerRunConfig:
    """Build a crawl run config.

    thorough scrolls the whole page, waits for late JS/animations, and enables magic (overlay handling + light stealth) to capture lazy-loaded content — several times slower, so batch crawls (deep research) leave it off. networkidle is deliberately not used: it hangs on SPAs with persistent connections.
    """
    kwargs: dict[str, Any] = {
        "page_timeout": params.page_timeout_ms,
        "wait_until": CRAWL4AI_WAIT_UNTIL,
        "semaphore_count": params.semaphore_count,
        "markdown_generator": _build_markdown_generator(params.content_query),
        "excluded_tags": _EXCLUDED_TAGS,
        "word_count_threshold": 10,
        "remove_overlay_elements": True,
        "verbose": False,
    }
    if params.thorough:
        kwargs.update(scan_full_page=True, magic=True, delay_before_return_html=1.0)
    return CrawlerRunConfig(**kwargs)


def _on_browser_run() -> bool:
    """Whether Cloudflare renders the pages, so no browser runs here."""
    return settings.CRAWL_BROWSER_PROVIDER is BrowserProvider.CLOUDFLARE


def _is_obscura() -> bool:
    """Whether the browser crawls run on here is Obscura (vs the Chromium fallback)."""
    return settings.BROWSER_ENGINE is BrowserEngine.OBSCURA


def _browser_config(cdp_url: str | None, *, proxy_url: str | None = None) -> BrowserConfig:
    """Return the crawl4ai browser config: over CDP to the crawl Obscura at cdp_url, else a dedicated Chromium.

    cdp_cleanup_on_close=False so a crawler's teardown never closes the shared
    engine out from under a concurrent crawl.
    """
    if cdp_url is not None:
        return BrowserConfig(
            browser_mode="cdp",
            cdp_url=cdp_url,
            headless=True,
            verbose=False,
            cdp_cleanup_on_close=False,
        )
    if proxy_url is not None:
        return BrowserConfig(
            headless=True,
            browser_mode="dedicated",
            verbose=False,
            proxy_config=ProxyConfig.from_string(proxy_url),
            extra_args=["--proxy-bypass-list=<-loopback>"],
        )
    return BrowserConfig(headless=True, browser_mode="dedicated", verbose=False)


# Shared semaphore binding for the process-wide browser concurrency cap. The
# limit is sourced from settings.CRAWL4AI_MAX_BROWSERS (env-driven, clamped
# to a safe minimum); see constants/search.py for why the cap exists.
def get_browser_semaphore() -> asyncio.Semaphore:
    """Return the shared browser semaphore bound to the running loop."""
    if _on_browser_run():
        return loop_bound_semaphore("crawl_browser_run", BROWSER_RUN_MAX_CONCURRENT_PAGES)
    return loop_bound_semaphore("crawl4ai_browser", settings.CRAWL4AI_MAX_BROWSERS)


async def _close_crawler(crawler: AsyncWebCrawler, context_name: str) -> None:
    try:
        await crawler.close()
    except Exception as e:
        log.warning(
            f"{LogTag.TOOL} browser close failed",
            context_name=context_name,
            error=str(e),
            error_type=type(e).__name__,
        )


def _spawn_shielded_close(crawler: AsyncWebCrawler, context_name: str) -> asyncio.Task[None]:
    return spawn_background_task(_close_crawler(crawler, context_name))


@asynccontextmanager
async def managed_crawler(*, context_name: str = "crawl4ai") -> AsyncGenerator[AsyncWebCrawler]:
    """Yield a started AsyncWebCrawler for the active engine, whose teardown survives cancellation.

    async with AsyncWebCrawler runs close() inside __aexit__, so a CancelledError
    mid-close orphans the Playwright driver subprocess (~50-130 MB each).
    Detaching close() as its own task keeps the caller's cancellation from
    interrupting it; browser_reaper is the backstop for anything that slips through.
    """
    if _on_browser_run():
        # Pages load on Cloudflare's network, which cannot reach ours: no egress proxy or route guard.
        remote = AsyncWebCrawler(
            crawler_strategy=BrowserRunCrawlerStrategy(), config=_REMOTE_BROWSER_CONFIG
        )
        async with remote:
            yield remote
        return
    async with contextlib.AsyncExitStack() as engine_hold:
        # The crawl Obscura is held for the crawler's life, so it is never replaced under it.
        cdp_url = await engine_hold.enter_async_context(crawl_obscura()) if _is_obscura() else None
        proxy_url = await crawl_egress_proxy_url()
        crawler = AsyncWebCrawler(config=_browser_config(cdp_url, proxy_url=proxy_url))

        async def _ssrf_route(page: _PlaywrightPage, **_: object) -> None:
            if getattr(page, "_gaia_ssrf_route_installed", False):
                return
            page._gaia_ssrf_route_installed = True

            async def _handle(route: _PlaywrightRoute) -> None:
                try:
                    await assert_public_http_url(route.request.url)
                except ValueError:
                    await route.abort("blockedbyclient")
                    return
                await route.continue_()

            await page.route("**/*", _handle)

        cast(AsyncPlaywrightCrawlerStrategy, crawler.crawler_strategy).set_hook(
            "on_page_context_created", _ssrf_route
        )
        try:
            await crawler.start()
        except BaseException:
            # start() may have spawned the driver before failing — close it too.
            _spawn_shielded_close(crawler, context_name)
            raise
        try:
            yield crawler
        finally:
            close_task = _spawn_shielded_close(crawler, context_name)
            try:
                await asyncio.wait_for(
                    asyncio.shield(close_task), timeout=CRAWL4AI_CLOSE_TIMEOUT_SECONDS
                )
            except TimeoutError:
                # close() is wedged; it keeps running detached and the reaper
                # collects the driver if it never finishes.
                log.warning(
                    f"{LogTag.TOOL} browser close still running ; leaving it to finish in background",
                    context_name=context_name,
                    crawl4ai_close_timeout_seconds=CRAWL4AI_CLOSE_TIMEOUT_SECONDS,
                )


def _normalize_url(url: str) -> str:
    """Normalize URL for tolerant matching across redirects/canonicalization."""
    parts = urlsplit(url)
    path = parts.path or ""
    if path != "/":
        path = path.rstrip("/")
    return urlunsplit(
        (
            parts.scheme.lower(),
            parts.netloc.lower(),
            path,
            parts.query,
            "",
        )
    )


def _pop_available_index(
    bucket: deque[int],
    remaining_indices: set[int],
) -> int | None:
    while bucket:
        idx = bucket.popleft()
        if idx in remaining_indices:
            return idx
    return None


def _match_result_to_request_index(
    result: object,
    *,
    remaining_indices: set[int],
    requested_by_exact: dict[str, deque[int]],
    requested_by_normalized: dict[str, deque[int]],
) -> int | None:
    candidate_urls = []
    result_url = getattr(result, "url", None)
    redirected_url = getattr(result, "redirected_url", None)
    if isinstance(result_url, str) and result_url:
        candidate_urls.append(result_url)
    if isinstance(redirected_url, str) and redirected_url:
        candidate_urls.append(redirected_url)

    # Prefer exact match first.
    for candidate in candidate_urls:
        index = _pop_available_index(
            requested_by_exact[candidate],
            remaining_indices,
        )
        if index is not None:
            return index

    # Fall back to normalized URL matching.
    for candidate in candidate_urls:
        normalized = _normalize_url(candidate)
        index = _pop_available_index(
            requested_by_normalized[normalized],
            remaining_indices,
        )
        if index is not None:
            return index

    return None


def _result_is_public(result: object) -> bool:
    """Return True when every URL the crawl reports (requested or redirected) is public."""
    for attr in ("url", "redirected_url"):
        value = getattr(result, attr, None)
        if isinstance(value, str) and value:
            try:
                assert_safe_url_shape(value)
            except ValueError:
                return False
    return True


def _extract_content_or_error(
    *,
    result: object,
    context_name: str,
    max_content_chars: int | None,
) -> tuple[str | None, str | None]:
    if not _result_is_public(result):
        return None, f"{context_name} refused a redirected non-public URL"
    markdown = getattr(result, "markdown", None)
    # With a markdown_generator configured, ``result.markdown`` is a
    # MarkdownGenerationResult (not a str): prefer the pruned ``fit_markdown``,
    # fall back to ``raw_markdown``. Keep the plain-str path for safety/back-compat.
    if isinstance(markdown, str):
        text = markdown
    elif markdown is not None:
        text = getattr(markdown, "fit_markdown", None) or getattr(markdown, "raw_markdown", None)
    else:
        text = None
    if getattr(result, "success", False) and isinstance(text, str) and text.strip():
        if max_content_chars is not None:
            return text[:max_content_chars], None
        return text, None

    error_message = getattr(result, "error_message", None)
    return None, str(error_message or f"{context_name} returned empty content")


async def _recover_with_single_url_crawls(
    urls: Sequence[str],
    params: CrawlBatchParams,
) -> tuple[dict[str, str], dict[str, str]]:
    """Best-effort recovery path after batch timeout to avoid all-or-nothing failures."""
    context_name = params.context_name
    recovery_timeout = max(
        10.0,
        min(
            params.total_timeout_seconds,
            params.page_timeout_ms / 1000 + CRAWL4AI_PROCESSING_MARGIN_SECONDS,
        ),
    )

    run_config = _build_run_config(replace(params, semaphore_count=1))

    contents: dict[str, str] = {}
    errors: dict[str, str] = {}

    try:
        async with (
            get_browser_semaphore(),
            managed_crawler(context_name=context_name) as crawler,
        ):
            for url in urls:
                try:
                    single_results = await asyncio.wait_for(
                        crawler.arun_many(urls=[url], config=run_config),
                        timeout=recovery_timeout,
                    )
                except TimeoutError:
                    errors[url] = (
                        f"{context_name} timed out after {params.total_timeout_seconds:.0f}s "
                        "(recovery: single URL timeout)"
                    )
                    continue
                except Exception as e:
                    errors[url] = f"{context_name} recovery error: {e}"
                    continue

                fetched = cast("Sequence[object]", single_results)
                if not fetched:
                    errors[url] = f"{context_name} returned no result"
                    continue

                content, error = _extract_content_or_error(
                    result=fetched[0],
                    context_name=context_name,
                    max_content_chars=params.max_content_chars,
                )
                if content is not None:
                    contents[url] = content
                elif error is not None:
                    errors[url] = error
    except Exception as e:
        fallback_error = (
            f"{context_name} timed out after {params.total_timeout_seconds:.0f}s "
            f"and recovery failed: {e}"
        )
        return {}, dict.fromkeys(urls, fallback_error)

    return contents, errors


@dataclass(frozen=True, slots=True)
class _PageRead:
    """How one page's read ended: its text, or why there is none."""

    outcome: PageReadOutcome
    content: str | None = None
    error: str | None = None


async def _read_page(
    url: str, run_config: CrawlerRunConfig, params: CrawlBatchParams, timeout_seconds: float
) -> _PageRead:
    """Read one page with a crawler of its own; every failure but a cancellation is an outcome."""
    context_name = params.context_name
    try:
        async with managed_crawler(context_name=context_name) as crawler:
            result = await asyncio.wait_for(
                crawler.arun(url=url, config=run_config), timeout=timeout_seconds
            )
    except TimeoutError:
        error = f"{context_name} timed out after {timeout_seconds:.0f}s"
        return _PageRead(PageReadOutcome.TIMED_OUT, error=error)
    except Exception as e:
        log.warning(
            f"{LogTag.TOOL} per-URL fetch failed",
            context_name=context_name,
            error_type=type(e).__name__,
        )
        return _PageRead(PageReadOutcome.FAILED, error=f"{context_name} error: {e}")
    content, error = _extract_content_or_error(
        result=result,
        context_name=context_name,
        max_content_chars=params.max_content_chars,
    )
    if content is not None:
        return _PageRead(PageReadOutcome.READ, content=content)
    blocked = error is not None and error.startswith(CRAWL4AI_BLOCKED_PREFIX)
    return _PageRead(PageReadOutcome.BLOCKED if blocked else PageReadOutcome.FAILED, error=error)


def _log_page_read(url: str, context_name: str, read: _PageRead, *, seconds: float) -> None:
    """Write one line per page read: which engine, how it ended and how long it took; the host only, never the URL."""
    engine = CRAWL_ENGINE_BROWSER_RUN if _on_browser_run() else settings.BROWSER_ENGINE.value
    log.info(
        f"{LogTag.TOOL} page read",
        engine=engine,
        outcome=read.outcome.value,
        host=urlsplit(url).hostname,
        reader=context_name,
        duration_ms=round(seconds * 1000),
        content_chars=len(read.content or ""),
        reason=(read.error or "").replace(url, "<url>")[:PAGE_READ_REASON_MAX_CHARS],
    )


async def _batch_fetch_per_url(
    urls: Sequence[str],
    *,
    run_config: CrawlerRunConfig,
    params: CrawlBatchParams,
) -> tuple[dict[str, str], dict[str, str]]:
    """Fetch each URL with its own crawler, concurrently (the Obscura and Browser Run path).

    Concurrency is bounded by semaphore_count and the process-wide browser cap;
    each URL by a page-derived timeout; the whole batch by total_timeout_seconds,
    after which any URL not yet done is marked timed-out (results already
    collected are kept, never all-or-nothing).
    """
    context_name = params.context_name
    total_timeout_seconds = params.total_timeout_seconds
    per_url_timeout = max(
        10.0,
        min(
            total_timeout_seconds,
            params.page_timeout_ms / 1000 + CRAWL4AI_PROCESSING_MARGIN_SECONDS,
        ),
    )
    sem = asyncio.Semaphore(max(1, params.semaphore_count))
    contents: dict[str, str] = {}
    errors: dict[str, str] = {}

    async def fetch(url: str) -> None:
        async with sem, get_browser_semaphore():
            started = time.monotonic()
            read = await _read_page(url, run_config, params, per_url_timeout)
        _log_page_read(url, context_name, read, seconds=time.monotonic() - started)
        if read.content is not None:
            contents[url] = read.content
        elif read.error is not None:
            errors[url] = read.error

    tasks = [asyncio.ensure_future(fetch(url)) for url in urls]
    try:
        await asyncio.wait_for(asyncio.gather(*tasks), timeout=total_timeout_seconds)
    except TimeoutError:
        for task in tasks:
            task.cancel()
        for url in urls:
            if url not in contents and url not in errors:
                errors[url] = f"{context_name} batch timed out after {total_timeout_seconds:.0f}s"
                cut_off = _PageRead(PageReadOutcome.TIMED_OUT, error=errors[url])
                _log_page_read(url, context_name, cut_off, seconds=total_timeout_seconds)
    return contents, errors


def _map_results_to_urls(
    urls: Sequence[str],
    results: Sequence[object],
) -> tuple[dict[int, object], int]:
    """Map each crawl result back to its requested-URL index; return (matched, unmatched_count)."""
    requested_by_exact: dict[str, deque[int]] = defaultdict(deque)
    requested_by_normalized: dict[str, deque[int]] = defaultdict(deque)
    for idx, requested_url in enumerate(urls):
        requested_by_exact[requested_url].append(idx)
        requested_by_normalized[_normalize_url(requested_url)].append(idx)

    remaining_indices: set[int] = set(range(len(urls)))
    matched_results: dict[int, object] = {}
    unmatched_results: list[object] = []

    for result in results:
        index = _match_result_to_request_index(
            result,
            remaining_indices=remaining_indices,
            requested_by_exact=requested_by_exact,
            requested_by_normalized=requested_by_normalized,
        )
        if index is None:
            unmatched_results.append(result)
            continue

        matched_results[index] = result
        remaining_indices.discard(index)

    if unmatched_results and remaining_indices:
        # Best-effort fallback when crawl4ai returns result objects without matchable URL fields.
        for index, result in zip(sorted(remaining_indices), unmatched_results):
            matched_results[index] = result
            remaining_indices.discard(index)

    unmatched_count = max(len(unmatched_results) - len(matched_results), 0)
    return matched_results, unmatched_count


def _assemble_batch_results(
    urls: Sequence[str],
    results: Sequence[object],
    *,
    params: CrawlBatchParams,
) -> tuple[dict[str, str], dict[str, str]]:
    """Extract per-URL content and errors from matched arun_many results (Chromium path)."""
    context_name = params.context_name
    matched_results, unmatched_count = _map_results_to_urls(urls, results)

    contents: dict[str, str] = {}
    errors: dict[str, str] = {}

    for index, requested_url in enumerate(urls):
        result = matched_results.get(index)
        if result is None:
            continue

        extracted_content, extracted_error = _extract_content_or_error(
            result=result,
            context_name=context_name,
            max_content_chars=params.max_content_chars,
        )
        if extracted_content is not None:
            contents[requested_url] = extracted_content
        elif extracted_error is not None:
            errors[requested_url] = extracted_error

    if len(results) > len(urls):
        log.warning(
            f"{LogTag.TOOL} returned results for URLs; ignoring extras",
            context_name=context_name,
            results_count=len(results),
            urls_count=len(urls),
        )

    if unmatched_count:
        log.warning(
            f"{LogTag.TOOL} could not map results to requested URLs",
            context_name=context_name,
            unmatched_count=unmatched_count,
        )

    for url in urls:
        if url not in contents and url not in errors:
            errors[url] = f"{context_name} returned no result"

    return contents, errors


async def batch_fetch_with_crawl4ai(
    urls: Sequence[str],
    params: CrawlBatchParams,
) -> tuple[dict[str, str], dict[str, str]]:
    """Fetch multiple URLs with crawl4ai.

    Chromium runs them through one crawler's arun_many; Obscura fans out to one
    crawler and context per URL instead, since arun_many's shared-context mode
    breaks on Obscura. Pass content_query to rank content by relevance (BM25)
    instead of returning full raw markdown; pass thorough for richer captures.
    """
    if not urls:
        return {}, {}

    context_name = params.context_name
    run_config = _build_run_config(params)
    safe_urls: list[str] = []
    errors: dict[str, str] = {}
    for url in urls:
        try:
            assert_safe_url_shape(url)
        except ValueError as e:
            errors[url] = f"{context_name} refused non-public URL: {e}"
            continue
        safe_urls.append(url)
    if not safe_urls:
        return {}, errors
    urls = safe_urls

    # Browser Run takes one URL per request, and Obscura fails arun_many's shared context
    # (3/4 URLs, against 0/4 with a crawler each): both get one crawler per URL.
    if _on_browser_run() or _is_obscura():
        contents, fetch_errors = await _batch_fetch_per_url(
            urls, run_config=run_config, params=params
        )
        return contents, {**errors, **fetch_errors}

    try:
        async with (
            get_browser_semaphore(),
            managed_crawler(context_name=context_name) as crawler,
        ):
            results = await asyncio.wait_for(
                crawler.arun_many(urls=list(urls), config=run_config),
                timeout=params.total_timeout_seconds,
            )
    except TimeoutError:
        log.warning(
            f"{LogTag.TOOL} batch timed out ; retrying URLs individually",
            context_name=context_name,
            total_timeout_seconds=params.total_timeout_seconds,
        )
        contents, recovery_errors = await _recover_with_single_url_crawls(urls, params)
        return contents, {**errors, **recovery_errors}
    except asyncio.CancelledError:
        raise
    except Exception as e:
        error = f"{context_name} batch error: {e}"
        log.warning(
            f"{LogTag.TOOL} batch error", context_name=context_name, error_type=type(e).__name__
        )
        return {}, {**errors, **dict.fromkeys(urls, error)}

    contents, fetch_errors = _assemble_batch_results(
        urls, cast("Sequence[object]", results), params=params
    )
    return contents, {**errors, **fetch_errors}


async def drawn_markup(url: str) -> tuple[str, str]:
    """Return a page's markup as a browser draws it, scripts and all, and the address it ended at.

    Raises FetchError when it did not load, or led somewhere that is not public.
    """
    assert_safe_url_shape(url)
    config = CrawlerRunConfig(
        page_timeout=CRAWL4AI_PAGE_TIMEOUT_MS,
        wait_until=CRAWL4AI_WAIT_UNTIL,
        delay_before_return_html=_DRAWN_AFTER_SECONDS,
        verbose=False,
    )
    try:
        async with get_browser_semaphore(), managed_crawler(context_name="watch") as crawler:
            result = await asyncio.wait_for(
                crawler.arun(url=url, config=config), timeout=CRAWL4AI_SINGLE_TOTAL_TIMEOUT_SECONDS
            )
    except TimeoutError as late:
        raise FetchError("the page took too long to draw", url=url) from late
    except (PlaywrightError, RuntimeError, OSError) as broken:
        log.warning(f"{LogTag.TOOL} browser could not draw a page", error=str(broken)[:200])
        raise FetchError("the browser could not draw the page", url=url) from broken
    markup = getattr(result, "html", None)
    if not getattr(result, "success", False) or not isinstance(markup, str) or not markup:
        raise FetchError("the page did not draw", url=url)
    if not _result_is_public(result):
        raise FetchError("the page led to a non-public address", url=url)
    ended_at = getattr(result, "redirected_url", None)
    return markup, ended_at if isinstance(ended_at, str) and ended_at else url
