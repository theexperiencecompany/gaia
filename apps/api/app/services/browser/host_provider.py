"""Where a new live browser opens: our own Chromium host, or a Cloudflare Container of its own."""

from __future__ import annotations

from typing import assert_never
from uuid import uuid4

from app.config.settings import settings
from app.constants.browser import BrowserProvider


def chrome_host_url() -> str:
    """Return our own Chrome host: BROWSER_CHROME_HOST_URL, or BROWSER_HOST_URL when it runs Chrome itself."""
    return settings.BROWSER_CHROME_HOST_URL or settings.BROWSER_HOST_URL


def new_session_host_url() -> str:
    """Return the browser host the next session opens on; the session keeps it for life.

    A container's address is a fresh random id: opening a session there is what starts it.
    """
    match settings.LIVE_BROWSER_PROVIDER:
        case BrowserProvider.LOCAL:
            return chrome_host_url()
        case BrowserProvider.CLOUDFLARE:
            return f"{(settings.BROWSER_CONTAINERS_URL or '').rstrip('/')}/hosts/{uuid4().hex}"
        case provider:
            assert_never(provider)
