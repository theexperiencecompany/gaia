import asyncio
from http import HTTPStatus
import secrets
from typing import Literal, TypedDict
from urllib.parse import urlsplit

from starlette.requests import HTTPConnection
from starlette.responses import Response
import tldextract
from workos import AsyncWorkOSClient
from workos.types.user_management import Impersonator as WorkOSImpersonator

from app.config.settings import settings
from app.config.workos import get_async_workos_client, with_shared_signing_keys
from app.constants.auth import DEV_USER_HEADER, SESSION_HINT_COOKIE
from app.constants.cache import BOT_USER_CACHE_PREFIX
from app.constants.http import INTERNAL_CALLER_HEADER
from app.constants.log_tags import LogTag
from app.db.repositories.users import user_repository
from app.models.user_models import (
    AuthenticatedUser,
    Impersonator,
    OnboardingPhase,
    OnboardingSubdocument,
    UserDocument,
)
from app.utils.errors import AppError
from shared.py.wide_events import log


class _SessionCookieFlags(TypedDict):
    path: str
    httponly: bool
    samesite: Literal["lax"]


# Lax: web and API are same-site and the OAuth callback is a top-level navigation;
# the cross-site desktop renderer rewrites wos_session to None itself (session.ts).
_SESSION_COOKIE_FLAGS = _SessionCookieFlags(path="/", httponly=True, samesite="lax")
# The hint carries no secret, so Starlette's default flags (Path=/, SameSite=Lax, not
# HttpOnly: the web app's JavaScript reads it) are its flags.
_SESSION_HINT_VALUE = "1"

# Bundled Public Suffix List snapshot, private section included (github.io is a suffix
# to browsers): never fetched at runtime, so the answer is fixed per release.
_PUBLIC_SUFFIXES = tldextract.TLDExtract(
    suffix_list_urls=(), cache_dir=None, include_psl_private_domains=True
)


def set_session_cookie(
    response: Response, connection: HTTPConnection, *, name: str, value: str, max_age: int
) -> None:
    """Set a session cookie (WorkOS or local) and its signed-in hint, with the one set of flags every session uses."""
    response.set_cookie(
        key=name,
        value=value,
        max_age=max_age,
        secure=session_cookie_secure(connection),
        **_SESSION_COOKIE_FLAGS,
    )
    set_session_hint_cookie(response, connection, max_age=max_age)


def clear_session_cookie(response: Response, connection: HTTPConnection, *, name: str) -> None:
    """Expire a session cookie and its hint with the flags they were set with, so the browser matches and drops them."""
    response.delete_cookie(name, secure=session_cookie_secure(connection), **_SESSION_COOKIE_FLAGS)
    clear_session_hint_cookie(response, connection)


def set_session_hint_cookie(
    response: Response, connection: HTTPConnection, *, max_age: int
) -> None:
    """Tell the web app a session exists, so a signed-out visitor is never sent to /user/me."""
    response.set_cookie(
        key=SESSION_HINT_COOKIE,
        value=_SESSION_HINT_VALUE,
        max_age=max_age,
        secure=session_cookie_secure(connection),
        domain=session_hint_cookie_domain(settings.HOST, settings.FRONTEND_URL),
    )


def clear_session_hint_cookie(response: Response, connection: HTTPConnection) -> None:
    """Expire the signed-in hint on the domain it was set on."""
    response.delete_cookie(
        SESSION_HINT_COOKIE,
        secure=session_cookie_secure(connection),
        domain=session_hint_cookie_domain(settings.HOST, settings.FRONTEND_URL),
    )


def session_hint_cookie_domain(api_url: str, frontend_url: str) -> str | None:
    """Return the site both URLs share (api.heygaia.io + heygaia.io -> .heygaia.io), else None for host-only.

    Host-only is right when web and API are one host (self-host, localhost: cookies ignore
    ports) or share no registrable domain, where a parent Domain would be rejected.
    """
    api_host = urlsplit(api_url).hostname
    web_host = urlsplit(frontend_url).hostname
    if not api_host or not web_host or api_host == web_host:
        return None
    site = _PUBLIC_SUFFIXES(api_host).top_domain_under_public_suffix
    if not site or site != _PUBLIC_SUFFIXES(web_host).top_domain_under_public_suffix:
        return None
    return f".{site}"


def session_cookie_secure(connection: HTTPConnection) -> bool:
    """Whether a session cookie is set or cleared Secure for this request.

    Always on an https-only deployment; elsewhere it follows the request's real
    transport, since browsers drop Secure cookies over plain http.
    """
    if settings.deployment.https_only:
        return True
    proto_header = connection.headers.get(
        "x-forwarded-proto",
        "",  # pragma: no mutate — any default other than "https" reads the same
    )
    forwarded = proto_header.split(",")[0].strip()
    return forwarded == "https" or connection.url.scheme == "https"


