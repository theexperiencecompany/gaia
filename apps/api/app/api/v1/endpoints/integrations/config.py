"""Integration config, catalog, and connection routes."""

import contextlib
import secrets
from typing import Annotated

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    Form,
    HTTPException,
    Query,
    Request,
    status,
)
from fastapi.responses import RedirectResponse

from app.api.v1.dependencies.oauth_dependencies import (
    get_current_user,
    get_optional_user,
    get_user_id,
)
from app.api.v1.middleware.client_type import request_connect_entry
from app.api.v1.middleware.rate_limiter import limiter
from app.config.oauth_config import get_integration_by_id
from app.config.origins import is_allowed_origin
from app.config.settings import settings
from app.constants.auth import AUDIT_ACTOR_UNAUTHENTICATED
from app.constants.cache import OAUTH_STATE_TTL
from app.constants.connectors import MANAGED_BY_CONNECTOR
from app.constants.integrations import (
    ADDABLE_APPS_DEFAULT_PAGE_SIZE,
    ADDABLE_APPS_MAX_PAGE_SIZE,
    COMPOSIO_CALLBACK_PATH,
    MANAGED_BY_MCP,
    ConnectEntry,
    IntegrationCategory,
    IntegrationStatus,
)
from app.constants.log_tags import LogTag
from app.constants.mcp import MCP_OAUTH_CALLBACK_PATH
from app.constants.platform_links import platform_callback_path
from app.db.repositories.integrations import integration_repository
from app.db.repositories.users import user_repository
from app.models.oauth_models import ConnectStart
from app.models.user_models import AuthenticatedUser
from app.schemas.errors import error_responses
from app.schemas.integrations.requests import (
    ConnectHandbackRequest,
    ConnectIntegrationRequest,
    ConnectLinkPreviewRequest,
)
from app.schemas.integrations.responses import (
    AddableAppCategoriesResponse,
    AddableAppsResponse,
    ConnectHandbackResponse,
    ConnectIntegrationResponse,
    ConnectLinkPreviewResponse,
    IntegrationsConfigResponse,
    IntegrationSuccessResponse,
    IntegrationToolsResponse,
    MyIntegrationsResponse,
)
from app.services.analytics_service import capture
from app.services.composio.toolkit_enablement import add_toolkit_for_user
from app.services.connect_link_service import (
    ConnectLinkBinding,
    consume_confirmation,
    preview_connect_code,
    resolve_and_consume_connect_code,
)
from app.services.integrations.addable_apps import addable_app_categories, addable_apps
from app.services.integrations.integration_connection_service import (
    build_integrations_config,
    disconnect_integration,
    initiate_integration_connection,
)
from app.services.integrations.integration_resolver import (
    IntegrationResolver,
    ResolvedIntegration,
    can_user_access_integration,
)
from app.services.integrations.my_integrations import (
    get_integration_tools,
    get_my_integrations,
)
from app.services.integrations.user_integrations import add_user_integration
from app.services.mcp.mcp_oauth import oauth_state_token
from app.services.mcp.mcp_token_store import bind_oauth_state_to_browser, oauth_browser_cookie
from app.services.oauth.connect_finish import finish_handed_back
from app.services.platform_link_service import start_platform_connect
from app.utils.auth_utils import session_cookie_secure
from app.utils.errors import AppError
from shared.py.analytics import UserId
from shared.py.analytics.catalog.integrations import (
    IntegrationConnected,
    IntegrationConnectInitiated,
    IntegrationDisconnected,
)
from shared.py.wide_events import log

router = APIRouter()


@router.get("/config")
async def get_integrations_config() -> IntegrationsConfigResponse:
    """Return the static integrations catalog used to render the integrations UI."""
    log.set(operation="get_integrations_config")
    result = build_integrations_config()
    log.set(outcome="success")
    return result


@router.get("/me")
async def get_my_integrations_endpoint(
    user_id: Annotated[str, Depends(get_user_id)],
) -> MyIntegrationsResponse:
    """The current user's full integration catalog (platform + their custom), each with its one connection status."""
    log.set(operation="get_my_integrations", user={"id": user_id})
    result = await get_my_integrations(user_id)
    log.set(result_count=result.total, outcome="success")
    return result


