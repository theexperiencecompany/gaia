"""Where a render's browser runs: launched in this process, or a Cloudflare Browser Run session."""

from __future__ import annotations

from typing import Protocol

from playwright.async_api import Browser, Playwright

from app.constants.browser import BrowserProvider
from app.constants.render import (
    BROWSER_RUN_IDLE_CLOSE_SECONDS,
    BROWSER_RUN_MAX_CONCURRENT_RENDERS,
    CHROMIUM_IDLE_CLOSE_SECONDS,
    CHROMIUM_LAUNCH_ARGS,
    CHROMIUM_MAX_CONCURRENT_RENDERS,
)
from app.utils.browser_run import browser_run_cdp_url, browser_run_headers


class RenderBrowser(Protocol):
    """A source of browsers to render in, and how hard one may be used.

    Stopping the playwright a browser was opened with is what lets the browser go.
    """

    max_concurrent_renders: int
    idle_close_seconds: float

    async def open(self, playwright: Playwright) -> Browser: ...


class LocalChromium:
    """Playwright's headless Chromium, in this container."""

    max_concurrent_renders = CHROMIUM_MAX_CONCURRENT_RENDERS
    idle_close_seconds = CHROMIUM_IDLE_CLOSE_SECONDS

    async def open(self, playwright: Playwright) -> Browser:
        return await playwright.chromium.launch(headless=True, args=CHROMIUM_LAUNCH_ARGS)


class BrowserRunChromium:
    """A Cloudflare Browser Run session driven over CDP."""

    max_concurrent_renders = BROWSER_RUN_MAX_CONCURRENT_RENDERS
    idle_close_seconds = BROWSER_RUN_IDLE_CLOSE_SECONDS

    async def open(self, playwright: Playwright) -> Browser:
        return await playwright.chromium.connect_over_cdp(
            browser_run_cdp_url(), headers=browser_run_headers()
        )


_RENDER_BROWSERS: dict[BrowserProvider, RenderBrowser] = {
    BrowserProvider.LOCAL: LocalChromium(),
    BrowserProvider.CLOUDFLARE: BrowserRunChromium(),
}


def render_browser(provider: BrowserProvider) -> RenderBrowser:
    """Return the render browser a deployment's provider names."""
    return _RENDER_BROWSERS[provider]