class OwnerNotFoundError(AppError):
    """Raised (403) when a record or background run names an owner that is not a user."""

    def __init__(self, owner_id: str) -> None:
        super().__init__(
            message="The owner is not a GAIA user",
            why="only a user may own a todo or workflow or have an agent act for them; "
            "the template owner owns templates and never acts",
            status_code=HTTPStatus.FORBIDDEN,
            code="owner_not_a_user",
            meta={"owner_id": owner_id},
        )


async def resolve_dev_bypass_user(connection: HTTPConnection) -> tuple[str, UserDocument | None]:
    """Resolve the dev-bypass target to its Mongo user; the single definition of bypass semantics for both HTTP and WS.

    Precedence: X-Dev-User header (per-request impersonation) > dev_bypass_user cookie (per-browser-profile override) > DEV_AUTH_BYPASS_EMAIL default. Callers own their own failure handling (401 vs WS close).
    """
    target_email: str = (
        connection.headers.get(DEV_USER_HEADER)
        or connection.cookies.get("dev_bypass_user")
        or settings.DEV_AUTH_BYPASS_EMAIL
        or ""
    )
    return target_email, await user_repository.get_by_email(target_email)


def with_local_onboarding_completed(
    onboarding: OnboardingSubdocument | None,
) -> OnboardingSubdocument | None:
    """Return the effective onboarding subdoc with local completion forced True.

    Local mode has no hosted pipeline so a stored False would lock the admin
    out of chat; workos deployments pass through untouched and nothing writes
    back to Mongo.
    """
    if onboarding is None or not settings.deployment.local_auth:
        return onboarding
    merged = onboarding.model_copy()
    merged.completed = True
    if not merged.phase:
        merged.phase = OnboardingPhase.COMPLETED
    return merged


def build_user_context(
    user_doc: UserDocument,
    *,
    auth_provider: str | None,
    impersonated: bool = False,
    bot_authenticated: bool = False,
    dev_bypass: bool = False,
    impersonator: Impersonator | None = None,
) -> AuthenticatedUser:
    """Build the canonical request.state.user from a validated user document; every auth path must go through this one function.

    The whole document is carried so downstream consumers (the agent's dynamic context: timezone, onboarding, custom instructions) always see the same fields — hand-picking a subset previously made voice mode and the bots silently drop the user's system instructions. auth_provider names the path (None for a system-assembled context) and the flags mark it.
    """
    return AuthenticatedUser(
        user_id=user_doc.id,
        auth_provider=auth_provider,
        impersonated=impersonated,
        bot_authenticated=bot_authenticated,
        dev_bypass=dev_bypass,
        impersonator=impersonator,
        email=user_doc.email,
        name=user_doc.name,
        picture=user_doc.picture,
        timezone=user_doc.timezone,
        created_at=user_doc.created_at,
        updated_at=user_doc.updated_at,
        last_active_at=user_doc.last_active_at,
        # Self-host has no hosted onboarding pipeline: report completed regardless of
        # stored state. with_local_onboarding_completed is the ONE synthesis
        # policy, shared with onboarding_service so the two surfaces cannot drift.
        onboarding=with_local_onboarding_completed(user_doc.onboarding),
        hil_preferences=user_doc.hil_preferences,
        notification_channel_prefs=user_doc.notification_channel_prefs,
        platform_links=user_doc.platform_links,
        platform_links_connected_at=user_doc.platform_links_connected_at,
        chat_channel_priority=user_doc.chat_channel_priority,
        starred_voice_ids=user_doc.starred_voice_ids,
        selected_voice_id=user_doc.selected_voice_id,
        first_name=user_doc.first_name,
        email_memory_processed=user_doc.email_memory_processed,
        email_memory_processed_at=user_doc.email_memory_processed_at,
        email_memory_count=user_doc.email_memory_count,
        integration_scan_states=user_doc.integration_scan_states,
        role=user_doc.role,
        is_active=user_doc.is_active,
        memory_backfilled=user_doc.memory_backfilled,
        last_inactive_email_sent=user_doc.last_inactive_email_sent,
        inactive_email_count=user_doc.inactive_email_count,
        last_limit_email_sent=user_doc.last_limit_email_sent,
        highest_activity_tier=user_doc.highest_activity_tier,
        highest_activity_tier_at=user_doc.highest_activity_tier_at,
        nurture=user_doc.nurture,
        first_steps=user_doc.first_steps,
        welcome_email_sent_at=user_doc.welcome_email_sent_at,
        marketing_contact_added_at=user_doc.marketing_contact_added_at,
        feature_flags=user_doc.feature_flags,
        quiet_hours=user_doc.quiet_hours,
    )


def bot_user_cache_key(platform: str, platform_user_id: str) -> str:
    """Return the cache key holding a bot-platform account's resolved user context."""
    return f"{BOT_USER_CACHE_PREFIX}:{platform}:{platform_user_id}"


