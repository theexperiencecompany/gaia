"""Read the current page's content to answer a question, through the driver's page read."""

from __future__ import annotations

from app.constants.browser import PAGE_NOT_READ
from app.services.browser.driver.chat_model import build_text_model
from app.services.browser.live import LiveBrowser


async def read_page(browser: LiveBrowser, query: str) -> str:
    """Return what the page says about query, read by the small text model and metered to the run."""
    outcome = await browser.driver.extract(query, build_text_model(browser.meter))
    if outcome.error:
        return PAGE_NOT_READ.format(error=browser.secrets.mask(outcome.error))
    return browser.secrets.mask(outcome.content or "")
