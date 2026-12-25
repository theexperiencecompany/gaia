"""Which browser a render opens, per provider."""

from unittest.mock import AsyncMock, MagicMock

import pytest

from app.config.settings import settings
from app.constants.browser import BrowserProvider
from app.constants.render import (
    BROWSER_RUN_IDLE_CLOSE_SECONDS,
    BROWSER_RUN_MAX_CONCURRENT_RENDERS,
    CHROMIUM_IDLE_CLOSE_SECONDS,
    CHROMIUM_LAUNCH_ARGS,
    CHROMIUM_MAX_CONCURRENT_RENDERS,
)
from app.services.render.chromium import chromium_page
from app.services.render.providers import render_browser
from tests.unit.services.render.conftest import FakeChromium


async def test_local_launches_chromium_here() -> None:
    playwright = MagicMock()
    playwright.chromium.launch = AsyncMock()
    provider = render_browser(BrowserProvider.LOCAL)

    assert await provider.open(playwright) is playwright.chromium.launch.return_value

    playwright.chromium.launch.assert_awaited_once_with(headless=True, args=CHROMIUM_LAUNCH_ARGS)
    assert provider.max_concurrent_renders == CHROMIUM_MAX_CONCURRENT_RENDERS
    assert provider.idle_close_seconds == CHROMIUM_IDLE_CLOSE_SECONDS


async def test_cloudflare_opens_a_browser_run_session_with_the_token_in_a_header(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "CLOUDFLARE_BROWSER_RUN_ACCOUNT_ID", "acct")
    monkeypatch.setattr(settings, "CLOUDFLARE_BROWSER_RUN_TOKEN", "tok")
    playwright = MagicMock()
    playwright.chromium.connect_over_cdp = AsyncMock()
    provider = render_browser(BrowserProvider.CLOUDFLARE)

    opened = await provider.open(playwright)

    assert opened is playwright.chromium.connect_over_cdp.return_value
    playwright.chromium.connect_over_cdp.assert_awaited_once_with(
        "wss://api.cloudflare.com/client/v4/accounts/acct/browser-run/devtools/browser",
        headers={"Authorization": "Bearer tok"},
    )
    assert provider.max_concurrent_renders == BROWSER_RUN_MAX_CONCURRENT_RENDERS
    assert provider.idle_close_seconds == BROWSER_RUN_IDLE_CLOSE_SECONDS


async def test_a_browser_that_never_opened_leaves_no_driver_behind(chromium: FakeChromium) -> None:
    chromium.launch_error = RuntimeError("refused")

    with pytest.raises(RuntimeError, match="refused"):
        async with chromium_page({"width": 1, "height": 1}):
            pass

    assert [playwright.stopped for playwright in chromium.playwrights] == [True]
