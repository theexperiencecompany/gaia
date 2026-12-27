import hashlib
import hmac
import json
import secrets
from typing import Annotated
from urllib.parse import quote, quote_plus, urlencode, urlsplit

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, Response
from fastapi.responses import RedirectResponse
import httpx
from workos.types.user_management.screen_hint import ScreenHintType
from workos.types.user_management.user_management_provider_type import UserManagementProviderType

from app.api.v1.dependencies.oauth_dependencies import ArrivingBrowser, arriving_browser
from app.config.settings import settings
from app.config.workos import get_workos_client
from app.constants.auth import (
    DESKTOP_DEEP_LINK,
    DESKTOP_NONCE_MAX_LENGTH,
    LOGIN_NONCE_COOKIE,
    LOGIN_NONCE_COOKIE_PATH,
    MOBILE_CONNECT_RETURN_PATH,
    MOBILE_DEEP_LINK,
    OAUTH_FLOW_DESKTOP,
    OAUTH_FLOW_MOBILE,
    OAUTH_FLOW_WEB,
    WOS_SESSION_COOKIE,
    WOS_SESSION_MAX_AGE_SECONDS,
    LoginProvider,
    MobileLoginProvider,
)
from app.constants.cache import LOGIN_STATE_TTL, MOBILE_REDIRECT_TTL
from app.constants.integrations import ACCOUNT_OUTCOME_PARAM
from app.constants.log_tags import LogTag
from app.db.redis import redis_cache
from app.helpers.mcp_helpers import get_api_base_url, get_mcp_oauth_redirect_uri
from app.models.oauth_models import (
    MobileLoginUrlResponse,
    OAuthClientMetadataResponse,
    OAuthStateData,
)
from app.schemas.errors import error_responses
from app.services.oauth.composio_callback import ConnectionCompleted, ConnectionRejected
from app.services.oauth.connect_finish import (
    HandedBack,
    finish_composio,
    hand_back,
    starter_may_finish,
)
from app.services.oauth.metrics import OAuthCallbackOutcome, OAuthFlow, observe_oauth_callback
from app.services.oauth.oauth_service import store_user_info
from app.services.oauth.oauth_state_service import (
    connect_return_url,
    is_safe_redirect_path,
    validate_and_consume_oauth_state,
)
from app.utils.auth_utils import session_cookie_secure, set_session_cookie
from app.utils.configured import configured
from app.utils.mcp_oauth_utils import get_client_metadata_document_url
from shared.py.wide_events import OAuthContext, log

LOGIN_SUCCEEDED = "login succeeded"


router = APIRouter()
http_async_client = httpx.AsyncClient()

_LOGIN_STATE_PREFIX = "oauth_login_state"

_WORKOS_MOBILE_PROVIDERS: dict[MobileLoginProvider, UserManagementProviderType] = {
    MobileLoginProvider.APPLE: "AppleOAuth",
    MobileLoginProvider.GOOGLE: "GoogleOAuth",
}

_WORKOS_PROVIDERS: dict[LoginProvider, UserManagementProviderType] = {
    LoginProvider.AUTHKIT: "authkit",
    LoginProvider.GOOGLE: "GoogleOAuth",
}


def _login_state_key(flow: str, state: str) -> str:
    return f"{_LOGIN_STATE_PREFIX}:{flow}:{state}"


async def _store_login_state(flow: str, state: str, return_url: str = "") -> None:
    await redis_cache.client.setex(_login_state_key(flow, state), LOGIN_STATE_TTL, return_url)


async def _consume_login_state(flow: str, state: str | None) -> str | None:
    """Return the stored value (possibly empty) once, or None for an invalid/replayed state."""
    if not state:
        return None
    value = await redis_cache.client.getdel(_login_state_key(flow, state))
    return value


def _nonce_proof(nonce: str) -> str:
    """The one-way form a login state keeps of the browser nonce."""
    return hashlib.sha256(nonce.encode()).hexdigest()


async def _store_web_login_state(state: str, return_url: str, nonce: str) -> None:
    """Store a web login's return path bound to the nonce in the starter's browser cookie."""
    payload = json.dumps({"return_url": return_url, "nonce_proof": _nonce_proof(nonce)})
    await redis_cache.client.setex(
        _login_state_key(OAUTH_FLOW_WEB, state), LOGIN_STATE_TTL, payload
    )