@router.get("/{integration_id}/tools")
async def get_integration_tools_endpoint(
    integration_id: str,
    user_id: Annotated[str, Depends(get_user_id)],
) -> IntegrationToolsResponse:
    """Full tool list for one integration, fetched on demand (sidebar, mentions).

    A private custom integration the caller can't access raises AppError(403),
    handled by the global exception handler.
    """
    log.set(operation="get_integration_tools", integration={"id": integration_id})
    result = await get_integration_tools(integration_id, user_id)
    log.set(result_count=result.count, outcome="success")
    return result


@router.delete(
    "/{integration_id}",
    responses=error_responses(
        {400: "Bad Request", 404: "Not Found", 500: "Failed to disconnect integration"}
    ),
)
async def disconnect_integration_endpoint(
    integration_id: str,
    user_id: Annotated[str, Depends(get_user_id)],
) -> IntegrationSuccessResponse:
    """Disconnect an integration from the current user's account."""
    try:
        log.set(
            operation="disconnect_integration",
            integration_id=integration_id,
            user={"id": user_id},
            integration={"id": integration_id},
        )
        result = await disconnect_integration(user_id, integration_id)
        log.set(outcome="success")
        capture(UserId(user_id), IntegrationDisconnected(integration_id=integration_id))
        return result
    except ValueError as e:
        error_message = str(e)
        # Only return 404 if the integration itself doesn't exist
        if "not found" in error_message.lower() and "account" not in error_message.lower():
            raise HTTPException(status_code=404, detail=error_message) from e
        # For "no active connected account" or other cases, return 400
        raise HTTPException(status_code=400, detail=error_message) from e
    except Exception as e:
        log.error(
            f"{LogTag.INTEGRATION} Error disconnecting integration",
            integration_id=integration_id,
            user_id=user_id,
            error_type=type(e).__name__,
            error=str(e),
        )
        raise HTTPException(status_code=500, detail="Failed to disconnect integration") from e


@router.post(
    "/connect/{integration_id}",
    responses=error_responses({400: "User ID not found", 404: "Not Found"}),
)
async def connect_integration_endpoint(
    integration_id: str,
    request: ConnectIntegrationRequest,
    http_request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
) -> ConnectIntegrationResponse:
    """Connect an integration for the current user, returning the next-step action."""
    user_id = user.user_id

    log.set(
        operation="connect_integration",
        integration_id=integration_id,
        user={"id": user_id},
        integration={"id": integration_id},
    )
    resolved = await IntegrationResolver.resolve_for_user(integration_id, user_id)
    if not resolved:
        raise HTTPException(status_code=404, detail=f"Integration {integration_id} not found")
    if not await can_user_access_integration(resolved, user_id):
        raise HTTPException(status_code=404, detail=f"Integration {integration_id} not found")

    return await _connect_resolved(user_id, resolved, request, http_request)


def _apps_viewer(
    user: Annotated[AuthenticatedUser | None, Depends(get_optional_user)],
    everything: Annotated[
        bool, Query(description="List the apps the user already added too, as the public page does")
    ] = False,  # pragma: no mutate — FastAPI passes the default itself
) -> str | None:
    """Return whose additions the list leaves out; None for a visitor, or when everything is asked for."""
    return None if everything or user is None else user.user_id


@router.get("/apps")
@limiter.route("60/minute")
async def list_addable_apps(
    request: Request,  # noqa: ARG001 -- slowapi's limit requires request in the handler signature
    user_id: Annotated[str | None, Depends(_apps_viewer)],
    q: Annotated[
        str, Query(max_length=100, description="Search text")
    ] = "",  # pragma: no mutate — FastAPI passes the default itself
    category: Annotated[IntegrationCategory | None, Query()] = None,
    offset: Annotated[
        int, Query(ge=0)
    ] = 0,  # pragma: no mutate — FastAPI passes the default itself
    limit: Annotated[
        int, Query(ge=1, le=ADDABLE_APPS_MAX_PAGE_SIZE)
    ] = ADDABLE_APPS_DEFAULT_PAGE_SIZE,
) -> AddableAppsResponse:
    """Search the apps beyond the built-in ones: those the user can still add, or all of them for a visitor."""
    log.set(
        operation="list_addable_apps",
        user={"id": user_id},
        addable_apps={"query_length": len(q), "category": category, "offset": offset},
    )
    page = await addable_apps(user_id, q, category, offset, limit)
    log.set(result_count=page.total, outcome="success")
    return page


