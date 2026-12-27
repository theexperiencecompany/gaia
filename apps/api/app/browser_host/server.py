"""The browser-host HTTP/WS service: one engine behind a small JSON API.

Endpoints (all internal; the port is never published):
  * POST   /sessions                      create an isolated context (429 at capacity)
  * DELETE /sessions/{id}                 dispose it, returning its storage_state
  * GET    /sessions/{id}/storage-state   its storage_state now, leaving it open; POST /login adds one
  * POST   /sessions/{id}/lease           hold it {seconds} from now, its record's lifetime
  * PUT    /sessions/{id}/cell            agent code runs on it for {seconds}, 0 once it ended
  * GET    /sessions/{id}                 liveness, page url/title; POST /holder gives it to the user or GAIA
  * GET    /healthz                       CDP responsiveness (503 when wedged)
  * WS     /cdp/{id}                      the per-session CDP filtering proxy
  * WS     /live/{id}                     the screencast + input live view

REST calls carry the shared host key; a websocket carries its session's own
token, so a leaked URL reaches that one session and nothing else.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from functools import partial
from operator import attrgetter
import os
import secrets
import signal
from typing import Annotated, TypeVar
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request, Response, WebSocket, status
from fastapi.responses import JSONResponse

from app.browser_host.cdp_mux import CdpCommandError, CdpConnectionClosed, CDPTimeoutError
from app.browser_host.context_filter import refused_address
from app.browser_host.focused_page import focused_page
from app.browser_host.host import (
    AtCapacityError,
    BrowserHost,
    EngineUnresponsiveError,
    HostSession,
    SessionNotFoundError,
)
from app.browser_host.page_reads import photograph, read_fields, read_load, restore_fields
from app.browser_host.proxy import run_cdp_proxy
from app.browser_host.pumps import is_closed
from app.browser_host.screencast import run_live_view
from app.browser_host.storage import LoginNotTaken, add_login
from app.browser_host.typing import FieldNotForSecretError, FieldNotOnSiteError, type_into_focus
from app.browser_host.wire import (
    CellRunningRequest,
    ConflictReason,
    CreatedSession,
    CreateSessionRequest,
    FieldValues,
    HealthResponse,
    HolderRequest,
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
from app.config.browser_host_settings import browser_host_settings
from app.config.deployment import DeploymentKind
from app.constants.browser import (
    BROWSER_HOST_DEADLINE_HEADER,
    BROWSER_HOST_KEY_HEADER,
    HostRequestFailure,
    LiveViewCloseCode,
)
from app.constants.log_tags import LogTag
from app.schemas.errors import error_responses
from shared.py.wide_events import log, log_context

# WebSocket close codes in the application 4xxx range.
_WS_AUTH_FAILED = 4401
_WS_TOKEN_PARAM = "token"  # nosec B105 -- the query parameter's name, not a credential
# Kept back from the caller's deadline for the answer to travel home in.
_DEADLINE_MARGIN_SECONDS = 1.0
_LOGIN_PAGE_TIMEOUT_SECONDS = 10.0
_ALLOWED_WS_ORIGIN_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})

_T = TypeVar("_T")


class _DeadlineExceeded(RuntimeError):
    """Raised when a request outlives the deadline its caller sent."""


def _exit_for_restart() -> None:
    """Shut the process down so its orchestrator starts a fresh one; __main__ exits non-zero."""
    os.kill(os.getpid(), signal.SIGTERM)


_host = BrowserHost(on_fatal=_exit_for_restart)


def host_failed() -> bool:
    """Whether the host gave up because no engine could be brought back."""
    return _host.failed


# --- authentication -------------------------------------------------------
# A rendered page can fetch() localhost, so every REST endpoint requires the shared
# key and every websocket its session's token. Production refuses to serve keyless.


def _key_valid(candidate: str | None) -> bool:
    key = browser_host_settings.BROWSER_HOST_KEY
    if key is None:
        # Fine outside production (local dev tooling); in production an unkeyed
        # host is unsafe to serve, so every request fails loud instead.
        return browser_host_settings.ENV != DeploymentKind.PRODUCTION
    return candidate is not None and secrets.compare_digest(candidate, key)


def _require_host_key(request: Request) -> None:
    if not _key_valid(request.headers.get(BROWSER_HOST_KEY_HEADER)):
        log.fail(HostRequestFailure.INVALID_HOST_KEY)
        raise HTTPException(status_code=401, detail="missing or invalid host key")


def _ws_origin_allowed(websocket: WebSocket) -> bool:
    """Reject a non-loopback Origin: server-side clients send none, a rendered page would."""
    origin = websocket.headers.get("origin")
    if not origin:
        return True
    host = urlsplit(origin if "://" in origin else f"//{origin}").hostname
    if host not in _ALLOWED_WS_ORIGIN_HOSTS:
        log.warning(f"{LogTag.BROWSER} browser host WS rejected: cross-origin Origin")
        return False
    return True


def _ws_url(host_url: str, path: str, token: str) -> str:
    """Absolute ws(s) URL for a host path under host_url, carrying the session's token."""
    # Each replace only UPGRADES the configured scheme to its websocket form; the
    # http arm applies only when the operator configured a plaintext host URL.
    base = host_url.replace("https://", "wss://", 1)  # NOSONAR python:S5332
    base = base.replace("http://", "ws://", 1)  # NOSONAR python:S5332
    return f"{base.rstrip('/')}{path}?{_WS_TOKEN_PARAM}={token}"