async def _consume_web_login_state(state: str | None, nonce: str | None) -> tuple[bool, str]:
    """Return (valid, return_url); valid only when the browser presents the nonce that started it."""
    raw = await _consume_login_state(OAUTH_FLOW_WEB, state)
    if raw is None or not nonce:
        return False, ""
    try:
        payload = json.loads(raw)
    except (TypeError, ValueError):
        return False, ""
    if not isinstance(payload, dict):
        return False, ""
    expected = payload.get("nonce_proof")
    return_url = payload.get("return_url", "")
    if not isinstance(expected, str) or not isinstance(return_url, str):
        return False, ""
    if not hmac.compare_digest(expected, _nonce_proof(nonce)):
        return False, ""
    return True, return_url


def _set_login_nonce_cookie(response: Response, request: Request, nonce: str) -> None:
    response.set_cookie(
        key=LOGIN_NONCE_COOKIE,
        value=nonce,
        max_age=LOGIN_STATE_TTL,
        path=LOGIN_NONCE_COOKIE_PATH,
        httponly=True,
        samesite="lax",
        secure=session_cookie_secure(request),
    )


def _clear_login_nonce_cookie(response: Response, request: Request) -> None:
    response.delete_cookie(
        key=LOGIN_NONCE_COOKIE,
        path=LOGIN_NONCE_COOKIE_PATH,
        httponly=True,
        samesite="lax",
        secure=session_cookie_secure(request),
    )


def _validate_mobile_redirect(redirect_uri: str | None) -> str:
    """Only the mobile app's own deep link is an acceptable token handoff target."""
    if not redirect_uri:
        return MOBILE_DEEP_LINK
    parsed = urlsplit(redirect_uri)
    if (
        parsed.scheme != "gaiamobile"
        or parsed.netloc != "auth"
        or parsed.path != "/callback"
        or parsed.query
        or parsed.fragment
    ):
        raise HTTPException(status_code=400, detail="Invalid redirect_uri")
    return MOBILE_DEEP_LINK


@router.get("/client-metadata.json")
# evlog-map-disable-next-line audit -- public spec-mandated discovery document; no actor, no state change
async def get_client_metadata() -> OAuthClientMetadataResponse:
    """
    OAuth Client ID Metadata Document per draft-ietf-oauth-client-id-metadata-document-00.

    Authorization servers fetch this document when encountering a URL-formatted
    client_id. This enables OAuth flows without pre-registration or DCR.

    The document URL is used as the client_id value.
    See: https://datatracker.ietf.org/doc/html/draft-ietf-oauth-client-id-metadata-document-00
    """
    log.set(oauth=OAuthContext(operation="client_metadata"))
    base_url = get_api_base_url()

    return OAuthClientMetadataResponse(
        # MUST match this document's URL exactly per spec Section 4.1
        client_id=get_client_metadata_document_url(base_url),
        client_name="GAIA",
        # some servers (Manicule) reject a client_uri off the client_id's origin
        client_uri=base_url,
        logo_uri=f"{base_url}/static/logo.png",
        redirect_uris=[get_mcp_oauth_redirect_uri()],
        grant_types=["authorization_code", "refresh_token"],
        response_types=["code"],
    )


@router.get(
    "/login/workos",
    response_class=RedirectResponse,
    responses=error_responses({400: "Invalid return_url"}),
)
# evlog-map-disable-next-line audit -- pre-auth redirect; the auth event is audited at the callback
async def login_workos(
    request: Request,
    return_url: str | None = None,
    screen_hint: ScreenHintType | None = None,
    provider: LoginProvider = LoginProvider.AUTHKIT,
) -> RedirectResponse:
    """
    Start the WorkOS SSO authentication flow.

    Args:
        return_url: Optional URL to redirect to after authentication.
        screen_hint: The AuthKit screen to open on; /signup asks for sign-up.
        provider: Go straight to Google's own page, or show the full login page

    Returns:
        RedirectResponse: Redirects the user to the WorkOS SSO authorization URL
    """
    workos_provider = _WORKOS_PROVIDERS[provider]
    log.set(
        oauth_flow_type=OAUTH_FLOW_WEB,
        oauth=OAuthContext(operation="authorize", provider=workos_provider),
    )
    state = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(32)

    if return_url and not is_safe_redirect_path(return_url):
        raise HTTPException(status_code=400, detail="Invalid return_url")
    # Bind the state to the browser that started this sign-in.
    await _store_web_login_state(state, return_url or "", nonce)

    authorization_url = get_workos_client().user_management.get_authorization_url(
        provider=workos_provider,
        redirect_uri=settings.WORKOS_REDIRECT_URI,
        state=state,
        screen_hint=screen_hint,
    )

    response = RedirectResponse(url=authorization_url)
    _set_login_nonce_cookie(response, request, nonce)
    return response


