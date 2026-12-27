"""The browser links a user is handed: the live view, its handoff decision, recaps and step frames.

Under /api/v1/browser like every client-facing route, the one prefix the deployed
proxies forward (with WebSocket upgrades). The browser host is never exposed
directly; each route authenticates itself with the capability in its own URL.

WS /live/{id} proxies frames and input between a viewer (the chat card, or the
web app's full-page live view a bot link opens), dialled on the API's own
origin, and the host's WS /live/{id}; POST /live/{code}/decision answers the
handoff a bot link was sent for, and POST /live/{code}/reopen asks for a new
link once that one lapsed. A socket is opened by one of two authorities:
a bot link's short code, or a session id with the ?t= takeover token the web
card fetched. Ownership is re-checked against the Redis registry each time, and
a connection ends with its authority: a code's handoff settling, or a token's
lifetime.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from functools import partial
from typing import Annotated

from fastapi import APIRouter, Header, HTTPException, Query, WebSocket, status
from fastapi.responses import Response
from jwt import PyJWTError
import websockets

from app.api.v1.browser_sign_in import settle_phone_sign_in
from app.browser_host.pumps import is_closed, pump_until_first_close
from app.constants.browser import (
    BROWSER_HANDOFF_GONE_DETAIL,
    BROWSER_LIVE_VIEW_NOT_WAITING_DETAIL,
    BROWSER_PHONE_HEADER,
    BROWSER_PHONE_SECRET_MIN_CHARS,
    LiveViewCloseCode,
)
from app.constants.log_tags import LogTag
from app.schemas.browser import (
    BrowserReplayResponse,
    HandoffDecisionRequest,
    HandoffDecisionResponse,
    LinkSignInResponse,
    SignInPageResponse,
    SiteLoginRequest,
)
from app.services.browser import registry
from app.services.browser.handoff_buttons import (
    decide_handoff_by_button,
    reopen_by_button,
    step_still_waiting,
)
from app.services.browser.live_code import live_code_ended, resolve_live_code
from app.services.browser.phone_check import hold_login, is_known_phone
from app.services.browser.replay import resolve_replay_code
from app.services.browser.shot_store import SHOT_SUFFIX, read_step_screenshot
from app.services.browser.site_login import waiting_sign_in
from app.services.browser.takeover_token import (
    takeover_token_ttl_seconds,
    verify_takeover_token,
)
from shared.py.wide_events import log

router = APIRouter(prefix="/browser", tags=["Browser"])

#: What ends a live-view connection besides either side closing: its authority running out.
#: Returns the code the viewer is closed with.
_ConnectionEnd = Callable[[], Awaitable[int]]


@dataclass(frozen=True, slots=True)
class _Target:
    """The session a viewer may watch and drive, its host stream, and what ends the connection."""

    session_id: str
    live_ws: str | None
    ends: _ConnectionEnd


@dataclass(frozen=True, slots=True)
class _Denied:
    """Why a viewer was turned away, and the close code that tells its page what to do next."""

    reason: str
    close_code: int = status.WS_1008_POLICY_VIOLATION


async def _authorize(code: str, token: str | None) -> _Target | _Denied:
    """Resolve what opens a live view: a bot link's code, or a session id with a takeover token.

    Either way the session must still be registered to the user it names.
    """
    if token is None:
        record = await resolve_live_code(code)
        if record is None:
            return await _link_closed(code, "Live view not found or expired")
        session_id, user_id = record.session_id, record.user_id
        ends: _ConnectionEnd = partial(_until_link_ends, code)
    else:
        try:
            claims = verify_takeover_token(token)
        except PyJWTError:
            return _Denied("Invalid or expired link")
        if claims.session_id != code:
            return _Denied("Link does not match this session")
        session_id, user_id = code, claims.user_id
        # A lapsed token is a drop: the web card redials with the one it renews.
        ends = partial(
            asyncio.sleep,
            max(takeover_token_ttl_seconds(claims), 0.0),
            status.WS_1000_NORMAL_CLOSURE,
        )
    entry = await registry.get_session_entry(session_id)
    if entry is None or entry.owner != user_id:
        reason = "Not authorized for this session"
        if token is None:
            return await _link_closed(code, reason)
        # The user's own token for a session that is over: no renewed one would open it either.
        return _Denied(reason) if entry else _Denied(reason, LiveViewCloseCode.SESSION_GONE)
    return _Target(session_id=session_id, live_ws=entry.live_ws, ends=ends)


async def _link_closed(code: str, reason: str) -> _Denied:
    """Turn away a bot link that opens nothing, saying whether its step still waits on the user."""
    return _Denied(reason, await _spent_link_code(code))


async def _until_link_ends(code: str) -> LiveViewCloseCode:
    """Wait for a bot link to be revoked or lapse, then say which its page is to show."""
    await live_code_ended(code)
    return await _spent_link_code(code)


async def _spent_link_code(code: str) -> LiveViewCloseCode:
    """Return the close code for a bot link that opens nothing: its step still waits on the user, or is over."""
    waiting = await step_still_waiting(code)
    return LiveViewCloseCode.SESSION_GONE if waiting is None else LiveViewCloseCode.LINK_LAPSED


@router.get(f"/shots/{{code}}/{{index}}{SHOT_SUFFIX}", response_class=Response)
async def step_screenshot(code: str, index: int) -> Response:
    """One step frame of a run, for deployments with no object store.

    Same capability model as the recap page it feeds: the code is the secret, so
    a frame cannot be reached by guessing a session id, and it expires with the
    code.
    """
    log.set(browser={"operation": "step_screenshot"})
    frame = await read_step_screenshot(code, index)
    if frame is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Screenshot not found or expired"
        )
    return Response(content=frame, media_type="image/jpeg")


@router.get("/replays/{code}")
async def replay_frames(code: str) -> BrowserReplayResponse:
    """The frames the web app's recap page plays for a finished session: its code is the capability."""
    log.set(browser={"operation": "replay_frames"})
    record = await resolve_replay_code(code)
    if record is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Recap not found or expired"
        )
    log.set(browser={"session_id": record.session_id})
    log.info(f"{LogTag.BROWSER} browser replay frames served")
    return BrowserReplayResponse(frames=record.frames)