async def _within_deadline(request: Request, work: Callable[[], Awaitable[_T]]) -> _T:
    """Run work inside the deadline the caller sent, so the host never works on for nobody."""
    header = request.headers.get(BROWSER_HOST_DEADLINE_HEADER)
    if header is None:
        return await work()
    budget = float(header) - _DEADLINE_MARGIN_SECONDS
    scope = asyncio.timeout(budget)
    try:
        async with scope:
            return await work()
    except TimeoutError as exc:
        if scope.expired():
            raise _DeadlineExceeded(f"deadline of {header}s passed") from exc
        raise


@asynccontextmanager
async def _lifespan(_app: FastAPI) -> AsyncGenerator[None]:
    await _host.start()
    try:
        yield
    finally:
        await _host.stop()


app = FastAPI(lifespan=_lifespan)
#: Every HTTP route: the API's calls, each carrying the host key.
router = APIRouter(dependencies=[Depends(_require_host_key)])


_GONE = (404, HostRequestFailure.SESSION_NOT_FOUND, "session not found")
_UNRESPONSIVE = (503, HostRequestFailure.ENGINE_UNRESPONSIVE, "browser engine unresponsive")
# Every route's failures map here, in one table: a session that is gone (never
# was, ended, or its connection dropped) is a 404 wherever it is noticed.
_REFUSALS: dict[type[Exception], tuple[int, HostRequestFailure, str]] = {
    SessionNotFoundError: _GONE,
    CdpConnectionClosed: _GONE,
    EngineUnresponsiveError: _UNRESPONSIVE,
    CDPTimeoutError: _UNRESPONSIVE,
    CdpCommandError: (502, HostRequestFailure.ENGINE_REFUSED, "browser engine refused the request"),
    _DeadlineExceeded: (504, HostRequestFailure.DEADLINE_EXCEEDED, "the caller's deadline passed"),
}


async def _refuse(_request: Request, exc: Exception) -> Response:
    """Answer a failure from the table with its status, and log why on the request's event."""
    status, failure, detail = _REFUSALS[type(exc)]
    log.fail(failure, error_type=type(exc).__name__)
    return JSONResponse(status_code=status, content={"detail": detail})


for _refused_type in _REFUSALS:
    app.add_exception_handler(_refused_type, _refuse)

# Polled by the orchestrator; a degraded engine is logged by healthz itself.
_UNLOGGED_PATHS = frozenset({"/healthz"})


