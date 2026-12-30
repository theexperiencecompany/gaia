"""What the sandbox's CDP connection may reach: one browser context, public http(s) pages, no secret.

The proxy (proxy.py) runs every client command and engine frame through these: a
command is refused, or rewritten to stay in the session's context; a frame from
another context is dropped; a secret GAIA typed is masked out of what is read.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

from pydantic import JsonValue

from app.browser_host.cdp_policy import (
    NAVIGATE_METHOD,
    REQUEST_WILL_BE_SENT,
    WITHHELD_EVENTS,
    WITHHELD_REQUEST_FIELDS,
    CdpRule,
    rule_for,
)
from app.config.browser_host_settings import browser_host_settings
from app.constants.browser import BROWSER_BLANK_URL
from app.utils.secret_masking import value_masker
from app.utils.url_safety import assert_public_http_url, http_origin

# Downstream events that leak other contexts unless filtered by browserContextId.
_CONTEXT_SCOPED_EVENTS = frozenset(
    {
        "Target.attachedToTarget",
        "Target.targetCreated",
        "Target.targetInfoChanged",
    }
)

# Network.setBlockedURLs filters subresources only and does not stop a top-level
# navigation, so file:///etc/passwd and chrome:// are refused here, before the engine.
_ALLOWED_NAVIGATION_SCHEMES = frozenset({"http", "https"})
CREATE_TARGET_METHOD = "Target.createTarget"
_NAVIGATION_METHODS = frozenset({NAVIGATE_METHOD, CREATE_TARGET_METHOD})
_CONTEXT_PARAM = "browserContextId"
_TARGET_INFOS = "targetInfos"
_SET_AUTO_ATTACH_METHOD = "Target.setAutoAttach"
_SET_DISCOVER_METHOD = "Target.setDiscoverTargets"

_CONTEXT_LIFECYCLE_REFUSAL = "the host owns context lifecycle (one context per session)"
_BROWSER_WIDE_REFUSAL = "it reaches past this session's browser context"
# Every method this proxy refuses outright, keyed to the reason the client is
# told: one table, so a method can never be refused without one.
_REFUSAL_REASONS: dict[str, str] = {
    # Set per context at creation; browser-use's DownloadsWatchdog would point it elsewhere.
    "Browser.setDownloadBehavior": "the host decides where this session downloads",
    "Page.setDownloadBehavior": "the host decides where this session downloads",
    # A client minting contexts grows memory unreaped; one disposing them could end a sibling's.
    "Target.createBrowserContext": _CONTEXT_LIFECYCLE_REFUSAL,
    "Target.disposeBrowserContext": _CONTEXT_LIFECYCLE_REFUSAL,
    "Target.getBrowserContexts": _BROWSER_WIDE_REFUSAL,
    "Browser.close": _BROWSER_WIDE_REFUSAL,
    "Browser.crash": _BROWSER_WIDE_REFUSAL,
    "Browser.crashGpuProcess": _BROWSER_WIDE_REFUSAL,
}


def _navigation_url(message: dict[str, Any]) -> str | None:
    """Return the URL a navigation command opens, or None when it is not one or opens the blank page."""
    if message.get("method") not in _NAVIGATION_METHODS:
        return None
    params = message.get("params")
    if not isinstance(params, dict):
        return None
    url = params.get("url")
    # An empty URL opens the blank page too.
    if not isinstance(url, str) or not url or url == BROWSER_BLANK_URL:
        return None
    return url


def _refused_navigation_url(message: dict[str, Any]) -> str | None:
    """Return the URL to refuse when this command navigates anywhere but an explicit http(s) URL."""
    url = _navigation_url(message)
    if url is None:
        return None
    # CDP navigations take absolute URLs only; a scheme-less string is not resolved
    # against the current page, so it is refused like any foreign scheme.
    if urlsplit(url).scheme.lower() not in _ALLOWED_NAVIGATION_SCHEMES:
        return url
    return None


def refusal_reason(message: dict[str, Any]) -> str | None:
    """Why this client command must not reach the engine, or None to forward or gate it."""
    method = message.get("method")
    if isinstance(method, str) and method in _REFUSAL_REASONS:
        return f"{method} refused: {_REFUSAL_REASONS[method]}"
    if rule_for(method) is CdpRule.REFUSE:
        return f"{method} refused: not available to the sandbox"
    url = _refused_navigation_url(message)
    if url is not None:
        return f"navigation to {url} refused: only http and https URLs are allowed"
    return None


async def refused_private_target(message: dict[str, Any]) -> str | None:
    """Why this navigation must not reach the engine: its host resolves to a non-public address.

    The engine resolves the name again itself, so this cannot stop DNS rebinding;
    Obscura's own resolver guard and the egress firewall are what hold there, and
    for the in-page redirects and subresources that never pass this proxy. Only the
    exact origins a test stack allows (never set in production) skip the check.
    """
    url = _navigation_url(message)
    if url is None:
        return None
    allowed = browser_host_settings.BROWSER_HOST_ALLOW_PRIVATE_ORIGINS
    try:
        if allowed and http_origin(url) in allowed:
            return None
        await assert_public_http_url(url)
    except ValueError as exc:
        return f"navigation to {url} refused: {exc}"
    return None


def _event_context_id(params: dict[str, Any]) -> str | None:
    target_info = params.get("targetInfo")
    if isinstance(target_info, dict):
        ctx = target_info.get(_CONTEXT_PARAM)
        return ctx if isinstance(ctx, str) else None
    return None


def rewrite_upstream(
    message: dict[str, Any], context_id: str, gettargets_ids: set[int]
) -> dict[str, Any]:
    """Client -> engine: pin new pages to this context; track getTargets ids."""
    method = message.get("method")
    if method == "Target.getTargets":
        message_id = message.get("id")
        if isinstance(message_id, int):
            gettargets_ids.add(message_id)
    elif method == CREATE_TARGET_METHOD:
        params = message.setdefault("params", {})
        # Pinned even over a client-supplied id: a page opened in the default or a
        # foreign context would act inside a jar another tenant shares.
        if isinstance(params, dict):
            params[_CONTEXT_PARAM] = context_id
    elif method == _SET_AUTO_ATTACH_METHOD and "sessionId" not in message:
        params = message.get("params")
        # Browser-wide it reaches other sessions' new pages too, and a page paused there never resumes.
        if isinstance(params, dict):
            params["waitForDebuggerOnStart"] = False
    elif method == _SET_DISCOVER_METHOD:
        # The host hears of the user's windows on this connection too (host.py).
        message["params"] = {"discover": True}
    return message


def filter_downstream(
    message: dict[str, Any], context_id: str, gettargets_ids: set[int]
) -> dict[str, Any] | None:
    """Engine -> client: trim getTargets, drop cross-context events. None = drop."""
    message_id = message.get("id")
    if isinstance(message_id, int) and message_id in gettargets_ids:
        gettargets_ids.discard(message_id)
        result = message.get("result")
        if isinstance(result, dict) and isinstance(result.get(_TARGET_INFOS), list):
            result[_TARGET_INFOS] = [
                ti for ti in result[_TARGET_INFOS] if ti.get(_CONTEXT_PARAM) == context_id
            ]
        return message

    method = message.get("method")
    if method in WITHHELD_EVENTS:
        return None
    if method == REQUEST_WILL_BE_SENT:
        request = message["params"]["request"]
        for field in WITHHELD_REQUEST_FIELDS:
            request.pop(field, None)
    if method in _CONTEXT_SCOPED_EVENTS:
        event_ctx = _event_context_id(message.get("params", {}))
        if event_ctx is not None and event_ctx != context_id:
            return None
    return message


def without_secrets(value: JsonValue, secrets: set[str]) -> JsonValue:
    """Return value with every secret masked in its strings, its JSON shape untouched.

    A page script can read a field's value back, and the sandbox never holds a secret.
    """
    return _masked_json(value, value_masker(frozenset(secrets)))


def _masked_json(value: JsonValue, mask: Callable[[str], str]) -> JsonValue:
    if isinstance(value, str):
        return mask(value)
    if isinstance(value, dict):
        return {key: _masked_json(item, mask) for key, item in value.items()}
    if isinstance(value, list):
        return [_masked_json(item, mask) for item in value]
    return value