@router.post("/live/{code}/decision")
async def decide_live_view_handoff(
    code: str, payload: HandoffDecisionRequest
) -> HandoffDecisionResponse:
    """Done or Stop from the bot user's live-view page: the code that opened the page is the authority.

    The same decision a chat reply or the web card's buttons make, for the
    handoff this link was sent for.
    """
    log.set(browser={"operation": "live_view_decision", "decision": payload.decision.value})
    record = await resolve_live_code(code)
    if record is None or record.handoff_id is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=BROWSER_LIVE_VIEW_NOT_WAITING_DETAIL
        )
    log.set(user={"id": record.user_id}, browser={"handoff_id": record.handoff_id})
    resolved = await decide_handoff_by_button(
        record.handoff_id, payload.decision, record.user_id, payload.message
    )
    if resolved is None:
        raise HTTPException(status_code=status.HTTP_410_GONE, detail=BROWSER_HANDOFF_GONE_DETAIL)
    log.set(browser={"handoff_status": resolved.value})
    return HandoffDecisionResponse(handoff_id=record.handoff_id, status=resolved)


@router.get("/live/{code}/sign-in")
async def read_link_sign_in(code: str) -> SignInPageResponse:
    """The page a texted link's sign-in is made on, for a phone that opens the real site; 404 when it is for none."""
    log.set(browser={"operation": "link_sign_in_page"})
    record = await resolve_live_code(code)
    page = await waiting_sign_in(record.handoff_id) if record and record.handoff_id else None
    if page is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=BROWSER_LIVE_VIEW_NOT_WAITING_DETAIL
        )
    return page


@router.post("/live/{code}/login")
async def finish_link_sign_in(
    code: str,
    payload: SiteLoginRequest,
    phone: Annotated[
        str, Header(alias=BROWSER_PHONE_HEADER, min_length=BROWSER_PHONE_SECRET_MIN_CHARS)
    ],
) -> LinkSignInResponse:
    """Sign the waiting browser in with a login made on the phone from a texted link.

    The code says whose browser it is, never whose phone: a phone its owner has not proved
    theirs is given a number to send GAIA from their own chat, and the login waits for it."""
    log.set(browser={"operation": "link_sign_in"})
    record = await resolve_live_code(code)
    if record is None or record.handoff_id is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=BROWSER_LIVE_VIEW_NOT_WAITING_DETAIL
        )
    log.set(user={"id": record.user_id}, browser={"handoff_id": record.handoff_id})
    if not await is_known_phone(record.user_id, phone):
        number = await hold_login(record.handoff_id, record.user_id, phone, payload)
        log.audit(
            "held a sign-in until its phone is proved the user's",
            actor=record.user_id,
            handoff_id=record.handoff_id,
        )
        return LinkSignInResponse(confirm_number=number)
    settled = await settle_phone_sign_in(record.handoff_id, record.user_id, payload)
    log.audit(
        "signed GAIA's browser in from the phone",
        actor=record.user_id,
        handoff_id=record.handoff_id,
    )
    return LinkSignInResponse(status=settled.status)