@app.middleware("http")
async def _request_wide_event(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    """One wide event per host request: its route, status, engine and, when refused, why."""
    if request.url.path in _UNLOGGED_PATHS:
        return await call_next(request)
    async with log_context(
        "browser_host_request",
        method=request.method,
        path=request.url.path,
        engine=browser_host_settings.BROWSER_ENGINE.value,
    ):
        response = await call_next(request)
        log.set(status_code=response.status_code)
        return response


@router.post("/sessions", responses=error_responses({429: "at_capacity"}))
async def create_session(request: Request, payload: CreateSessionRequest) -> CreatedSession:
    """Create a context on the host for one session; 429 at capacity."""
    log.set(browser={"operation": "create"})
    try:
        session = await _within_deadline(
            request, partial(_host.create_context, payload.storage_state, payload.user_id)
        )
    except AtCapacityError as exc:
        admission = {
            "admission": exc.gate.value,
            "used_mb": exc.used_mb,
            "limit_mb": exc.limit_mb,
            "projected_mb": exc.projected_mb,
            "sessions": exc.sessions,
            "pending": exc.pending,
        }
        log.warning(f"{LogTag.BROWSER} browser host at capacity", browser=admission)
        log.fail(HostRequestFailure.AT_CAPACITY, browser=admission)
        raise HTTPException(status_code=429, detail="at_capacity") from exc
    return CreatedSession(
        session_id=session.session_id,
        cdp_ws=_ws_url(
            browser_host_settings.BROWSER_HOST_SANDBOX_URL
            or browser_host_settings.BROWSER_HOST_URL,
            f"/cdp/{session.session_id}",
            session.cdp_token,
        ),
        live_ws=_ws_url(
            browser_host_settings.BROWSER_HOST_URL,
            f"/live/{session.session_id}",
            session.live_token,
        ),
        engine=session.engine.kind,
    )


@router.delete("/sessions/{session_id}")
async def delete_session(request: Request, session_id: str) -> StorageStateResponse:
    """Dispose the context and return the storage state to persist."""
    log.set(browser={"session_id": session_id, "operation": "delete"})
    storage_state = await _within_deadline(request, partial(_host.dispose_context, session_id))
    return StorageStateResponse(storage_state=storage_state)


@router.get("/sessions/{session_id}/storage-state")
async def read_storage_state(request: Request, session_id: str) -> StorageStateResponse:
    """Return the open context's storage state, as a sign-in the user just finished left it."""
    log.set(browser={"session_id": session_id, "operation": "read_storage_state"})
    storage_state = await _within_deadline(request, partial(_host.read_storage_state, session_id))
    return StorageStateResponse(storage_state=storage_state)


@router.post("/sessions/{session_id}/lease", status_code=204)
async def renew_session_lease(session_id: str, payload: LeaseRequest) -> None:
    """Hold the session as long as the payload says; one nothing holds again is disposed when it runs out."""
    log.set(browser={"session_id": session_id, "operation": "lease"})
    _host.renew_lease(session_id, payload.seconds)


@router.put("/sessions/{session_id}/cell", status_code=204)
async def note_cell(session_id: str, payload: CellRunningRequest) -> None:
    """Keep the session's pages running while the agent's code does; an unused page is put to sleep."""
    log.set(browser={"session_id": session_id, "operation": "cell"})
    _host.note_cell(session_id, payload.seconds)


@router.get("/sessions/{session_id}")
async def get_session(request: Request, session_id: str) -> SessionInfo:
    """Fetch live session info; 404 when the session is gone, 503 when its engine does not answer."""
    log.set(browser={"session_id": session_id, "operation": "get"})
    return await _within_deadline(request, partial(_host.session_info, session_id))


def _live_session(session_id: str) -> HostSession:
    """Return the route's live session; a gone one raises SessionNotFoundError, the table's 404."""
    return _host.session(session_id)


#: A route's own session, live.
LiveSession = Annotated[HostSession, Depends(_live_session)]


@router.get(
    "/sessions/{session_id}/refusals/{refusal_id}", responses=error_responses({409: "Conflict"})
)
async def read_refusal(session: LiveSession, refusal_id: str) -> RefusalInfo:
    """Return what the CDP gate stopped, from the host's own record; 409 when this session never held it."""
    log.set(browser={"session_id": session.session_id, "operation": "read_refusal"})
    refusal = session.gate.refusals.get(refusal_id)
    if refusal is None:
        raise HTTPException(status.HTTP_409_CONFLICT, detail=ConflictReason.REFUSAL_NOT_FOUND)
    return refusal.info()


@router.post(
    "/sessions/{session_id}/refusals/{refusal_id}/permit",
    status_code=204,
    responses=error_responses({409: "Conflict"}),
)
async def permit_refusal(session: LiveSession, refusal_id: str) -> None:
    """Let the one action a refusal stopped through once; 409 when it can never be permitted."""
    log.set(browser={"session_id": session.session_id, "operation": "permit"})
    try:
        session.gate.permit(refusal_id)
    except KeyError as exc:
        raise HTTPException(
            status.HTTP_409_CONFLICT, detail=ConflictReason.NOT_PERMITTABLE
        ) from exc


@router.post(
    "/sessions/{session_id}/refusals/{refusal_id}/verdict",
    status_code=204,
    responses=error_responses({409: "Conflict"}),
)
async def judge_refusal(session: LiveSession, refusal_id: str, payload: RefusalVerdict) -> None:
    """Record that held page JavaScript takes a final step: it waits on the user's approval from now."""
    log.set(browser={"session_id": session.session_id, "operation": "judge"})
    try:
        session.gate.judge(refusal_id, payload.final, payload.summary)
    except KeyError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, detail=ConflictReason.NOT_JUDGEABLE) from exc