async def _store_mobile_redirect(state: str, redirect_uri: str) -> None:
    """Store mobile redirect URI in Redis with TTL."""
    await redis_cache.client.setex(f"mobile_redirect:{state}", MOBILE_REDIRECT_TTL, redirect_uri)


async def _get_and_delete_mobile_redirect(state: str) -> str | None:
    """Atomically consume the mobile redirect URI stored for a login state."""
    uri = await redis_cache.client.getdel(f"mobile_redirect:{state}")
    # RedisCache.client is constructed with decode_responses=True, so this is a str (or None).
    return uri


@router.get("/login/workos/mobile", responses=error_responses({400: "Invalid redirect_uri"}))
# evlog-map-disable-next-line audit -- pre-auth redirect; the auth event is audited at the callback
async def login_workos_mobile(redirect_uri: str | None = None) -> MobileLoginUrlResponse:
    """
    Start WorkOS SSO flow for mobile apps (Expo).

    Args:
        redirect_uri: The deep link URI to redirect back to (from Linking.createURL)
    """
    # Generate a unique state to track this auth flow
    state = secrets.token_urlsafe(32)

    mobile_callback = _validate_mobile_redirect(redirect_uri)
    await _store_mobile_redirect(state, mobile_callback)

    log.set(
        oauth_flow_type=OAUTH_FLOW_MOBILE,
        oauth=OAuthContext(operation="authorize", provider="authkit"),
    )
    log.info(
        f"{LogTag.OAUTH} Mobile OAuth started",
        redirect_uri=mobile_callback,
        state_prefix=state[:8],
    )

    authorization_url = get_workos_client().user_management.get_authorization_url(
        provider="authkit",
        redirect_uri=settings.WORKOS_MOBILE_REDIRECT_URI,
        state=state,
    )
    return MobileLoginUrlResponse(url=authorization_url)


@router.get("/login/{provider}/mobile", responses=error_responses({400: "Invalid redirect_uri"}))
# evlog-map-disable-next-line audit -- pre-auth redirect; the auth event is audited at the callback
async def login_provider_mobile(
    provider: MobileLoginProvider, redirect_uri: str | None = None
) -> MobileLoginUrlResponse:
    """
    Start Apple or Google sign-in for the mobile app, straight on the provider's own page.

    Args:
        redirect_uri: The deep link URI to redirect back to (from Linking.createURL)
    """
    state = secrets.token_urlsafe(32)
    mobile_callback = _validate_mobile_redirect(redirect_uri)
    await _store_mobile_redirect(state, mobile_callback)

    workos_provider = _WORKOS_MOBILE_PROVIDERS[provider]
    log.set(
        oauth_flow_type=OAUTH_FLOW_MOBILE,
        oauth=OAuthContext(operation="authorize", provider=workos_provider),
    )
    log.info(
        f"{LogTag.OAUTH} Mobile provider sign-in started",
        redirect_uri=mobile_callback,
        state_prefix=state[:8],
    )

    authorization_url = get_workos_client().user_management.get_authorization_url(
        provider=workos_provider,
        redirect_uri=settings.WORKOS_MOBILE_REDIRECT_URI,
        state=state,
    )
    return MobileLoginUrlResponse(url=authorization_url)


