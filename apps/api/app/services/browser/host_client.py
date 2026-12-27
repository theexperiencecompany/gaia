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

from http import HTTPMethod, HTTPStatus
from typing import Protocol

import httpx
from playwright.sync_api import StorageState

from app.browser_host.wire import (
    BrowserHolder,
    CellRunningRequest,
    CreatedSession,
    CreateSessionRequest,
    FieldValue,
    FieldValues,
    HolderRequest,
    HostConflict,
    LeaseRequest,
    PageLoad,
    RefusalInfo,
    RefusalVerdict,
    RestoredFields,
    SeedLoginRequest,
    SessionInfo,
    StorageStateResponse,
    TypedSecret,
    TypeSecretRequest,
)
from app.config.settings import settings
from app.constants.browser import (
    BROWSER_HOST_DEADLINE_HEADER,
    BROWSER_HOST_KEY_HEADER,
    IrreversibleKind,
)
from app.services.browser.exceptions import (
    BrowserConcurrencyLimit,
    BrowserHostConflict,
    BrowserSessionGone,
    BrowserUnavailableError,
)

# Context creation opens a page and may seed a saved login; give it real headroom.
#: One pool of keep-alive connections for every host: a cell makes several calls, each a new TLS handshake otherwise.
_http = httpx.AsyncClient()
_CREATE_TIMEOUT_SECONDS = 30.0
_DEFAULT_TIMEOUT_SECONDS = 15.0


class HostAddress(Protocol):
    """Where one host session lives: its id on the host and the host's URL."""

    @property
    def session_id(self) -> str: ...

    @property
    def host_url(self) -> str: ...


async def _request(
    method: HTTPMethod,
    path: str,
    host_url: str,
    *,
    timeout: float = _DEFAULT_TIMEOUT_SECONDS,
    body: CreateSessionRequest
    | LeaseRequest
    | CellRunningRequest
    | FieldValues
    | TypeSecretRequest
    | RefusalVerdict
    | HolderRequest
    | SeedLoginRequest
    | None = None,
) -> httpx.Response:
    """Make one keyed request to the host, carrying the deadline the host must answer inside."""
    headers = {BROWSER_HOST_DEADLINE_HEADER: str(timeout)}
    if settings.BROWSER_HOST_KEY:
        headers[BROWSER_HOST_KEY_HEADER] = settings.BROWSER_HOST_KEY
    try:
        response = await _http.request(
            method.value,
            f"{host_url.removesuffix('/')}{path}",
            json=body.model_dump() if body else None,
            headers=headers,
            timeout=timeout,
        )
    except httpx.HTTPError as exc:
        raise BrowserUnavailableError(
            f"Could not reach the browser host at {host_url}: {exc}"
        ) from exc
    if response.status_code == HTTPStatus.TOO_MANY_REQUESTS:
        raise BrowserConcurrencyLimit("The browser host is at capacity; try again shortly.")
    try:
        response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        message = f"Browser host returned {response.status_code} for {response.request.url}"
        if response.status_code == HTTPStatus.NOT_FOUND:
            raise BrowserSessionGone(message) from exc
        if response.status_code == HTTPStatus.CONFLICT:
            raise BrowserHostConflict(
                HostConflict.model_validate_json(response.content).detail
            ) from exc
        raise BrowserUnavailableError(message) from exc
    return response


async def create_session(
    storage_state: StorageState | None, host_url: str, user_id: str
) -> CreatedSession:
    """Create user_id an isolated browser session, seeding storage_state when given.

    The session lives on a lease: each write of its record renews it for the record's lifetime.
    """
    response = await _request(
        HTTPMethod.POST,
        "/sessions",
        host_url,
        timeout=_CREATE_TIMEOUT_SECONDS,
        body=CreateSessionRequest(storage_state=storage_state, user_id=user_id),
    )
    return CreatedSession.model_validate(response.json())


async def delete_session(host: HostAddress) -> StorageState:
    """Dispose the session and return its storage_state for persistence."""
    response = await _request(HTTPMethod.DELETE, f"/sessions/{host.session_id}", host.host_url)
    return StorageStateResponse.model_validate(response.json()).storage_state


async def read_storage_state(host: HostAddress) -> StorageState:
    """Return the open session's storage_state now; the session stays open."""
    response = await _request(
        HTTPMethod.GET, f"/sessions/{host.session_id}/storage-state", host.host_url
    )
    return StorageStateResponse.model_validate(response.json()).storage_state