@router.post("/sessions/{session_id}/type", responses=error_responses({409: "Conflict"}))
async def type_secret(
    request: Request, session: LiveSession, payload: TypeSecretRequest
) -> TypedSecret:
    """Type a secret into the focused field when it is on the secret's site; 409 when it is not."""
    log.set(browser={"session_id": session.session_id, "operation": "type_secret"})
    try:
        host = await _within_deadline(
            request, partial(type_into_focus, _host, session, payload.text, payload.site)
        )
    except FieldNotOnSiteError as exc:
        raise HTTPException(
            status.HTTP_409_CONFLICT, detail=ConflictReason.FIELD_NOT_ON_SITE
        ) from exc
    except FieldNotForSecretError as exc:
        raise HTTPException(
            status.HTTP_409_CONFLICT, detail=ConflictReason.FIELD_NOT_FOR_SECRET
        ) from exc
    return TypedSecret(host=host)


@router.post("/sessions/{session_id}/holder", status_code=204)
async def give_browser(request: Request, session: LiveSession, payload: HolderRequest) -> None:
    """Give the browser to the user, whose screen may then size the page, or back to GAIA at its own size."""
    log.set(
        browser={
            "session_id": session.session_id,
            "operation": "give_browser",
            "holder": payload.holder.value,
        }
    )
    await _within_deadline(request, partial(_host.give_browser, session, payload.holder))


@router.post("/sessions/{session_id}/login", status_code=204)
async def seed_login(request: Request, session: LiveSession, payload: SeedLoginRequest) -> None:
    """Sign the open session in with a login made elsewhere, and open its page; 409 when it cannot."""
    log.set(browser={"session_id": session.session_id, "operation": "seed_login"})

    async def seed() -> None:
        if await refused_address(payload.url) is not None:
            raise HTTPException(status.HTTP_409_CONFLICT, detail=ConflictReason.ADDRESS_NOT_PUBLIC)
        try:
            async with focused_page(_host, session, timeout=_LOGIN_PAGE_TIMEOUT_SECONDS) as page:
                await add_login(
                    session.mux, session.context_id, page, payload.url, payload.storage_state
                )
        except LoginNotTaken as exc:
            log.warning(f"{LogTag.BROWSER} A phone's login was not taken", error=str(exc))
            raise HTTPException(
                status.HTTP_409_CONFLICT, detail=ConflictReason.LOGIN_NOT_TAKEN
            ) from exc

    await _within_deadline(request, seed)
    log.audit("login added to a session", session_id=session.session_id)


@router.get("/sessions/{session_id}/fields")
async def read_session_fields(request: Request, session: LiveSession) -> FieldValues:
    """Read what the focused page's visible fields hold, a password only as set."""
    log.set(browser={"session_id": session.session_id, "operation": "read_fields"})
    return FieldValues(fields=await _within_deadline(request, partial(read_fields, _host, session)))