@router.post("/live/{code}/reopen", status_code=status.HTTP_204_NO_CONTENT)
async def reopen_lapsed_live_view(code: str) -> None:
    """Ask GAIA for a new link to the step a lapsed one was sent for; it goes to the user's own chat."""
    log.set(browser={"operation": "live_view_reopen"})
    lapsed = await reopen_by_button(code)
    if lapsed is None:
        raise HTTPException(status_code=status.HTTP_410_GONE, detail=BROWSER_HANDOFF_GONE_DETAIL)
    log.set(user={"id": lapsed.user_id}, browser={"handoff_id": lapsed.handoff_id})


@router.websocket("/live/{code}")
async def live_view_ws(
    websocket: WebSocket,
    code: str,
    t: Annotated[str | None, Query()] = None,
) -> None:
    """Proxy the live view: host frames out to the viewer, its mouse/key input back to the host.

    The connection ends with whichever authority opened it.
    """
    log.set(browser={"operation": "live_view_ws"})
    target = await _authorize(code, t)
    if isinstance(target, _Denied):
        log.warning(f"{LogTag.BROWSER} browser live view refused", reason=target.reason)
        await _refuse(websocket, target.close_code)
        return
    log.set(browser={"session_id": target.session_id})
    if not target.live_ws:
        log.warning(
            f"{LogTag.BROWSER} browser live view has no host stream", reason="no_host_stream"
        )
        await _refuse(websocket, LiveViewCloseCode.SESSION_GONE)
        return

    await websocket.accept()
    log.info(f"{LogTag.BROWSER} browser live view proxy opened")
    await _proxy_live_view(websocket, target.live_ws, target.ends)


async def _refuse(websocket: WebSocket, close_code: int) -> None:
    """Turn a viewer away, in a way its page can read when the code tells it what to do next."""
    if close_code != status.WS_1008_POLICY_VIOLATION:
        # A socket refused before it opens reaches the page as a bare HTTP 403, its code lost.
        await websocket.accept()
    await websocket.close(code=close_code)


async def _proxy_live_view(client_ws: WebSocket, host_ws_url: str, ends: _ConnectionEnd) -> None:
    """Bridge the viewer's WebSocket to the host's live-view WebSocket both ways, until either closes or ends returns."""
    close_code: int = status.WS_1000_NORMAL_CLOSURE

    async def _authority_ended() -> None:
        nonlocal close_code
        close_code = await ends()

    try:
        async with websockets.connect(host_ws_url, max_size=None) as host_ws:
            await pump_until_first_close(
                _pump_host_to_client(host_ws, client_ws),
                _pump_client_to_host(client_ws, host_ws),
                _authority_ended(),
                sockets=(client_ws,),
            )
            if host_ws.close_code == LiveViewCloseCode.SESSION_GONE:
                close_code = LiveViewCloseCode.SESSION_GONE
    except (OSError, websockets.exceptions.WebSocketException) as exc:
        log.warning(
            f"{LogTag.BROWSER} browser live view host unreachable", error_type=type(exc).__name__
        )
    finally:
        if not is_closed(client_ws):
            await client_ws.close(code=close_code)
    log.info(f"{LogTag.BROWSER} browser live view proxy closed")


async def _pump_host_to_client(host_ws: websockets.ClientConnection, client_ws: WebSocket) -> None:
    async for message in host_ws:
        if isinstance(message, bytes):
            await client_ws.send_bytes(message)
        else:
            await client_ws.send_text(message)


async def _pump_client_to_host(client_ws: WebSocket, host_ws: websockets.ClientConnection) -> None:
    while True:
        message = await client_ws.receive_text()
        await host_ws.send(message)
