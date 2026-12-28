"""WorkOS session auth middleware + get_current_user dependency."""

from collections.abc import Awaitable, Callable
from typing import override

from fastapi import Request, Response
from posthog import identify_context, new_context
from pydantic import TypeAdapter, ValidationError
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.types import ASGIApp
from workos import AsyncWorkOSClient

from app.api.v1.middleware.agent_auth import verify_agent_token
from app.api.v1.middleware.client_type import (
    BACKGROUND_REQUEST_ORIGIN,
    REQUEST_ORIGIN_HEADER,
    request_client_source,
)
from app.config.connected_apps import AuthorizationServerAddresses, authorization_server_addresses
from app.config.settings import settings
from app.config.workos import get_async_workos_client
from app.constants.analytics import POSTHOG_PROVIDER_KEY, POSTHOG_SESSION_HEADER
from app.constants.auth import (
    AGENT_TOKEN_PATHS,
    BOT_API_KEY_HEADER,
    DEV_USER_HEADER,
    DEV_USER_MISSING_HINT,
    SESSION_HINT_COOKIE,
    WOS_SESSION_COOKIE,
    WOS_SESSION_MAX_AGE_SECONDS,
)
from app.constants.connected_apps import (
    AUTHORIZATION_SERVER_PATHS,
    CONNECTED_APP_AUTH_PROVIDER,
    is_mcp_path,
)
from app.constants.error_codes import ACCOUNT_BEING_DELETED, NOT_AUTHENTICATED
from app.constants.http import WEBHOOK_PATH_PREFIXES
from app.constants.log_tags import LogTag
from app.constants.nurture import WHY_LEFT_PATH
from app.core.lazy_loader import providers
from app.core.request_context import set_authenticated_user
from app.db.repositories.mobile_devices import mobile_devices_repository
from app.db.repositories.users import user_repository
from app.models.user_models import AuthenticatedUser
from app.schemas.errors import ErrorEnvelope, error_response
from app.services.connected_apps.access import ConnectedAppPrincipal, resolve_access
from app.services.turn_timings import TurnStep, turn_step
from app.utils.auth_utils import (
    authenticate_workos_session,
    build_user_context,
    clear_session_hint_cookie,
    resolve_dev_bypass_user,
    set_session_cookie,
    set_session_hint_cookie,
)
from app.utils.local_auth_utils import (
    LOCAL_SESSION_COOKIE,
    SESSION_TTL_SECONDS,
    LocalSessionFailure,
    authenticate_local_session,
)
from app.utils.mobile_device_tokens import hash_mobile_device_token, mobile_device_bearer
from shared.py.analytics.catalog.attribution import Actor, Attribution, EntrySurface, Trigger
from shared.py.analytics.catalog.properties import Identifier
from shared.py.analytics.context import AnalyticsContext, analytics_context, worker_context
from shared.py.wide_events import log

BEARER_PREFIX = "Bearer "


def get_current_user(request: Request) -> AuthenticatedUser | None:
    """Return the authenticated user on request.state, or None."""
    user = getattr(request.state, "user", None)
    return user if isinstance(user, AuthenticatedUser) else None


def get_connected_app(request: Request) -> ConnectedAppPrincipal | None:
    """Return the connected app calling /mcp on the user's behalf, or None."""
    principal = getattr(request.state, "connected_app", None)
    return principal if isinstance(principal, ConnectedAppPrincipal) else None


def _bearer_challenge(
    addresses: AuthorizationServerAddresses, *, token_presented: bool
) -> Response:
    """Answer an /mcp request without a usable bearer the way RFC 6750 and RFC 9728 want.

    No error code when no token was sent. Unknown, expired, revoked and idle are one answer,
    invalid_token: the app's move is the same, refresh and then re-authorize.
    """
    challenge = f'Bearer resource_metadata="{addresses.resource_metadata}"'
    if token_presented:
        challenge += ', error="invalid_token"'
    return error_response(
        401,
        ErrorEnvelope(message="A connected app's access token is required", code=NOT_AUTHENTICATED),
        headers={"WWW-Authenticate": challenge},
    )