@router.post("/sessions/{session_id}/fields")
async def restore_session_fields(
    request: Request, session: LiveSession, payload: FieldValues
) -> RestoredFields:
    """Put recorded field values back on the focused page by their labels."""
    log.set(browser={"session_id": session.session_id, "operation": "restore_fields"})
    restored = await _within_deadline(
        request, partial(restore_fields, _host, session, payload.fields)
    )
    return RestoredFields(restored=restored)


@router.get("/sessions/{session_id}/load")
async def read_session_load(request: Request, session: LiveSession) -> PageLoad:
    """Read how the focused page's last load went: the browser's error page or a server error shows here."""
    log.set(browser={"session_id": session.session_id, "operation": "read_load"})
    return await _within_deadline(request, partial(read_load, _host, session))


@router.get("/sessions/{session_id}/screenshot")
async def screenshot(request: Request, session: LiveSession) -> Response:
    """Photograph the focused page's visible area as a JPEG step photo."""
    log.set(browser={"session_id": session.session_id, "operation": "screenshot"})
    shot = await _within_deadline(request, partial(photograph, _host, session))
    return Response(content=shot, media_type="image/jpeg")


@router.get("/healthz")
async def healthz(response: Response) -> HealthResponse:
    """Report 503 when CDP is unresponsive so the orchestrator restarts the host."""
    health = await _host.healthz()
    log.set(browser={"operation": "healthz", "session_id": ""})
    if not health.ok:
        response.status_code = 503
    return health


app.include_router(router)


def _ws_wide_event(operation: str, session_id: str) -> AbstractAsyncContextManager[object]:
    """One wide event per websocket, emitted when it closes: which session, and why it was refused."""
    boundary: AbstractAsyncContextManager[object] = log_context(
        "browser_host_ws",
        engine=browser_host_settings.BROWSER_ENGINE.value,
        browser={"operation": operation, "session_id": session_id},
    )
    return boundary


async def _admit_ws(
    websocket: WebSocket, session_id: str, token_of: Callable[[HostSession], str]
) -> HostSession | None:
    """Return the live session this websocket's token (token_of names which) opens, or close it and return None."""
    session = _host.get(session_id)
    if session is None:
        log.fail(HostRequestFailure.SESSION_NOT_FOUND)
        await websocket.close(code=LiveViewCloseCode.SESSION_GONE)
        return None
    token = websocket.query_params.get(_WS_TOKEN_PARAM)
    if token is None or not secrets.compare_digest(token, token_of(session)):
        log.fail(HostRequestFailure.INVALID_SESSION_TOKEN)
        await websocket.close(code=_WS_AUTH_FAILED)
        return None
    if not _ws_origin_allowed(websocket):
        log.fail(HostRequestFailure.INVALID_SESSION_TOKEN)
        await websocket.close(code=_WS_AUTH_FAILED)
        return None
    return session


@app.websocket("/cdp/{session_id}")
async def cdp_endpoint(websocket: WebSocket, session_id: str) -> None:
    """CDP websocket endpoint for one context, proxied through the filter."""
    async with _ws_wide_event("cdp_ws", session_id):
        session = await _admit_ws(websocket, session_id, attrgetter("cdp_token"))
        if session is None:
            return
        await websocket.accept()
        await run_cdp_proxy(_host, session, websocket)


@app.websocket("/live/{session_id}")
async def live_endpoint(websocket: WebSocket, session_id: str) -> None:
    """Screencast + input websocket for one session's live view."""
    async with _ws_wide_event("live_ws", session_id):
        session = await _admit_ws(websocket, session_id, attrgetter("live_token"))
        if session is None:
            return
        await websocket.accept()
        with session.watched():
            await run_live_view(_host, session, websocket)
        if not is_closed(websocket):
            # Teardown unregisters the session before its page goes: say so, or the viewer redials.
            ended = _host.get(session_id) is not session
            await websocket.close(
                code=LiveViewCloseCode.SESSION_GONE if ended else status.WS_1000_NORMAL_CLOSURE
            )