async def resolve_bot_user(platform: str, platform_user_id: str) -> AuthenticatedUser | None:
    """Resolve a bot-platform account to its user context, or None when unlinked.

    The one way a bot path (middleware or a /bot/* endpoint) turns a platform
    account into the same AuthenticatedUser every other auth path yields.
    """
    user_doc = await user_repository.get_by_platform_id(platform, platform_user_id)
    if user_doc is None:
        return None
    return build_user_context(user_doc, auth_provider=f"bot:{platform}", bot_authenticated=True)


async def load_user_context(user_id: str) -> AuthenticatedUser | None:
    """Build the user context a background path uses to act on user_id's behalf.

    auth_provider is None; the document fields match an interactive turn so the
    agent sees the same timezone and onboarding. None when no such user, including
    an id that is not an ObjectId (SYSTEM_USER_ID among them).
    """
    user_doc = await user_repository.get(user_id)
    if user_doc is None:
        return None
    return build_user_context(user_doc, auth_provider=None)


async def require_owner(user_id: str) -> AuthenticatedUser:
    """Return the user a record or background run belongs to; raise OwnerNotFoundError for any other id.

    SYSTEM_USER_ID is refused here like any id with no users row: it owns templates only.
    """
    owner = await load_user_context(user_id)
    if owner is None:
        raise OwnerNotFoundError(user_id)
    return owner


async def authenticate_workos_session(
    session_token: str, workos_client: AsyncWorkOSClient | None = None
) -> tuple[AuthenticatedUser | None, str | None]:
    """Authenticate a WorkOS session and refresh it if needed; shared between HTTP middleware and WebSocket connections.

    Never raises: returns (None, None) on any failure.
    """
    workos = workos_client or get_async_workos_client()

    try:
        # Load and authenticate the WorkOS session
        session = with_shared_signing_keys(
            await workos.user_management.load_sealed_session(
                sealed_session=session_token,
                cookie_password=settings.WORKOS_COOKIE_PASSWORD,
            )
        )

        # Sync SDK verification fetches keys on a cache miss: off the shared loop.
        # session.refresh below still verifies on the loop (cache hit except at
        # expiry/rotation, bounded by WORKOS_JWKS_FETCH_TIMEOUT_SECONDS).
        auth_response = await asyncio.to_thread(session.authenticate)
        new_session = None
        workos_user = None
        workos_impersonator: WorkOSImpersonator | None = None

        # Handle authentication result
        if auth_response.authenticated:
            # Authentication successful
            workos_user = auth_response.user
            workos_impersonator = auth_response.impersonator
        else:
            # Try to refresh the session
            try:
                refresh_result = await session.refresh(
                    cookie_password=settings.WORKOS_COOKIE_PASSWORD
                )

                if not refresh_result.authenticated:
                    # Authentication failed, even after refresh
                    log.warning(
                        f"{LogTag.AGENT} Authentication failed even after refresh with reason",
                        reason=refresh_result.reason,
                    )
                    return None, None

                workos_user = refresh_result.user
                workos_impersonator = refresh_result.impersonator
                new_session = refresh_result.sealed_session
                if not workos_user:
                    log.error(
                        f"{LogTag.AGENT} Refresh successful but no user data in refresh result"
                    )
                    return None, new_session

            except Exception as e:
                log.error(
                    f"{LogTag.AGENT} Session refresh error",
                    error=str(e),
                    error_type=type(e).__name__,
                )
                return None, None

        # Make sure we have a valid user before continuing
        if not workos_user:
            log.error(f"{LogTag.AGENT} Invalid user data from WorkOS")
            return None, new_session

        # Retrieve user from database
        try:
            user_email = workos_user.email
            log.set(auth_provider="workos", user_email=user_email)
            user_doc = await user_repository.get_by_email(user_email)

            if user_doc is None:
                # User doesn't exist in our database
                log.warning(
                    f"{LogTag.AGENT} User authenticated but not found in database",
                    user_email=user_email,
                )
                return None, new_session

            # Prepare user info for return
            impersonator = (
                Impersonator(email=workos_impersonator.email, reason=workos_impersonator.reason)
                if workos_impersonator
                else None
            )
            user_info = build_user_context(
                user_doc, auth_provider="workos", impersonator=impersonator
            )
            return user_info, new_session

        except Exception as e:
            log.error(
                f"{LogTag.AGENT} Error processing user data",
                error=str(e),
                error_type=type(e).__name__,
            )
            return None, new_session

    except Exception as e:
        log.error(
            f"{LogTag.AGENT} Error in authenticate_workos_session",
            error=str(e),
            error_type=type(e).__name__,
        )
        return None, None


def carries_internal_token(request: HTTPConnection) -> bool:
    """Whether the request presents INTERNAL_API_TOKEN, or the one being rotated out (constant-time)."""
    presented = request.headers.get(INTERNAL_CALLER_HEADER)
    if presented is None:
        return False
    accepted = (settings.INTERNAL_API_TOKEN, settings.INTERNAL_API_TOKEN_PREVIOUS)
    # Every accepted value is compared, so the time taken says nothing about which matched.
    matches = [secrets.compare_digest(presented.encode(), t.encode()) for t in accepted if t]
    return any(matches)