@router.get("/workos/mobile/callback", response_class=RedirectResponse)
async def workos_mobile_callback(
    code: str | None = None,
    state: str | None = None,
) -> RedirectResponse:
    """
    Handle WorkOS SSO callback for mobile (Expo) apps.
    Returns a deep link redirect to the mobile app with the auth token.
    """
    stored_redirect = await _get_and_delete_mobile_redirect(state) if state else None
    mobile_redirect = MOBILE_DEEP_LINK
    if stored_redirect:
        try:
            mobile_redirect = _validate_mobile_redirect(stored_redirect)
        except HTTPException as e:
            log.warning(
                f"{LogTag.OAUTH} Rejected stored mobile redirect URI",
                error_type=type(e).__name__,
                error=str(e),
            )
            stored_redirect = None

    log.set(
        oauth_flow_type=OAUTH_FLOW_MOBILE,
        oauth=OAuthContext(operation="callback", provider="authkit"),
    )
    log.info(f"{LogTag.OAUTH} Mobile OAuth callback")

    try:
        if not code:
            log.warning(
                f"{LogTag.OAUTH} No authorization code received from WorkOS (mobile)",
                failure_reason="missing_code",
            )
            observe_oauth_callback(OAuthFlow.LOGIN, OAuthCallbackOutcome.FAILED)
            return RedirectResponse(url=f"{mobile_redirect}?error=missing_code")

        if stored_redirect is None:
            log.warning(
                f"{LogTag.OAUTH} Invalid or expired mobile OAuth state",
                failure_reason="invalid_state",
            )
            observe_oauth_callback(OAuthFlow.LOGIN, OAuthCallbackOutcome.FAILED)
            return RedirectResponse(url=f"{MOBILE_DEEP_LINK}?error=invalid_state")

        auth_response = get_workos_client().user_management.authenticate_with_code(
            code=code,
            session={
                "seal_session": True,
                "cookie_password": configured(
                    settings.WORKOS_COOKIE_PASSWORD, "WORKOS_COOKIE_PASSWORD"
                ),
            },
        )

        # Extract user information
        email = auth_response.user.email
        first = auth_response.user.first_name or ""
        last = auth_response.user.last_name or ""
        name = f"{first} {last}".strip()
        picture_url = auth_response.user.profile_picture_url

        # Store user info in DB
        user_id, is_new_user = await store_user_info(
            name, email, picture_url, auth_method=auth_response.authentication_method
        )
        log.set(user_id=str(user_id), is_new_user=is_new_user)
        log.audit(
            LOGIN_SUCCEEDED,
            actor=str(user_id),
            flow="mobile",
            provider="authkit",
            is_new_user=is_new_user,
        )

        token = auth_response.sealed_session or auth_response.access_token
        observe_oauth_callback(OAuthFlow.LOGIN, OAuthCallbackOutcome.OK)
        return RedirectResponse(url=f"{mobile_redirect}?token={quote(token, safe='')}")

    except HTTPException as e:
        log.error(
            f"{LogTag.OAUTH} HTTP error during WorkOS mobile auth",
            error_type=type(e).__name__,
            error=str(e.detail),
            status_code=e.status_code,
        )
        observe_oauth_callback(OAuthFlow.LOGIN, OAuthCallbackOutcome.FAILED)
        return RedirectResponse(url=f"{mobile_redirect}?error={quote_plus(str(e.detail))}")

    except Exception as e:
        log.error(
            f"{LogTag.OAUTH} Unexpected error during WorkOS mobile callback",
            error_type=type(e).__name__,
            error=str(e),
        )
        observe_oauth_callback(OAuthFlow.LOGIN, OAuthCallbackOutcome.FAILED)
        return RedirectResponse(url=f"{settings.WORKOS_MOBILE_REDIRECT_URI}?error=server_error")


@router.get("/login/workos/desktop", response_class=RedirectResponse)
# evlog-map-disable-next-line audit -- pre-auth redirect; the auth event is audited at the callback
async def login_workos_desktop(
    # FastAPI reads the default from the route's own signature and always passes nonce.
    nonce: Annotated[str, Query(max_length=DESKTOP_NONCE_MAX_LENGTH)] = "",  # pragma: no mutate
    provider: LoginProvider = LoginProvider.AUTHKIT,
) -> RedirectResponse:
    """
    Start the WorkOS SSO authentication flow for desktop app.
    Uses gaia:// protocol for callback redirect.

    Args:
        nonce: Handed back beside the token, so the app takes only a sign-in it started
        provider: Go straight to Google's own page, or show the full login page

    Returns:
        RedirectResponse: Redirects the user to the WorkOS SSO authorization URL
    """
    workos_provider = _WORKOS_PROVIDERS[provider]
    log.set(
        oauth_flow_type=OAUTH_FLOW_DESKTOP,
        oauth=OAuthContext(operation="authorize", provider=workos_provider),
    )
    state = secrets.token_urlsafe(32)
    await _store_login_state(OAUTH_FLOW_DESKTOP, state, nonce)
    authorization_url = get_workos_client().user_management.get_authorization_url(
        provider=workos_provider,
        redirect_uri=settings.WORKOS_DESKTOP_REDIRECT_URI,
        state=state,
    )

    return RedirectResponse(url=authorization_url)