SANDBOX_CALLBACK_PATHS = ("/api/v1/sandbox/execute", "/api/v1/sandbox/tool-schema")


#: A connected app's model acting for a user: its /mcp calls and its run_code script's callbacks.
CONNECTED_APP_CONTEXT = AnalyticsContext(
    attribution=Attribution(
        actor=Actor.AGENT, trigger=Trigger.INTERACTIVE, surface=EntrySurface.MCP
    )
)


def request_analytics_context(request: Request) -> AnalyticsContext:
    """Attribute a request: a webhook is the worker's, a sandbox script's callback the agent's, a client's automatic request system work.

    A connected app's /mcp call is its model's, for a user talking to it. A request in a session
    staff started by impersonating the user is staff's; anything else is its caller's own action.
    The surface is the client that sent it: a bot (its API key), the voice worker or the app.
    """
    if request.url.path.startswith(WEBHOOK_PATH_PREFIXES):
        return worker_context(Trigger.WEBHOOK)
    if request.url.path in SANDBOX_CALLBACK_PATHS:
        return worker_context(Trigger.SYSTEM)
    if get_connected_app(request) is not None:
        return CONNECTED_APP_CONTEXT
    user = get_current_user(request)
    if getattr(request.state, "bot_api_key_valid", False):
        surface = EntrySurface.BOT
    elif user is not None and user.impersonated:
        surface = EntrySurface.VOICE
    else:
        surface = request_client_source(request).entry_surface
    if request.headers.get(REQUEST_ORIGIN_HEADER) == BACKGROUND_REQUEST_ORIGIN:
        attribution = Attribution(actor=Actor.AGENT, trigger=Trigger.SYSTEM, surface=surface)
    else:
        actor = Actor.STAFF if user is not None and user.impersonator else Actor.USER
        attribution = Attribution(actor=actor, trigger=Trigger.INTERACTIVE, surface=surface)
    return AnalyticsContext(
        attribution=attribution, posthog_session_id=_posthog_session_id(request)
    )


def _posthog_session_id(request: Request) -> str | None:
    """Read the browser's PostHog session id; a malformed one joins no session."""
    session_id = request.headers.get(POSTHOG_SESSION_HEADER)
    if session_id is None:
        return None
    try:
        return _SESSION_ID.validate_python(session_id)
    except ValidationError:
        log.warning("posthog_session_header_rejected", length=len(session_id))
        return None


_SESSION_ID: TypeAdapter[str] = TypeAdapter(Identifier)


