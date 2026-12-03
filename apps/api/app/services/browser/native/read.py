"""Read the current page's content to answer a question, through Browser-Use's extract action."""

from __future__ import annotations

from app.constants.browser import BrowserUseAction
from app.constants.browser_native import PAGE_NOT_READ
from app.services.browser.native.driver.chat_model import build_text_model
from app.services.browser.native.live import NativeBrowser


async def read_page(browser: NativeBrowser, query: str) -> str:
    """Return what the page says about query, read by the small text model and metered to the run."""
    outcome = await browser.driver.act(
        BrowserUseAction.EXTRACT,
        {"query": query, "extract_links": False, "start_from_char": 0},
        None,
        reader=build_text_model(browser.meter),
    )
    if outcome.error:
        return PAGE_NOT_READ.format(error=browser.secrets.mask(outcome.error))
    return browser.secrets.mask(outcome.content or "")