@router.get("/workos/desktop/callback", response_class=RedirectResponse)
async def workos_desktop_callback(
    code: str | None = None,
    state: str | None = None,
) -> RedirectResponse:
    """
    Handle the WorkOS SSO callback for desktop app.
    Redirects to gaia:// protocol with auth token.

    Args:
        code: Authorization code from WorkOS

    Returns:
        RedirectResponse to gaia:// deep link with token
    """
    log.set(
        oauth_flow_type=OAUTH_FLOW_DESKTOP,
        oauth=OAuthContext(operation="callback", provider="authkit"),
    )
    try:
        # Validate code parameter
        if not code:
            log.warning(
                f"{LogTag.OAUTH} No authorization code received from WorkOS (desktop)",
                failure_reason="missing_code",
            )
            observe_oauth_callback(OAuthFlow.LOGIN, OAuthCallbackOutcome.FAILED)
            return RedirectResponse(url=f"{DESKTOP_DEEP_LINK}?error=missing_code")

        nonce = await _consume_login_state(OAUTH_FLOW_DESKTOP, state)
        if nonce is None:
            log.warning(
                f"{LogTag.OAUTH} Invalid or expired desktop OAuth state",
                failure_reason="invalid_state",
            )
            observe_oauth_callback(OAuthFlow.LOGIN, OAuthCallbackOutcome.FAILED)
            return RedirectResponse(url=f"{DESKTOP_DEEP_LINK}?error=invalid_state")

        auth_response = get_workos_client().user_management.authenticate_with_code(
            code=code,
            session={
                "seal_session": True,
                "cookie_password": configured(
                    settings.WORKOS_COOKIE_PASSWORD, "WORKOS_COOKIE_PASSWORD"
                ),
            },
        )

        # Extract user information
        email = auth_response.user.email
        first = auth_response.user.first_name or ""
        last = auth_response.user.last_name or ""
        name = f"{first} {last}".strip()
        picture_url = auth_response.user.profile_picture_url

        # Store user info in our database
        user_id, is_new_user = await store_user_info(
            name, email, picture_url, auth_method=auth_response.authentication_method
        )
        log.set(user_id=str(user_id), is_new_user=is_new_user)
        log.audit(
            LOGIN_SUCCEEDED,
            actor=str(user_id),
            flow="desktop",
            provider="authkit",
            is_new_user=is_new_user,
        )

        # Return token via deep link - desktop app will handle storage
        token = auth_response.sealed_session or auth_response.access_token
        observe_oauth_callback(OAuthFlow.LOGIN, OAuthCallbackOutcome.OK)
        answer = {"token": token, "nonce": nonce} if nonce else {"token": token}
        return RedirectResponse(url=f"{DESKTOP_DEEP_LINK}?{urlencode(answer, quote_via=quote)}")

    except HTTPException as e:
        log.error(
            f"{LogTag.OAUTH} HTTP error during WorkOS desktop auth",
            error_type=type(e).__name__,
            error=str(e.detail),
            status_code=e.status_code,
        )
        observe_oauth_callback(OAuthFlow.LOGIN, OAuthCallbackOutcome.FAILED)
        return RedirectResponse(url=f"{DESKTOP_DEEP_LINK}?error={e.detail}")

    except Exception as e:
        log.error(
            f"{LogTag.OAUTH} Unexpected error during WorkOS desktop callback",
            error_type=type(e).__name__,
            error=str(e),
        )
        observe_oauth_callback(OAuthFlow.LOGIN, OAuthCallbackOutcome.FAILED)
        return RedirectResponse(url=f"{DESKTOP_DEEP_LINK}?error=server_error")


