"""API-side client for the browser host, a thin async wrapper over its JSON API.

The host owns the engine and enforces admission; this client just speaks to it.
create_session returns the two websocket URLs the runner hands to browser-use,
cdp_ws and live_ws for the live-view proxy, and renew_session_lease holds the
session as long as the record it backs lives. Every call sends its own deadline, so the host
finishes or gives up inside it. A host at capacity raises BrowserConcurrencyLimit;
a session the host no longer holds raises BrowserSessionGone; any other failure
raises BrowserUnavailableError, so the browser tool degrades to a clean "not
available" message rather than a raw stack trace.
"""

from __future__ import annotations

from http import HTTPMethod

import httpx
from playwright.sync_api import StorageState

from app.browser_host.wire import (
    CreatedSession,
    CreateSessionRequest,
    LeaseRequest,
    SessionInfo,
    StorageStateResponse,
)
from app.config.settings import settings
from app.constants.browser import BROWSER_HOST_DEADLINE_HEADER, BROWSER_HOST_KEY_HEADER
from app.services.browser.exceptions import (
    BrowserConcurrencyLimit,
    BrowserSessionGone,
    BrowserUnavailableError,
)

# Context creation opens a page and may seed a saved login; give it real headroom.
_CREATE_TIMEOUT_SECONDS = 30.0
_DEFAULT_TIMEOUT_SECONDS = 15.0
_AT_CAPACITY_STATUS = 429
_SESSION_GONE_STATUS = 404


async def _request(
    method: HTTPMethod,
    path: str,
    host_url: str,
    *,
    timeout: float = _DEFAULT_TIMEOUT_SECONDS,
    body: CreateSessionRequest | LeaseRequest | None = None,
) -> httpx.Response:
    """Make one keyed request to the host, carrying the deadline the host must answer inside."""
    headers = {BROWSER_HOST_DEADLINE_HEADER: str(timeout)}
    if settings.BROWSER_HOST_KEY:
        headers[BROWSER_HOST_KEY_HEADER] = settings.BROWSER_HOST_KEY
    try:
        async with httpx.AsyncClient(base_url=host_url, timeout=timeout, headers=headers) as client:
            response = await client.request(
                method.value, path, json=body.model_dump() if body else None
            )
    except httpx.HTTPError as exc:
        raise BrowserUnavailableError(
            f"Could not reach the browser host at {host_url}: {exc}"
        ) from exc
    if response.status_code == _AT_CAPACITY_STATUS:
        raise BrowserConcurrencyLimit("The browser host is at capacity; try again shortly.")
    try:
        response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        message = f"Browser host returned {response.status_code} for {response.request.url}"
        if response.status_code == _SESSION_GONE_STATUS:
            raise BrowserSessionGone(message) from exc
        raise BrowserUnavailableError(message) from exc
    return response


async def create_session(storage_state: StorageState | None, host_url: str) -> CreatedSession:
    """Create an isolated browser session, seeding storage_state when given.

    The session lives on a lease: each write of its record renews it for the record's lifetime.
    """
    response = await _request(
        HTTPMethod.POST,
        "/sessions",
        host_url,
        timeout=_CREATE_TIMEOUT_SECONDS,
        body=CreateSessionRequest(storage_state=storage_state),
    )
    return CreatedSession.model_validate(response.json())


async def delete_session(session_id: str, host_url: str) -> StorageState:
    """Dispose the session and return its storage_state for persistence."""
    response = await _request(HTTPMethod.DELETE, f"/sessions/{session_id}", host_url)
    return StorageStateResponse.model_validate(response.json()).storage_state


async def read_storage_state(session_id: str, host_url: str) -> StorageState:
    """Return the open session's storage_state now; the session stays open."""
    response = await _request(HTTPMethod.GET, f"/sessions/{session_id}/storage-state", host_url)
    return StorageStateResponse.model_validate(response.json()).storage_state


async def renew_session_lease(session_id: str, host_url: str, seconds: float) -> None:
    """Hold the session for seconds from now; the host disposes it once that runs out. Raises BrowserSessionGone once it has ended."""
    await _request(
        HTTPMethod.POST,
        f"/sessions/{session_id}/lease",
        host_url,
        body=LeaseRequest(seconds=seconds),
    )


async def get_session(
    session_id: str, host_url: str, *, timeout: float = _DEFAULT_TIMEOUT_SECONDS
) -> SessionInfo:
    """Fetch the host's current view of a session."""
    response = await _request(HTTPMethod.GET, f"/sessions/{session_id}", host_url, timeout=timeout)
    return SessionInfo.model_validate(response.json())
