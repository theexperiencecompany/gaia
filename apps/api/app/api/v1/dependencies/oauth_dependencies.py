from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Header, HTTPException, Request, WebSocket, status
from fastapi.exceptions import WebSocketException

from app.config.settings import settings
from app.constants.auth import DEV_USER_MISSING_HINT, WOS_SESSION_COOKIE
from app.constants.error_codes import (
    ACCOUNT_BEING_DELETED,
    NOT_AUTHENTICATED,
    SESSION_CHECK_UNAVAILABLE,
)
from app.constants.log_tags import LogTag
from app.models.user_models import AuthenticatedUser
from app.services.user_timezone import set_user_timezone
from app.utils.auth_utils import (
    authenticate_workos_session,
    build_user_context,
    carries_internal_token,
    resolve_dev_bypass_user,
)
from app.utils.errors import AppError
from app.utils.local_auth_utils import (
    LOCAL_SESSION_COOKIE,
    LocalSessionFailure,
    authenticate_local_session,
)
from app.utils.timezone import TimezoneSource, resolve_home_timezone
from shared.py.wide_events import log, spawn_logged_task


async def _backfill_user_timezone(user_id: str, tz: str) -> None:
    """Fire-and-forget write-through of the browser-reported timezone."""
    try:
        await set_user_timezone(user_id, tz)
        log.info(
            f"{LogTag.OAUTH} Backfilled user.timezone from x-timezone header",
            user_id=user_id,
            timezone=tz,
        )
    except Exception as e:
        log.warning(
            f"{LogTag.OAUTH} Failed to backfill user.timezone",
            user_id=user_id,
            timezone=tz,
            error_type=type(e).__name__,
            error=str(e),
        )


def _not_authenticated(request: Request) -> HTTPException | AppError:
    """Build the refusal an anonymous request gets from any route that needs a caller.

    A 401, or a 503 when its session could not be checked: a client drops the session on a 401.
    """
    if getattr(request.state, "session_check_unavailable", False):
        return AppError(
            message="Your session could not be checked right now",
            fix="Try again in a moment",
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            code=SESSION_CHECK_UNAVAILABLE,
        )
    log.info(f"{LogTag.OAUTH} No authenticated user found in request state")
    return HTTPException(
        status_code=401,
        detail={
            "code": NOT_AUTHENTICATED,
            "message": "Authentication required",
        },
    )


# NOSONAR justification: FastAPI dispatches a `def` dependency to a threadpool and
# an `async def` one on the event loop. This reads request.state and nothing else,
# so `async def` is deliberately the cheaper of the two — and it runs on every
# authenticated request. Dropping `async` would add a threadpool hop per request.
async def get_account_holder(request: Request) -> AuthenticatedUser:  # NOSONAR python:S7503
    """Return whoever is signed in, even to an account being deleted; else refuse the request.

    Only for what a locked account keeps: seeing that it is locked, restoring it and signing out.
    """
    user = _session_user(request)
    if user is None:
        raise _not_authenticated(request)
    return user


# NOSONAR justification: same as get_account_holder — reads request.state only.
async def get_current_user(  # NOSONAR python:S7503
    user: AuthenticatedUser = Depends(get_account_holder),
) -> AuthenticatedUser:
    """Return the authenticated user, else 401; 403 while their account is being deleted."""
    if user.deletion is not None:
        raise AppError(
            message="This account is being deleted",
            fix="Restore it to use GAIA again",
            status_code=status.HTTP_403_FORBIDDEN,
            code=ACCOUNT_BEING_DELETED,
        )
    return user


# NOSONAR justification: same as get_account_holder — reads request.state only.
async def get_optional_user(request: Request) -> AuthenticatedUser | None:  # NOSONAR python:S7503
    """Return the session user, or None for a public route's visitor: no session, or an account being deleted."""
    user = _session_user(request)
    return None if user is None or user.deletion is not None else user