@router.get("/workos/callback", response_class=RedirectResponse)
async def workos_callback(
    request: Request,
    code: str | None = None,
    state: str | None = None,
) -> RedirectResponse:
    """
    Handle the WorkOS SSO callback.

    Args:
        code: Authorization code from WorkOS
        state: State token carrying return_url reference

    Returns:
        RedirectResponse to the frontend with auth tokens
    """
    log.set(
        oauth_flow_type=OAUTH_FLOW_WEB,
        oauth=OAuthContext(operation="callback", provider="authkit"),
    )
    try:
        # Validate code parameter
        if not code:
            log.warning(
                f"{LogTag.OAUTH} No authorization code received from WorkOS",
                failure_reason="missing_code",
            )
            observe_oauth_callback(OAuthFlow.LOGIN, OAuthCallbackOutcome.FAILED)
            return RedirectResponse(url=f"{settings.FRONTEND_URL}/login?error=missing_code")

        state_valid, return_url = await _consume_web_login_state(
            state, request.cookies.get(LOGIN_NONCE_COOKIE)
        )
        if not state_valid:
            log.warning(
                f"{LogTag.OAUTH} Invalid or expired OAuth state",
                failure_reason="invalid_state",
            )
            observe_oauth_callback(OAuthFlow.LOGIN, OAuthCallbackOutcome.FAILED)
            refused = RedirectResponse(url=f"{settings.FRONTEND_URL}/login?error=invalid_state")
            _clear_login_nonce_cookie(refused, request)
            return refused

        auth_response = get_workos_client().user_management.authenticate_with_code(
            code=code,
            session={
                "seal_session": True,
                "cookie_password": configured(
                    settings.WORKOS_COOKIE_PASSWORD, "WORKOS_COOKIE_PASSWORD"
                ),
            },
        )

        # Extract user information
        email = auth_response.user.email
        first = auth_response.user.first_name or ""
        last = auth_response.user.last_name or ""
        name = f"{first} {last}".strip()
        picture_url = auth_response.user.profile_picture_url

        # Staff signing in as the user is not the user logging in: no login is counted for them.
        impersonator = auth_response.impersonator
        user_id, is_new_user = await store_user_info(
            name,
            email,
            picture_url,
            auth_method=auth_response.authentication_method,
            external_side_effects=impersonator is None,
        )
        log.set(user_id=str(user_id), is_new_user=is_new_user)
        if impersonator:
            log.audit(
                "impersonation started",
                actor=impersonator.email,
                target_user_id=str(user_id),
                reason=impersonator.reason,
            )
        else:
            log.audit(
                LOGIN_SUCCEEDED,
                actor=str(user_id),
                flow="web",
                provider="authkit",
                is_new_user=is_new_user,
            )

        # Redirect to return_url if provided and safe, otherwise default /redirect
        if return_url and is_safe_redirect_path(return_url):
            destination = f"{settings.FRONTEND_URL}{return_url}"
        else:
            destination = f"{settings.FRONTEND_URL}/redirect"

        response = RedirectResponse(url=destination)

        # Set cookies with appropriate security settings
        set_session_cookie(
            response,
            request,
            name=WOS_SESSION_COOKIE,
            value=auth_response.sealed_session or auth_response.access_token,
            max_age=WOS_SESSION_MAX_AGE_SECONDS,
        )
        _clear_login_nonce_cookie(response, request)

        observe_oauth_callback(OAuthFlow.LOGIN, OAuthCallbackOutcome.OK)
        return response

    except HTTPException as e:
        log.error(
            f"{LogTag.OAUTH} HTTP error during WorkOS",
            error_type=type(e).__name__,
            error=str(e.detail),
            status_code=e.status_code,
        )
        observe_oauth_callback(OAuthFlow.LOGIN, OAuthCallbackOutcome.FAILED)
        return RedirectResponse(url=f"{settings.FRONTEND_URL}/login?error={e.detail}")

    except Exception as e:
        log.error(
            f"{LogTag.OAUTH} Unexpected error during WorkOS callback",
            error_type=type(e).__name__,
            error=str(e),
        )
        observe_oauth_callback(OAuthFlow.LOGIN, OAuthCallbackOutcome.FAILED)
        return RedirectResponse(url=f"{settings.FRONTEND_URL}/login?error=server_error")


def _composio_failure(
    redirect_path: str,
    error: str,
    outcome: OAuthCallbackOutcome = OAuthCallbackOutcome.FAILED,
) -> RedirectResponse:
    observe_oauth_callback(OAuthFlow.INTEGRATION, outcome)
    destination = connect_return_url(settings.FRONTEND_URL, redirect_path)
    return RedirectResponse(url=f"{destination}?oauth_error={error}")


def _broken_path(redirect_path: str) -> str:
    """Return where a broken callback ends: the web's own page for it, but always back in the app on the phone."""
    return redirect_path if redirect_path == MOBILE_CONNECT_RETURN_PATH else "/redirect"