@router.get("/apps/categories")
@limiter.route("60/minute")
async def list_addable_app_categories(
    request: Request,  # noqa: ARG001 -- slowapi's limit requires request in the handler signature
    user_id: Annotated[str | None, Depends(_apps_viewer)],
) -> AddableAppCategoriesResponse:
    """Count the apps beyond the built-in ones in each category, with the first few of each."""
    log.set(operation="list_addable_app_categories", user={"id": user_id})
    summary = await addable_app_categories(user_id)
    log.set(result_count=len(summary.categories), outcome="success")
    return summary


async def _add_gaias_app(user_id: str, app_id: str) -> str:
    """Add one of GAIA's own apps for the user and return the id it connects by."""
    known = get_integration_by_id(app_id)
    # A directory server is the user's once its sign-in starts; a Composio app is defined first.
    if known is not None and known.origin == "directory":
        return app_id
    return (await add_toolkit_for_user(user_id, app_id)).integration_id


@router.post(
    "/apps/{slug}/connect",
    responses=error_responses({404: "Not Found", 422: "The app cannot be added"}),
)
@limiter.route("20/minute")
async def connect_addable_app(
    request: Request,
    slug: str,
    body: ConnectIntegrationRequest,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
) -> ConnectIntegrationResponse:
    """Add an app to the user's account and start its sign-in."""
    log.set(operation="connect_addable_app", user={"id": user.user_id}, toolkit=slug)
    if await integration_repository.get_public(slug) is not None:
        integration_id = slug
        # Already theirs when the user tries again.
        with contextlib.suppress(ValueError):
            await add_user_integration(user.user_id, slug, initial_status=IntegrationStatus.CREATED)
    else:
        integration_id = await _add_gaias_app(user.user_id, slug.lower())
    resolved = await IntegrationResolver.resolve_for_user(integration_id, user.user_id)
    if resolved is None:
        raise AppError(
            message="The app was added but could not be opened",
            why=f"Toolkit {integration_id!r} is stored but not in this pod's catalog",
            fix="Reload the page and connect it from your apps",
            code="composio_toolkit_not_loaded",
        )
    return await _connect_resolved(user.user_id, resolved, body, request)


async def _connect_resolved(
    user_id: str,
    resolved: ResolvedIntegration,
    request: ConnectIntegrationRequest,
    http_request: Request,
) -> ConnectIntegrationResponse:
    """Start a resolved integration's sign-in for one of the connect routes."""
    integration_id = resolved.integration_id
    auth_type: str | None = None
    if resolved.mcp_config:
        auth_type = "oauth2" if resolved.mcp_config.requires_auth else "none"
    elif resolved.managed_by == "composio":
        auth_type = "oauth2"
    provider = resolved.platform_integration.provider if resolved.platform_integration else None
    log.set(
        integration_name=resolved.name,
        integration={
            "id": integration_id,
            "managed_by": resolved.managed_by,
            "auth_type": auth_type,
            "provider": provider or integration_id,
        },
    )
    result = await initiate_integration_connection(
        user_id,
        resolved,
        redirect_path=request.return_path,
        bearer_token=request.mcp_token,
        connector_fields=request.connector_fields,
        start=ConnectStart(
            entry=request_connect_entry(http_request),
            replaces_account_id=request.account_id or "",
            through_link=request.return_to == "desktop",
        ),
    )
    if result.status == "error":
        log.set(outcome="error")
        return result
    log.set(outcome="success")
    if result.status == "connected" and resolved.managed_by != MANAGED_BY_CONNECTOR:
        # OAuth-managed connects complete at their callback and a connector's where its
        # verify call passes; only a direct (no-auth / bearer) connect finishes here.
        capture(
            UserId(user_id),
            IntegrationConnected(integration_id=integration_id, managed_by=resolved.managed_by),
        )
    # A connect link counts its own start, when it is opened.
    if result.status == "redirect" and request.return_to != "desktop":
        capture(
            UserId(user_id),
            IntegrationConnectInitiated(
                integration_id=integration_id, managed_by=resolved.managed_by
            ),
        )
    return result


