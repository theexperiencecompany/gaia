"""The line logged for each web page read: which engine, how it ended, how long it took."""

from collections.abc import Iterator
import itertools
import json
from unittest.mock import MagicMock

import httpx
import pytest
import respx

from app.config.settings import settings
from app.constants.browser import BrowserEngine, BrowserProvider
from app.constants.log_tags import LogTag
from app.constants.search import PAGE_READ_REASON_MAX_CHARS
from app.utils import crawl4ai_utils
from app.utils.crawl4ai_utils import CrawlBatchParams, batch_fetch_with_crawl4ai

_CONTENT_URL = "https://api.cloudflare.com/client/v4/accounts/acct/browser-run/content"
_TEXT = "Otters hold hands while they sleep so that they do not drift apart. " * 6
_LINE = f"{LogTag.TOOL} page read"


@pytest.fixture
def lines(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """Every log.info the crawl makes, on a clock that moves two seconds a reading."""
    monkeypatch.setattr(settings, "CRAWL_BROWSER_PROVIDER", BrowserProvider.CLOUDFLARE)
    monkeypatch.setattr(settings, "CLOUDFLARE_BROWSER_RUN_ACCOUNT_ID", "acct")
    monkeypatch.setattr(settings, "CLOUDFLARE_BROWSER_RUN_TOKEN", "tok")
    log = MagicMock()
    monkeypatch.setattr(crawl4ai_utils, "log", log)
    clock: Iterator[int] = itertools.count(100, 2)
    monkeypatch.setattr(crawl4ai_utils, "time", MagicMock(monotonic=lambda: next(clock)))
    return log


def _params(total_timeout_seconds: float = 30) -> CrawlBatchParams:
    return CrawlBatchParams(
        page_timeout_ms=30_000,
        total_timeout_seconds=total_timeout_seconds,
        semaphore_count=5,
        context_name="deep_research",
    )


def _page(url: str, body: str, status: int = 200) -> httpx.Response:
    meta = {"status": status, "finalUrl": url, "headers": {}}
    html = f"<html><body>{body}</body></html>"
    return httpx.Response(200, json={"success": True, "result": html, "meta": meta})


@respx.mock
async def test_a_page_read_on_cloudflare_logs_its_engine_time_and_size(lines: MagicMock) -> None:
    url = "https://otters.example/facts?token=private"
    respx.post(_CONTENT_URL).mock(return_value=_page(url, f"<p>{_TEXT}</p>"))

    contents, _ = await batch_fetch_with_crawl4ai([url], _params())

    lines.info.assert_called_once_with(
        _LINE,
        engine="browser_run",
        outcome="read",
        host="otters.example",
        reader="deep_research",
        duration_ms=2000,
        content_chars=len(contents[url]),
        reason="",
    )


@respx.mock
async def test_a_blocked_page_and_a_failed_one_are_told_apart(lines: MagicMock) -> None:
    walled, broken = "https://walled.example/", "https://broken.example/page"

    def answer(request: httpx.Request) -> httpx.Response:
        if json.loads(request.content)["url"] == walled:
            return _page(walled, "<h1>Access Denied</h1>", status=403)
        message = f"could not load {broken}"
        return httpx.Response(
            422, json={"success": False, "errors": [{"code": 1, "message": message}]}
        )

    respx.post(_CONTENT_URL).mock(side_effect=answer)

    _, errors = await batch_fetch_with_crawl4ai([walled, broken], _params())

    logged = {call.kwargs["host"]: call.kwargs for call in lines.info.call_args_list}
    assert logged["walled.example"]["outcome"] == "blocked"
    assert logged["walled.example"]["reason"] == errors[walled][:PAGE_READ_REASON_MAX_CHARS]
    assert logged["broken.example"]["outcome"] == "failed"
    assert logged["broken.example"]["content_chars"] == 0
    assert "Browser Run answered 422: could not load <url>" in logged["broken.example"]["reason"]
    assert len(logged["broken.example"]["reason"]) == PAGE_READ_REASON_MAX_CHARS


async def test_a_page_still_loading_when_the_batch_ends_is_logged_as_timed_out(
    lines: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def never(*_: object) -> None:
        await crawl4ai_utils.asyncio.Event().wait()

    monkeypatch.setattr(crawl4ai_utils, "_read_page", never)

    _, errors = await batch_fetch_with_crawl4ai(["https://slow.example/"], _params(0.01))

    assert errors == {"https://slow.example/": "deep_research batch timed out after 0s"}
    lines.info.assert_called_once_with(
        _LINE,
        engine="browser_run",
        outcome="timed_out",
        host="slow.example",
        reader="deep_research",
        duration_ms=10,
        content_chars=0,
        reason="deep_research batch timed out after 0s",
    )


@pytest.mark.parametrize(
    ("raised", "outcome", "reason"),
    [
        (TimeoutError(), "timed_out", "deep_research timed out after 30s"),
        (RuntimeError("engine gone"), "failed", "deep_research error: engine gone"),
    ],
)
async def test_a_read_our_own_engine_could_not_finish_names_that_engine_and_why(
    lines: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    raised: Exception,
    outcome: str,
    reason: str,
) -> None:
    monkeypatch.setattr(settings, "CRAWL_BROWSER_PROVIDER", BrowserProvider.LOCAL)
    monkeypatch.setattr(settings, "BROWSER_ENGINE", BrowserEngine.OBSCURA)
    monkeypatch.setattr(crawl4ai_utils, "managed_crawler", MagicMock(side_effect=raised))

    _, errors = await batch_fetch_with_crawl4ai(["https://slow.example/"], _params())

    assert errors == {"https://slow.example/": reason}
    lines.info.assert_called_once_with(
        _LINE,
        engine="obscura",
        outcome=outcome,
        host="slow.example",
        reader="deep_research",
        duration_ms=2000,
        content_chars=0,
        reason=reason,
    )
