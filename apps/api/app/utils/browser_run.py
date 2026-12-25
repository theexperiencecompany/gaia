"""Cloudflare Browser Run: where its browsers are reached and what each request carries."""

from __future__ import annotations

from app.config.settings import settings

_ACCOUNT_API = "api.cloudflare.com/client/v4/accounts"


def browser_run_headers() -> dict[str, str]:
    """Return the auth header every Browser Run request and CDP socket carries."""
    return {"Authorization": f"Bearer {settings.CLOUDFLARE_BROWSER_RUN_TOKEN}"}


def browser_run_cdp_url() -> str:
    """Return the socket that opens a new Browser Run session; Cloudflare ends it after 60 s without a command."""
    return f"wss://{_ACCOUNT_API}/{settings.browser_run_account_id}/browser-run/devtools/browser"


def browser_run_content_url() -> str:
    """Return the endpoint that answers with a page's HTML once its scripts have run."""
    return f"https://{_ACCOUNT_API}/{settings.browser_run_account_id}/browser-run/content"