class PostHogRequestContextMiddleware(BaseHTTPMiddleware):
    """Bind the request's analytics context and PostHog identity.

    Runs inside WorkOS and bot authentication, so the user is the stable GAIA
    user id whichever way the request authenticated, and the context knows which
    client the request came from. Only a request the user made counts as
    activity; a client's automatic request is the agent's.
    """

    @override
    async def dispatch(
        self, request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        context = request_analytics_context(request)
        with analytics_context(context):
            user = get_current_user(request)
            user_id = user.user_id if user else None
            # An unconfigured provider resolves to None (SILENT strategy), so this one
            # check covers both a missing token and an unbuilt client.
            if not user_id or providers.get(POSTHOG_PROVIDER_KEY) is None:
                return await call_next(request)
            # capture_exceptions=False is load-bearing: autocapture uses the
            # unconfigured module-level posthog client, which raises and REPLACES
            # the real exception; unhandled_exception_handler already captures it.
            with new_context(capture_exceptions=False):  # pragma: no mutate — None is falsy too
                identify_context(str(user_id))
                return await call_next(request)


def _response_sets_hint(response: Response) -> bool:
    """Whether the route already set or cleared the signed-in hint (login, logout, rotation)."""
    prefix = f"{SESSION_HINT_COOKIE}="
    return any(header.startswith(prefix) for header in response.headers.getlist("set-cookie"))


def _sync_session_hint(
    request: Request, response: Response, *, session_cookie: str, max_age: int
) -> None:
    """Keep the signed-in hint matching the session cookie the request carried.

    A session from before the hint existed gets one; a hint whose session is gone or
    rejected is dropped, so the web stops asking /user/me. A transient auth error
    (no auth_failure recorded) leaves it alone.
    """
    if _response_sets_hint(response):
        return
    has_session = bool(request.cookies.get(session_cookie))
    has_hint = SESSION_HINT_COOKIE in request.cookies
    if request.state.authenticated:
        if has_session and not has_hint:
            set_session_hint_cookie(response, request, max_age=max_age)
    elif has_hint and (not has_session or getattr(request.state, "auth_failure", None)):
        clear_session_hint_cookie(response, request)


class WorkOSAuthMiddleware(BaseHTTPMiddleware):
    """Authenticate WorkOS session cookies; populate request.state.user.

    Handles cookie refresh and an agent-token fallback for the voice worker's
    conversation routes. Unauthenticated requests still pass through — route handlers
    are responsible for enforcing auth via :func:get_current_user.
    """

    def __init__(
        self,
        app: ASGIApp,
        workos_client: AsyncWorkOSClient | None = None,
        exclude_paths: list[str] | None = None,
    ) -> None:
        super().__init__(app)
        # Only AUTH_MODE="workos" has a WorkOS client: local (self-host) mode
        # runs with no WorkOS credentials configured, so constructing the
        # client there would either raise or carry a useless None-keyed client.
        if workos_client is None and not settings.deployment.local_auth:
            workos_client = get_async_workos_client()
        self.workos: AsyncWorkOSClient | None = workos_client
        self.exclude_paths = exclude_paths or [
            # The connected-apps OAuth endpoints authenticate the app themselves (client auth, PKCE).
            *sorted(AUTHORIZATION_SERVER_PATHS),
            "/docs",
            "/redoc",
            "/openapi.json",
            "/api/v1/oauth/login",
            "/api/v1/oauth/workos/callback",
            "/api/v1/oauth/workos/mobile/callback",
            "/api/v1/oauth/workos/desktop/callback",
            # QR mobile login claim: unauthenticated by design — the single-use,
            # short-lived code stored in Redis authenticates the phone itself.
            "/api/v1/mobile-auth/qr/claim",
            "/health",
            "/api/v1/bot",
            "/api/v1/webhook",
            "/metrics",
            # Public desktop release lookup for the marketing download page.
            # Scoped to /releases so the authed /desktop/tool-result bridge stays
            # protected.
            "/api/v1/desktop/releases",
            # Hover previews of allowlisted links for signed-out blog readers; the
            # host allowlist and per-address limit live in link_preview_service.
            "/api/v1/link-preview",
            # Login-free connect link — self-authenticates via a single-use,
            # server-bound connect code (see connect_link_service).
            "/api/v1/integrations/connect-link",
            # Device bridge: the daemon isn't logged in, so these self-authenticate
            # (pairing code / refresh credential / device JWT). /device/pair/approve
            # needs a session, so subroutes are listed explicitly, not by prefix.
            "/api/v1/device/pair/start",
            "/api/v1/device/pair/poll",
            "/api/v1/device/token",
            "/api/v1/device/servers",
            # One-click email unsubscribe — opened from mail clients with no
            # session; the HMAC-signed token authenticates the user itself.
            "/api/v1/notifications/unsubscribe",
            # "What stopped you?" answers: opened from a mail client with no session;
            # the link's random token can only record that one answer.
            f"{WHY_LEFT_PATH}/",
            # Code mode's sandbox callbacks — the E2B script has no session; both
            # routes authenticate via the run's HMAC token (execute_token.py).
            *SANDBOX_CALLBACK_PATHS,
            # Lab lifecycle pushes — the sandbox hooks have no session either;
            # same HMAC token scheme, verified in-handler (see lab_events.py).
            "/api/v1/lab/events",
            # Single-purpose file-share downloads: fetched server-side by
            # Composio with no session; the unguessable token authenticates the
            # grant. Trailing slash avoids matching the rest of /api/v1/files.
            "/api/v1/files/s/",
            # Dev identity router (dev only): excluded so the mint endpoint is
            # reachable before any user exists, or the bypass 401s the request
            # that bootstraps it. Trailing slash avoids matching "/api/v1/device".
            "/api/v1/dev/",
        ]
        # Local-mode-only public surfaces: signup and login must be reachable
        # before any session exists, and the setup status probe and provider
        # catalog are read pre-auth. In workos mode these stay authenticated.
        if settings.deployment.local_auth:
            self.exclude_paths += [
                "/api/v1/auth/signup",
                "/api/v1/auth/login",
                "/api/v1/setup/status",
                "/api/v1/setup/catalog",
            ]
        # Exact-match exclusions — ``startswith`` on these would make
        # ``/api/v1/setup/status/evil`` bypass auth. Only the literal path is
        # public; any suffix must be authenticated.
        _exact_candidates: set[str] = {
            "/api/v1/auth/signup",
            "/api/v1/auth/login",
            "/api/v1/setup/status",
            "/api/v1/setup/catalog",
            # Its /preview reads who is signed in, if anyone.
            "/api/v1/integrations/connect-link",
            *AUTHORIZATION_SERVER_PATHS,
        }
        self._exclude_exact: set[str] = _exact_candidates.intersection(self.exclude_paths)
        # Everything else in exclude_paths is an intentional prefix (docs covers
        # docs/... too). Matching uses path == p or startswith(p + "/") so
        # /docs does not match /docsfoo.
        self._exclude_prefix: list[str] = [
            p for p in self.exclude_paths if p not in self._exclude_exact
        ]
        self.user_cache_expiry = 3600
        self.dev_bypass_email = (
            settings.DEV_AUTH_BYPASS_EMAIL if settings.deployment.dev_tools else None
        )
        if self.dev_bypass_email:
            log.warning(
                f"{LogTag.API} DEV AUTH BYPASS ACTIVE — every request is "
                f"authenticated as the bypass user (development only)",
                dev_bypass_email=self.dev_bypass_email,
            )

    def _is_excluded(self, path: str) -> bool:
        """Whether path is excluded from authentication."""
        if path in self._exclude_exact:
            return True
        return any(path == p or path.startswith(p.rstrip("/") + "/") for p in self._exclude_prefix)

    @override
    async def dispatch(
        self, request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        """Authenticate, then invoke the next handler. Refresh cookies on the way out."""
        # Before the exclusions, the dev bypass and local mode: /mcp is only ever a connected
        # app's bearer, in every deployment mode.
        if is_mcp_path(request.url.path):
            return await self._dispatch_connected_app(request, call_next)

        if self._is_excluded(request.url.path):
            self._publish_user(request)
            return await call_next(request)

        # A linked phone presents its own bearer token (gmd_...): honour it in every mode,
        # including the dev bypass, so unlinking on the web signs that phone out at once.
        device_token = mobile_device_bearer(request.headers.get("Authorization"))
        if device_token is not None:
            return await self._dispatch_mobile_device(request, call_next, device_token)

        # A bot names its user with its own token, so it authenticates exactly as in production.
        if self.dev_bypass_email and BOT_API_KEY_HEADER not in request.headers:
            return await self._dispatch_dev_bypass(request, call_next)

        # Self-host mode: authenticate via the local session JWT instead of
        # WorkOS. Everything below (agent-token fallback, cookie refresh) is
        # WorkOS-specific and skipped entirely.
        if settings.deployment.local_auth:
            return await self._dispatch_local_session(request, call_next)

        wos_session = request.cookies.get(WOS_SESSION_COOKIE)
        if not wos_session:
            auth_header = request.headers.get("Authorization")
            if auth_header and auth_header.startswith(BEARER_PREFIX):
                wos_session = auth_header.split(" ", 1)[1]

        request.state.user = None
        request.state.authenticated = False
        request.state.new_session = None

        with turn_step(TurnStep.AUTH):
            if wos_session:
                await self._authenticate_wos_session(request, wos_session)
            await self._authenticate_agent_token(request, auth_provider="workos")

        self._publish_user(request)
        response = await call_next(request)

        if hasattr(request.state, "new_session") and request.state.new_session:
            set_session_cookie(
                response,
                request,
                name=WOS_SESSION_COOKIE,
                value=request.state.new_session,
                max_age=WOS_SESSION_MAX_AGE_SECONDS,
            )
        else:
            _sync_session_hint(
                request,
                response,
                session_cookie=WOS_SESSION_COOKIE,
                max_age=WOS_SESSION_MAX_AGE_SECONDS,
            )

        return response

    async def _dispatch_mobile_device(
        self,
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
        token: str,
    ) -> Response:
        """Authenticate a phone by its linked-device bearer token; a revoked token stays anonymous."""
        request.state.user = None
        request.state.authenticated = False
        request.state.new_session = None
        with turn_step(TurnStep.AUTH):
            device = await mobile_devices_repository.get_by_token_hash(
                hash_mobile_device_token(token)
            )
            if device is not None:
                user_data = await user_repository.get(device.user_id)
                if user_data is not None:
                    request.state.user = build_user_context(user_data, auth_provider="workos")
                    request.state.authenticated = True
        self._publish_user(request)
        return await call_next(request)

    async def _authenticate_wos_session(self, request: Request, wos_session: str) -> None:
        """Resolve a WorkOS session cookie/bearer onto request.state."""
        try:
            user_info, new_session = await authenticate_workos_session(
                session_token=wos_session, workos_client=self.workos
            )
        except Exception as e:
            log.error(
                f"{LogTag.API} auth_middleware_error",
                auth_failure=type(e).__name__,
                path=request.url.path,
                method=request.method,
                session_present=True,
                error=str(e),
            )
            # Don't block request on auth failures - routes can handle this
            return
        if user_info is None:
            # Can't log.set() here — this runs outside LoggingMiddleware's context, so
            # wide event fields would be wiped by log.reset(). Stash the reason instead
            # so the route layer can log it inside the right context.
            request.state.auth_failure = "invalid_or_expired_session"
            return
        request.state.user = user_info
        request.state.authenticated = True
        if new_session:
            request.state.new_session = new_session

    async def _authenticate_agent_token(self, request: Request, *, auth_provider: str) -> None:
        """Resolve an agent bearer token onto request.state, if it carries one.

        One implementation serves both dispatch branches: the voice worker
        presents an AGENT_SECRET-signed JWT instead of a browser cookie, honoured
        only on AGENT_TOKEN_PATHS. auth_provider names which session
        system the request would otherwise have used.
        """
        if request.state.authenticated or not AGENT_TOKEN_PATHS.fullmatch(request.url.path):
            return
        auth_header = request.headers.get("Authorization")
        if not auth_header or not auth_header.startswith(BEARER_PREFIX):
            return
        agent_info = verify_agent_token(auth_header.split(" ", 1)[1])
        if not agent_info:
            return
        try:
            user_data = await user_repository.get(agent_info.user_id)
        except Exception as e:
            log.error(
                f"{LogTag.API} Invalid user_id in agent token",
                error_type=type(e).__name__,
                error=str(e),
            )
            return
        if user_data is None:
            return
        # Same shape as the WorkOS session path: the shared builder spreads the full doc so
        # the agent token carries timezone + onboarding. Hand-picking fields here dropped
        # them, so voice mode lost the user's system instructions.
        request.state.user = build_user_context(
            user_data,
            auth_provider=auth_provider,
            impersonated=True,
        )
        request.state.authenticated = True

    async def _dispatch_connected_app(
        self, request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        """Run an /mcp request as the user a connected app's access token names.

        A preflight carries no credentials and passes; so does every request where no
        authorization server runs, for the 404 the unmounted resource answers. A store
        failure inside resolve_access raises, so an outage is a 5xx and never a 401 that
        would make the app discard its tokens.
        """
        request.state.user = None
        request.state.authenticated = False
        request.state.connected_app = None
        addresses = authorization_server_addresses()
        if request.method == "OPTIONS" or addresses is None:
            self._publish_user(request)
            return await call_next(request)
        scheme, _, token = request.headers.get("Authorization", "").partition(" ")
        # RFC 9110 section 11.1: an auth scheme name is case-insensitive.
        if scheme.lower() != "bearer" or not token.strip():
            return _bearer_challenge(addresses, token_presented=False)
        caller = await resolve_access(token.strip())
        if caller is None:
            return _bearer_challenge(addresses, token_presented=True)
        if caller.user.deletion is not None:
            # Not a 401: that would make the app drop tokens a restored account still honours.
            return error_response(
                403,
                ErrorEnvelope(message="This account is being deleted", code=ACCOUNT_BEING_DELETED),
            )
        request.state.user = build_user_context(
            caller.user, auth_provider=CONNECTED_APP_AUTH_PROVIDER
        )
        request.state.authenticated = True
        request.state.connected_app = caller.principal
        log.set(
            connected_app={
                "grant_id": caller.principal.grant_id,
                "client_id": caller.principal.client_id,
                "scopes": sorted(scope.value for scope in caller.principal.scopes),
            }
        )
        self._publish_user(request)
        return await call_next(request)

    async def _dispatch_dev_bypass(
        self, request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        """Authenticate the request as a dev user, skipping WorkOS.

        Only reachable when DEV_AUTH_BYPASS_EMAIL is set (dev only). Target
        user resolved in order: X-Dev-User header, dev_bypass_user cookie,
        then DEV_AUTH_BYPASS_EMAIL. An email with no user 401s loud,
        naming the fix (mint via the dev router) rather than a generic error.
        """
        request.state.user = None
        request.state.authenticated = False
        request.state.new_session = None

        target_email, user_data = await resolve_dev_bypass_user(request)
        if user_data is None:
            log.error(
                f"{LogTag.API} Dev bypass target has no user",
                target_email=target_email,
                dev_impersonated=bool(request.headers.get(DEV_USER_HEADER)),
            )
            return error_response(
                401,
                ErrorEnvelope(
                    message=f"No GAIA user exists for {target_email!r} — {DEV_USER_MISSING_HINT}",
                    code=NOT_AUTHENTICATED,
                ),
            )

        request.state.user = build_user_context(user_data, auth_provider="workos", dev_bypass=True)
        request.state.authenticated = True
        self._publish_user(request)
        response = await call_next(request)
        # The bypass has no session cookie; the hint still lets marketing pages show the dev user.
        if SESSION_HINT_COOKIE not in request.cookies and not _response_sets_hint(response):
            set_session_hint_cookie(response, request, max_age=WOS_SESSION_MAX_AGE_SECONDS)
        return response

    async def _dispatch_local_session(
        self, request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        """Authenticate a local (self-host) session JWT and pass through.

        An absent, invalid, or expired session leaves request.state.user as None
        and the request flows on; route handlers enforce auth via get_current_user.
        Read from the gaia_session cookie with the WorkOS path's Bearer fallback;
        no refresh step, as tokens carry a fixed 30-day expiry.
        """
        request.state.user = None
        request.state.authenticated = False
        request.state.new_session = None

        token: str | None = request.cookies.get(LOCAL_SESSION_COOKIE)
        if not token:
            auth_header = request.headers.get("Authorization")
            if auth_header and auth_header.startswith(BEARER_PREFIX):
                token = auth_header.split(" ", 1)[1]

        if token:
            session = await authenticate_local_session(token)
            if isinstance(session, AuthenticatedUser):
                request.state.user = session
                request.state.authenticated = True
            # An unavailable check is transient, so it is no rejection.
            elif session is LocalSessionFailure.UNAVAILABLE:
                request.state.session_check_unavailable = True
            else:
                request.state.auth_failure = session

        await self._authenticate_agent_token(request, auth_provider="email")

        self._publish_user(request)
        response = await call_next(request)
        _sync_session_hint(
            request, response, session_cookie=LOCAL_SESSION_COOKIE, max_age=SESSION_TTL_SECONDS
        )
        return response

    @staticmethod
    def _publish_user(request: Request) -> None:
        """Mirror request.state.user into the request ContextVar.

        Read back from request.state rather than taking the value as an
        argument, so this can never drift from what the handler sees. Must run
        before call_next — that is where the downstream task is created, and
        the task inherits the context as it stands at that moment.
        """
        set_authenticated_user(get_current_user(request))