def _session_user(request: Request) -> AuthenticatedUser | None:
    """Return the user the auth middleware put on the request, or None when it carries no session.

    Raises:
        HTTPException: When the request is marked authenticated but carries no user.
    """
    if not getattr(request.state, "authenticated", False):
        return None
    # request.state is Starlette's untyped bag; the auth middlewares only ever
    # put an AuthenticatedUser there when authenticated=True, and this is the
    # one place that fact is checked rather than assumed.
    user = request.state.user
    if not isinstance(user, AuthenticatedUser):
        log.error(f"{LogTag.OAUTH} User marked as authenticated but no user data found")
        raise HTTPException(
            status_code=401,
            detail={
                "code": NOT_AUTHENTICATED,
                "message": "User data missing",
            },
        )

    log.set(
        auth={
            "user_id": user.user_id,
            "email": user.email,
            "method": user.auth_provider or "workos",
            "is_agent_token": user.impersonated,
        }
    )
    return user


# NOSONAR justification: same as get_current_user above — a FastAPI dependency that
# only unwraps one field stays on the event loop rather than paying a threadpool hop.
async def get_user_id(  # NOSONAR python:S7503
    user: AuthenticatedUser = Depends(get_current_user),
) -> str:
    """Extract user_id from authenticated user or raise 400."""
    if not user.user_id:
        raise HTTPException(status_code=400, detail="User ID not found")
    return user.user_id


@dataclass(frozen=True, slots=True)
class UserCaller:
    """A request made by a signed-in user."""

    user_id: str


@dataclass(frozen=True, slots=True)
class InternalWebServerCaller:
    """A request made by GAIA's own web server, presenting INTERNAL_API_TOKEN, for no user."""


Caller = UserCaller | InternalWebServerCaller


# NOSONAR justification: same as get_current_user above — reads request state only.
async def get_user_or_internal_caller(  # NOSONAR python:S7503
    request: Request,
    user: AuthenticatedUser | None = Depends(get_optional_user),
) -> Caller:
    """Identify the caller as a signed-in user or GAIA's web server; anything else is a 401."""
    if user is not None:
        if not user.user_id:
            raise HTTPException(status_code=400, detail="User ID not found")
        return UserCaller(user.user_id)
    if carries_internal_token(request):
        return InternalWebServerCaller()
    raise _not_authenticated(request)


def _ws_unauthenticated(reason: str) -> WebSocketException:
    """Reject the dial with a policy-violation close, so no unauthenticated socket opens."""
    log.set(disconnect_reason="auth_failure")
    return WebSocketException(code=status.WS_1008_POLICY_VIOLATION, reason=reason)


def _require_ws_user_id(user: AuthenticatedUser) -> AuthenticatedUser:
    """Guarantee the caller gets a user it can key on and whose account is open, or no socket at all."""
    if not user.user_id:
        log.warning(f"{LogTag.OAUTH} WebSocket user context carries no user_id")
        raise _ws_unauthenticated("authenticated user has no id")
    if user.deletion is not None:
        raise _ws_unauthenticated("account is being deleted")
    return user


def _ws_token(websocket: WebSocket, cookie_name: str) -> str | None:
    """Session token from cookie, else the Sec-WebSocket-Protocol bearer fallback.

    Mobile clients cannot send cookies, so the token also rides the protocol
    header as "Bearer, <token>". Both WS branches read it the same way.
    """
    token = websocket.cookies.get(cookie_name)
    if token:
        return token
    protocol_header = websocket.headers.get(
        "sec-websocket-protocol",
        "",  # pragma: no mutate — any default without the Bearer prefix reads the same
    )
    if protocol_header.startswith("Bearer, "):
        return protocol_header[8:]
    return None


_WS_LOCAL_SESSION_REASONS: dict[LocalSessionFailure, str] = {
    LocalSessionFailure.INVALID_OR_EXPIRED: "local session token rejected",
    LocalSessionFailure.UNKNOWN_USER: "local session user not found",
    LocalSessionFailure.UNAVAILABLE: "local session check unavailable",
}


async def _local_ws_user(websocket: WebSocket) -> AuthenticatedUser:
    """Authenticate a WS connection against the local session store.

    Same session JWT and resolver the HTTP middleware uses; WebSockets never
    pass through that middleware, so they call the resolver themselves.
    """
    token = _ws_token(websocket, LOCAL_SESSION_COOKIE)
    if not token:
        log.info(f"{LogTag.OAUTH} No local session cookie or protocol token in WebSocket request")
        raise _ws_unauthenticated("no local session cookie or protocol token")

    session = await authenticate_local_session(token)
    if isinstance(session, LocalSessionFailure):
        log.warning(
            f"{LogTag.OAUTH} WebSocket local-session authentication failed",
            auth_failure=session,
        )
        raise _ws_unauthenticated(_WS_LOCAL_SESSION_REASONS[session])
    return _require_ws_user_id(session)