async def _finish_composio_sign_in(
    state: OAuthStateData, browser: ArrivingBrowser, background_tasks: BackgroundTasks
) -> ConnectionCompleted | RedirectResponse:
    """Record a sign-in the provider completed, or answer where a browser that may not finish it goes."""
    redirect_path = state["redirect_path"]
    try:
        if settings.CONNECT_STARTER_CHECK and redirect_path == MOBILE_CONNECT_RETURN_PATH:
            held = HandedBack(
                user_id=state["user_id"],
                integration_id=state["integration_id"],
                grant=state,
            )
            return RedirectResponse(url=await hand_back(held))
        if not await starter_may_finish(state, browser.user, browser.cookies):
            return _composio_failure(redirect_path, "not_started_here")
        outcome = await finish_composio(state, background_tasks)
    except Exception as e:
        log.error(
            f"{LogTag.OAUTH} Unexpected error in Composio callback",
            connected_account_id=state["connected_account_id"],
            error_type=type(e).__name__,
            error=str(e),
            exc_info=True,
        )
        return _composio_failure(_broken_path(redirect_path), "failed")
    if isinstance(outcome, ConnectionRejected):
        if outcome.reason in ("account_not_found", "user_missing"):
            return _composio_failure(_broken_path(redirect_path), "failed")
        return _composio_failure(
            redirect_path,
            "failed" if outcome.reason in ("config_missing", "not_authorized") else outcome.reason,
        )
    return outcome


@router.get("/composio/callback", response_class=RedirectResponse)
async def composio_callback(
    status: str,
    state: str,
    background_tasks: BackgroundTasks,
    browser: Annotated[ArrivingBrowser, Depends(arriving_browser)],
    connected_account_id: Annotated[str | None, Query(alias="connectedAccountId")] = None,
    error: str | None = None,
) -> RedirectResponse:
    """
    Handle Composio OAuth callback after successful/failed connection.

    Args:
        status: Connection status from Composio ('success' or 'failed')
        state: Secure state token for CSRF protection and redirect path
        background_tasks: FastAPI background tasks for async operations
        browser: The browser the provider sent back
        connected_account_id: Unique identifier for the connected account (optional for failures)
        error: Error code from OAuth provider (optional)

    Returns:
        RedirectResponse: Redirects user to frontend with appropriate status
    """
    log.set(operation="composio_callback", oauth={"provider": "composio", "status": status})
    # Validate and consume state token
    state_data: OAuthStateData | None = await validate_and_consume_oauth_state(state)
    if not state_data:
        log.warning(f"{LogTag.OAUTH} Invalid OAuth state token", state_prefix=state[:8])
        return _composio_failure("/redirect", "invalid_state")

    redirect_path = state_data["redirect_path"]
    # Handle failed connection early
    if status != "success":
        log.warning(
            f"{LogTag.OAUTH} Composio connection failed",
            status=status,
            error=error,
            connected_account_id=connected_account_id,
        )
        if error == "access_denied":
            return _composio_failure(redirect_path, "cancelled", OAuthCallbackOutcome.CANCELLED)
        return _composio_failure(redirect_path, "failed")

    # The state's own account wins: the address is the browser's word for which one was signed in.
    connected_account_id = state_data["connected_account_id"] or connected_account_id
    if not connected_account_id:
        log.error(
            f"{LogTag.OAUTH} Connected account ID missing for successful connection",
            failure_reason="missing_connected_account_id",
            status=status,
        )
        return _composio_failure(redirect_path, "failed")
    state_data["connected_account_id"] = connected_account_id

    outcome = await _finish_composio_sign_in(state_data, browser, background_tasks)
    if isinstance(outcome, RedirectResponse):
        return outcome
    log.audit(
        "integration connected",
        actor=outcome.user_id,
        resource=outcome.integration_id,
        provider=outcome.provider,
    )
    observe_oauth_callback(OAuthFlow.INTEGRATION, OAuthCallbackOutcome.OK)
    separator = "?" if "?" not in redirect_path else "&"
    return RedirectResponse(
        url=f"{connect_return_url(settings.FRONTEND_URL, redirect_path)}{separator}"
        f"oauth_success=true&integration={outcome.integration_id}"
        f"&{ACCOUNT_OUTCOME_PARAM}={outcome.outcome}"
    )