async def renew_session_lease(host: HostAddress, seconds: float) -> None:
    """Hold the session for seconds from now; the host disposes it once that runs out. Raises BrowserSessionGone once it has ended."""
    await _request(
        HTTPMethod.POST,
        f"/sessions/{host.session_id}/lease",
        host.host_url,
        body=LeaseRequest(seconds=seconds),
    )


async def note_cell(host: HostAddress, seconds: float) -> None:
    """Tell the host the agent's code runs for up to seconds from now, 0 once it has ended: its page stays awake meanwhile."""
    await _request(
        HTTPMethod.PUT,
        f"/sessions/{host.session_id}/cell",
        host.host_url,
        body=CellRunningRequest(seconds=seconds),
    )


async def get_session(
    host: HostAddress, *, timeout: float = _DEFAULT_TIMEOUT_SECONDS
) -> SessionInfo:
    """Fetch the host's current view of a session."""
    response = await _request(
        HTTPMethod.GET, f"/sessions/{host.session_id}", host.host_url, timeout=timeout
    )
    return SessionInfo.model_validate(response.json())


async def read_refusal(host: HostAddress, refusal_id: str) -> RefusalInfo:
    """Read what the host's CDP gate stopped, from its own record; BrowserHostConflict when it holds no such refusal."""
    response = await _request(
        HTTPMethod.GET, f"/sessions/{host.session_id}/refusals/{refusal_id}", host.host_url
    )
    return RefusalInfo.model_validate(response.json())


async def permit_refusal(host: HostAddress, refusal_id: str) -> None:
    """Let the one step a refusal stopped through once; BrowserHostConflict when it never can be."""
    await _request(
        HTTPMethod.POST, f"/sessions/{host.session_id}/refusals/{refusal_id}/permit", host.host_url
    )


async def judge_refusal(
    host: HostAddress, refusal_id: str, final: IrreversibleKind, summary: str
) -> None:
    """Tell the host held page JavaScript takes a final step; BrowserHostConflict when it was not held for a check."""
    await _request(
        HTTPMethod.POST,
        f"/sessions/{host.session_id}/refusals/{refusal_id}/verdict",
        host.host_url,
        body=RefusalVerdict(final=final, summary=summary),
    )


async def type_secret(host: HostAddress, text: str, site: str) -> str:
    """Have the host type a secret into the focused field on site; BrowserHostConflict when it is off site."""
    response = await _request(
        HTTPMethod.POST,
        f"/sessions/{host.session_id}/type",
        host.host_url,
        body=TypeSecretRequest(text=text, site=site),
    )
    return TypedSecret.model_validate(response.json()).host


async def give_browser(host: HostAddress, holder: BrowserHolder) -> None:
    """Tell the host who drives now: the page fits the user's screen only while they do."""
    await _request(
        HTTPMethod.POST,
        f"/sessions/{host.session_id}/holder",
        host.host_url,
        body=HolderRequest(holder=holder),
    )


async def seed_login(host: HostAddress, login: SeedLoginRequest) -> None:
    """Add a login to the open session and open its page with it."""
    await _request(
        HTTPMethod.POST,
        f"/sessions/{host.session_id}/login",
        host.host_url,
        timeout=_CREATE_TIMEOUT_SECONDS,
        body=login,
    )


async def read_fields(host: HostAddress) -> list[FieldValue]:
    """Read what the focused page's visible fields hold, a password only as set."""
    response = await _request(HTTPMethod.GET, f"/sessions/{host.session_id}/fields", host.host_url)
    return FieldValues.model_validate(response.json()).fields


async def restore_fields(host: HostAddress, fields: list[FieldValue]) -> int:
    """Put recorded field values back on the focused page; return how many landed."""
    response = await _request(
        HTTPMethod.POST,
        f"/sessions/{host.session_id}/fields",
        host.host_url,
        body=FieldValues(fields=fields),
    )
    return RestoredFields.model_validate(response.json()).restored


async def read_load(host: HostAddress) -> PageLoad:
    """Read how the focused page's last load went."""
    response = await _request(HTTPMethod.GET, f"/sessions/{host.session_id}/load", host.host_url)
    return PageLoad.model_validate(response.json())


async def screenshot(host: HostAddress) -> bytes:
    """Photograph the focused page's visible area as a JPEG step photo."""
    response = await _request(
        HTTPMethod.GET, f"/sessions/{host.session_id}/screenshot", host.host_url
    )
    return response.content