@router.post("/connect-handback")
async def connect_handback_endpoint(
    body: ConnectHandbackRequest,
    background_tasks: BackgroundTasks,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
) -> ConnectHandbackResponse:
    """Finish a sign-in the phone app started, with the one-time code its callback handed the app."""
    log.set(operation="connect_handback", user={"id": user.user_id})
    integration_id = await finish_handed_back(body.code, user, background_tasks)
    if integration_id is None:
        log.set(outcome="rejected")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This sign-in couldn't be finished. Try connecting again.",
        )
    log.set(outcome="success", integration={"id": integration_id})
    log.audit("integration connected", actor=user.user_id, resource=integration_id)
    return ConnectHandbackResponse(integration_id=integration_id)


def _connect_link_error(reason: str) -> RedirectResponse:
    """Bounce a failed connect-link open to the public integrations page.

    Goes to the integrations page (not a login wall) so a logged-out bot user
    still lands somewhere useful.
    """
    base = settings.FRONTEND_URL.rstrip("/")
    return RedirectResponse(
        url=f"{base}/integrations?connect_error={reason}",
        status_code=status.HTTP_303_SEE_OTHER,
    )


def _bind_to_this_browser(
    request: Request, response: RedirectResponse, *, integration_id: str, nonce: str, path: str
) -> None:
    """Leave this browser the proof that it opened the connect link, for the callback at path."""
    # SameSite defaults to lax: the provider's redirect back is a top-level GET, which lax lets through.
    response.set_cookie(
        key=oauth_browser_cookie(integration_id),
        value=nonce,
        max_age=OAUTH_STATE_TTL,
        path=path,
        secure=session_cookie_secure(request),
        httponly=True,
    )


async def _open_chat_app_sign_in(request: Request, binding: ConnectLinkBinding) -> RedirectResponse:
    """Send the browser to a chat app's sign-in, marked as the one that opened the link."""
    nonce = secrets.token_urlsafe()
    flow = await start_platform_connect(
        binding.user_id,
        binding.integration_id,
        start=ConnectStart(entry=ConnectEntry.LINK, browser_nonce=nonce),
    )
    if not flow.auth_url:
        log.set(outcome="error")
        return _connect_link_error("could_not_start")
    log.set(outcome="redirect")
    response = RedirectResponse(url=flow.auth_url, status_code=status.HTTP_303_SEE_OTHER)
    _bind_to_this_browser(
        request,
        response,
        integration_id=binding.integration_id,
        nonce=nonce,
        path=platform_callback_path(binding.integration_id),
    )
    return response


@router.post("/connect-link/preview", responses=error_responses({404: "invalid_or_expired_link"}))
@limiter.route("10/minute")
async def connect_link_preview_endpoint(
    request: Request,  # noqa: ARG001 -- slowapi's limit requires request in the handler signature
    body: ConnectLinkPreviewRequest,
    visitor: Annotated[AuthenticatedUser | None, Depends(get_optional_user)],
) -> ConnectLinkPreviewResponse:
    """Show what a connect link connects, and for which account, without spending the code.

    Same credential and rate limit as /connect-link; answers only the integration
    and a masked email, so a guessed code learns nothing it could not use anyway. A visitor signed
    in to another account is told so, as the callback will refuse that browser.
    """
    log.set(operation="connect_link_preview")
    preview = await preview_connect_code(body.code, visitor)
    if preview is None:
        log.set(outcome="rejected")
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="invalid_or_expired_link")
    log.set(outcome="success", integration={"id": preview.integration_id})
    return preview


async def _connect_link_refusal(
    request: Request, code: str, confirm_token: str | None
) -> str | None:
    """Say why this request may not open the link, spending its token; None when it may."""
    if not is_allowed_origin(request.headers.get("origin")):
        return "foreign_origin"
    if confirm_token is None or not await consume_confirmation(code, confirm_token):
        return "not_confirmed"
    return None