async def get_current_user_ws(websocket: WebSocket) -> AuthenticatedUser:
    """Authenticate a WebSocket connection from its cookie or Bearer subprotocol.

    Mobile clients cannot send cookies, so the token also rides the
    Sec-WebSocket-Protocol header as "Bearer, <token>". Every auth failure
    raises WebSocketException instead of returning an empty user.
    """
    # WebSockets skip WorkOSAuthMiddleware (HTTP only), so the dev bypass —
    # including X-Dev-User impersonation — is mirrored here. get_settings()
    # hard-fails if this is set in production.
    if settings.deployment.dev_tools and settings.DEV_AUTH_BYPASS_EMAIL:
        target_email, user_data = await resolve_dev_bypass_user(websocket)
        if user_data is not None:
            return _require_ws_user_id(
                build_user_context(user_data, auth_provider="workos", dev_bypass=True)
            )
        log.error(
            f"{LogTag.OAUTH} Dev bypass target has no user",
            target_email=target_email,
            fix=DEV_USER_MISSING_HINT,
        )
        raise _ws_unauthenticated("dev bypass target has no user")

    if settings.deployment.local_auth:
        return await _local_ws_user(websocket)

    wos_session = _ws_token(websocket, WOS_SESSION_COOKIE)
    if not wos_session:
        log.info(f"{LogTag.OAUTH} No session cookie or protocol token in WebSocket request")
        raise _ws_unauthenticated("no session cookie or protocol token")

    # Use shared authentication logic
    user_info, _ = await authenticate_workos_session(session_token=wos_session)

    if user_info is None:
        log.warning(f"{LogTag.OAUTH} WebSocket authentication failed")
        raise _ws_unauthenticated("session token rejected")

    return _require_ws_user_id(user_info)


async def get_user_timezone_from_preferences(
    user: AuthenticatedUser = Depends(get_account_holder),
    x_timezone: str = Header(
        default="", alias="x-timezone", description="Browser timezone fallback"
    ),
) -> str:
    """Resolve the user's home timezone, healing a stale/junk stored "UTC".

    A real non-UTC stored timezone wins; otherwise a valid x-timezone header
    heals it (so header-less background paths converge on the real zone);
    UTC is the last resort. Emits timezone_source on the wide event.
    """
    user_id = user.user_id

    try:
        resolved = resolve_home_timezone(user.timezone, x_timezone)
        log.set(timezone_source=resolved.source.value, user_timezone=resolved.timezone.value)

        if resolved.source is TimezoneSource.X_TIMEZONE_HEADER:
            log.warning(
                f"{LogTag.OAUTH} Healing user.timezone from x-timezone header",
                user_id=user_id,
                stored_timezone=(user.timezone or "").strip() or None,
                header_timezone=resolved.timezone.value,
            )
        elif resolved.source is TimezoneSource.FALLBACK_UTC and not (user.timezone or "").strip():
            log.warning(
                f"{LogTag.OAUTH} user.timezone missing and no valid x-timezone header; falling back to UTC",
                user_id=user_id,
                header_value=(x_timezone or "").strip() or None,
            )

        if resolved.should_heal and user_id:
            spawn_logged_task(
                "timezone_backfill",
                _backfill_user_timezone(user_id, resolved.timezone.value),
                user={"id": user_id},
                timezone=resolved.timezone.value,
            )

        return resolved.timezone.value

    except Exception as e:
        log.warning(
            f"{LogTag.OAUTH} Error resolving user timezone",
            user_id=user_id,
            error_type=type(e).__name__,
            error=str(e),
        )
        log.set(timezone_source=TimezoneSource.FALLBACK_UTC.value, user_timezone="UTC")
        return "UTC"


@dataclass(frozen=True)
class ArrivingBrowser:
    """The browser a provider sent back: who is signed in to GAIA there, and the cookies it carries."""

    user: AuthenticatedUser | None
    cookies: dict[str, str]


def arriving_browser(
    request: Request, user: Annotated[AuthenticatedUser | None, Depends(get_optional_user)]
) -> ArrivingBrowser:
    """Read who and what came back with a provider's callback."""
    return ArrivingBrowser(user=user, cookies=request.cookies)