@router.post(
    "/connect-link", response_class=RedirectResponse, status_code=status.HTTP_303_SEE_OTHER
)
@limiter.route("10/minute")
async def connect_link_endpoint(
    request: Request,
    code: Annotated[str, Form()],
    confirm_token: Annotated[str | None, Form()] = None,
) -> RedirectResponse:
    """Login-free entry point for bot / non-UI users: spend the code, 303 into OAuth.

    POST-only because spending the code is a state change: link-preview
    crawlers (Telegram, Slack) GET every link in a message and would burn it
    before the user taps. Only GAIA's own confirmation page may open it, with the
    one-time token its preview was given; a refusal there leaves the code unspent.
    """
    log.set(operation="connect_link")
    refusal = await _connect_link_refusal(request, code, confirm_token)
    if refusal is not None:
        log.set(outcome="rejected")
        log.warning(f"{LogTag.INTEGRATION} Connect link redemption rejected", failure=refusal)
        log.audit(
            "connect link redemption rejected", actor=AUDIT_ACTOR_UNAUTHENTICATED, reason=refusal
        )
        return _connect_link_error("not_confirmed")

    verified = await resolve_and_consume_connect_code(code)
    if not verified:
        # Recorded, not swallowed: the redirect is a 307 that reads like success,
        # and this endpoint is auth-excluded and rate-limited precisely because
        # the code is brute-forceable — failed redemptions must be queryable.
        log.set(outcome="rejected")
        log.warning(
            f"{LogTag.INTEGRATION} Connect link redemption rejected",
            failure="unknown_or_consumed_code",
        )
        # The code IS the credential and it resolved to no binding — the record
        # carries the outcome, never the code that was presented.
        log.audit(
            "connect link redemption rejected",
            actor=AUDIT_ACTOR_UNAUTHENTICATED,
            reason="unknown_or_consumed_code",
        )
        return _connect_link_error("invalid_or_expired_link")

    user_id, integration_id = verified.user_id, verified.integration_id
    log.set(user={"id": user_id}, integration={"id": integration_id})
    # The single-use code is spent here: this is the state change, and it grants
    # the holder the bound user's OAuth flow without a session.
    log.audit(
        "connect link redeemed",
        actor=user_id,
        resource=integration_id,
    )

    if not user_repository.is_valid_id(user_id):
        # A server-issued code that carries a non-ObjectId user_id means the
        # stored binding is corrupt — same opaque bounce for the client, but a
        # distinct failure in telemetry.
        log.set(outcome="rejected")
        log.warning(
            f"{LogTag.INTEGRATION} Connect link redemption rejected",
            failure="malformed_user_id",
        )
        log.audit(
            "connect link redemption rejected",
            actor=user_id,
            resource=integration_id,
            reason="malformed_user_id",
        )
        return _connect_link_error("invalid_or_expired_link")

    if verified.chat_app:
        return await _open_chat_app_sign_in(request, verified)

    resolved = await IntegrationResolver.resolve(integration_id)
    if not resolved or not await can_user_access_integration(resolved, user_id):
        log.set(outcome="error")
        return _connect_link_error("could_not_start")
    nonce = secrets.token_urlsafe()
    result = await initiate_integration_connection(
        user_id,
        resolved,
        redirect_path="/integrations",
        start=ConnectStart(
            entry=ConnectEntry.LINK,
            browser_nonce=nonce,
            replaces_account_id=verified.account_id or "",
        ),
    )
    if result.status == "redirect" and result.redirect_url:
        capture(
            UserId(user_id),
            IntegrationConnectInitiated(integration_id=integration_id, source="connect_link"),
        )
        log.set(outcome="redirect")
        response = RedirectResponse(url=result.redirect_url, status_code=status.HTTP_303_SEE_OTHER)
        path = COMPOSIO_CALLBACK_PATH
        if resolved.managed_by == MANAGED_BY_MCP:
            path = MCP_OAUTH_CALLBACK_PATH
            nonce = await bind_oauth_state_to_browser(oauth_state_token(result.redirect_url))
        _bind_to_this_browser(
            request, response, integration_id=integration_id, nonce=nonce, path=path
        )
        return response

    log.set(outcome="error")
    return _connect_link_error("could_not_start")
