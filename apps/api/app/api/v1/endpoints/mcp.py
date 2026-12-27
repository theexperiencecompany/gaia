"""
MCP Integration API Routes.

Handles MCP OAuth callbacks and connection testing.
Connection/disconnection is handled by the unified /integrations endpoints.
"""

from dataclasses import dataclass
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import RedirectResponse

from app.api.v1.dependencies.oauth_dependencies import get_current_user, get_optional_user
from app.constants.auth import MOBILE_CONNECT_RETURN_PATH
from app.constants.log_tags import LogTag
from app.helpers.mcp_helpers import (
    get_frontend_url,
    get_mcp_oauth_redirect_uri,
)
from app.models.mcp_config import McpProbeResult
from app.models.user_models import AuthenticatedUser
from app.schemas.errors import error_responses
from app.schemas.mcp import MCPConnectionTestResponse
from app.services.analytics_service import capture
from app.services.integrations.integration_resolver import (
    IntegrationResolver,
    can_user_access_integration,
)
from app.services.integrations.user_integrations import invalidate_user_integration_caches
from app.services.mcp.mcp_client import get_mcp_client
from app.services.mcp.mcp_oauth import build_oauth_auth_url
from app.services.mcp.mcp_token_store import (
    oauth_browser_cookie,
    oauth_state_bound_to_browser,
    resolve_oauth_state_owner,
)
from app.services.mcp.oauth_callback import (
    ScopeRetry,
    complete_oauth,
    resolve_provider_error,
    sanitized_error_code,
)
from app.services.oauth.connect_finish import (
    HandedBack,
    McpGrant,
    finished_by_starter,
    hand_back,
    note_unrecognised,
)
from app.services.oauth.oauth_state_service import connect_return_url, is_safe_redirect_path
from shared.py.analytics import UserId
from shared.py.analytics.catalog.integrations import McpConnectionTested
from shared.py.wide_events import McpContext, log

router = APIRouter()

_INTEGRATIONS_PATH = "/integrations"


@router.post(
    "/test/{integration_id}",
    response_model_exclude_none=True,
    responses=error_responses({400: "User ID not found", 404: "Integration not found"}),
)
async def test_mcp_connection(
    integration_id: str,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
) -> MCPConnectionTestResponse:
    """
    Test connection to an MCP server.

    Probes the server and returns auth requirements.
    Can be used to retry failed connections.
    """
    user_id = user.user_id
    log.set(
        user={"id": user_id},
        operation="test_mcp_connection",
        mcp=McpContext(operation="health", server_id=integration_id),
    )

    client = await get_mcp_client(user_id=str(user_id))

    # Get server URL using IntegrationResolver
    resolved = await IntegrationResolver.resolve(integration_id)
    if not resolved or not resolved.mcp_config:
        raise HTTPException(status_code=404, detail="Integration not found")
    if not await can_user_access_integration(resolved, str(user_id)):
        raise HTTPException(status_code=404, detail="Integration not found")

    server_url = resolved.mcp_config.server_url

    probe_result: McpProbeResult = await client.probe_connection(server_url)
    log.set(
        probe={
            "requires_auth": probe_result.get("requires_auth", False),
            "has_error": bool(probe_result.get("error")),
        }
    )

    probe_error = probe_result.get("error")
    if probe_error:
        log.set(outcome="failed")
        log.set_ns("mcp", success=False)
        capture(UserId(user_id), McpConnectionTested(status="failed"))
        return MCPConnectionTestResponse(status="failed", error=probe_error)

    if not probe_result.get("requires_auth"):
        # Try to connect
        try:
            tools = await client.connect(integration_id)
            # Note: status update now handled in connect()
            await invalidate_user_integration_caches(str(user_id))
            log.set(outcome="connected")
            log.set_ns(
                "mcp",
                operation="connect",
                success=True,
                tools_count=len(tools) if tools else 0,
            )
            capture(
                UserId(user_id),
                McpConnectionTested(status="connected", tools_count=len(tools) if tools else 0),
            )
            return MCPConnectionTestResponse(
                status="connected", tools_count=len(tools) if tools else 0
            )
        except Exception as e:
            log.set(outcome="failed")
            log.set_ns(
                "mcp",
                operation="connect",
                success=False,
                error_type=type(e).__name__,
            )
            capture(UserId(user_id), McpConnectionTested(status="failed"))
            return MCPConnectionTestResponse(status="failed", error=str(e))

    # OAuth required - record the discovered auth requirements
    auth_type = probe_result.get("auth_type", "oauth")
    await client.update_integration_auth_status(
        integration_id, requires_auth=True, auth_type=auth_type
    )

    try:
        auth_url = await build_oauth_auth_url(
            client.token_store,
            integration_id=integration_id,
            redirect_uri=get_mcp_oauth_redirect_uri(),
            redirect_path=_INTEGRATIONS_PATH,
        )
        log.set(outcome="requires_oauth")
        capture(UserId(user_id), McpConnectionTested(status="requires_oauth"))
        return MCPConnectionTestResponse(status="requires_oauth", oauth_url=auth_url)
    except Exception as e:
        log.error(
            f"{LogTag.MCP} OAuth URL build failed",
            integration_id=integration_id,
            user_id=user_id,
            error_type=type(e).__name__,
            error=str(e),
        )
        return MCPConnectionTestResponse(status="failed", error=str(e))


@dataclass(frozen=True, kw_only=True)
class _McpCallback:
    """Where one OAuth callback came from and where it sends the browser next."""

    integration_id: str
    redirect_path: str
    frontend_url: str

    def failure(self, error: str) -> str:
        return (
            f"{connect_return_url(self.frontend_url, self.redirect_path)}"
            f"?id={self.integration_id}&status=failed&error={error}"
        )


@router.get("/oauth/callback", response_class=RedirectResponse)
async def mcp_oauth_callback(
    request: Request,
    state: Annotated[str, Query()],
    user: Annotated[AuthenticatedUser | None, Depends(get_optional_user)],
    code: Annotated[str | None, Query()] = None,  # Optional - may be missing if error
    error: Annotated[str | None, Query()] = None,  # OAuth error code
    error_description: Annotated[str | None, Query()] = None,  # OAuth error description
    iss: Annotated[str | None, Query()] = None,  # The answering authorization server (RFC 9207)
) -> RedirectResponse:
    """Handle OAuth callback from MCP server, for the user its state was minted for.

    The flow must come back to a browser that started it: one signed in as that user, or, with
    no session, the one their connect link was opened in. The phone's is neither, so its sign-in is
    handed to the app.
    Handles both success (with code) and error responses from OAuth server.
    """
    log.set(operation="mcp_oauth_callback")

    frontend_url = get_frontend_url()

    # Parse state: "token:integration_id:redirect_path"
    parts = state.split(":", 2)
    if len(parts) < 2:
        log.error(f"{LogTag.MCP} Failed to parse OAuth state", error_type="invalid_state_format")
        return RedirectResponse(
            url=f"{frontend_url}/integrations?status=failed&error=invalid_state"
        )
    state_token = parts[0]
    integration_id = parts[1]
    redirect_path = parts[2] if len(parts) > 2 else _INTEGRATIONS_PATH
    if not is_safe_redirect_path(redirect_path):
        redirect_path = _INTEGRATIONS_PATH
    log.set(mcp=McpContext(operation="connect", server_id=integration_id))

    callback = _McpCallback(
        integration_id=integration_id,
        redirect_path=redirect_path,
        frontend_url=frontend_url,
    )
    user_id = await resolve_oauth_state_owner(state_token, integration_id)
    if user_id is None:
        log.warning(
            f"{LogTag.MCP} OAuth callback state has no owner for this integration",
            integration_id=integration_id,
        )
        return RedirectResponse(url=callback.failure("expired_state"))
    # Without this, a provider link someone else started would attach the clicker's account to theirs.
    opened_link = await oauth_state_bound_to_browser(
        state_token, request.cookies.get(oauth_browser_cookie(integration_id))
    )
    started_here = finished_by_starter(user_id, user, opened_link=opened_link)
    from_phone = redirect_path == MOBILE_CONNECT_RETURN_PATH
    if not started_here and not from_phone:
        note_unrecognised(
            entry="browser",
            integration_id=integration_id,
            signed_in=user is not None,
            refused=True,
        )
        return RedirectResponse(url=callback.failure("wrong_browser"))
    log.set(user={"id": user_id})

    client = await get_mcp_client(user_id=user_id)
    redirect_uri = get_mcp_oauth_redirect_uri()

    if error:
        outcome = await resolve_provider_error(
            client,
            integration_id=integration_id,
            redirect_uri=redirect_uri,
            redirect_path=redirect_path,
            error=error,
            error_description=error_description,
        )
        return RedirectResponse(
            url=outcome.url if isinstance(outcome, ScopeRetry) else callback.failure(outcome.code)
        )

    # Validate code is present (required for success case)
    if not code:
        log.error(f"{LogTag.MCP} OAuth callback missing code", integration_id=integration_id)
        return RedirectResponse(url=callback.failure("missing_code"))

    if not started_here:
        held = HandedBack(
            user_id=user_id,
            integration_id=integration_id,
            grant=McpGrant(state=state_token, code=code, iss=iss),
        )
        return RedirectResponse(url=await hand_back(held))

    # Resolve integration name for the frontend toast
    resolved = await IntegrationResolver.resolve(integration_id)
    integration_name = resolved.name if resolved else integration_id

    log.set_ns("mcp", server_name=integration_name)
    log.info(
        f"{LogTag.MCP} mcp_oauth_callback: starting handle_oauth_callback",
        integration_id=integration_id,
        user_id=user_id,
    )
    try:
        await complete_oauth(
            client,
            user_id=user_id,
            integration_id=integration_id,
            code=code,
            state_token=state_token,
            redirect_uri=redirect_uri,
            response_issuer=iss,
        )
    except Exception as e:
        log.set(outcome="failed")
        log.set_ns("mcp", success=False, error_type=type(e).__name__)
        log.error(
            f"{LogTag.MCP} mcp_oauth_callback failed",
            integration_id=integration_id,
            user_id=user_id,
            error_type=type(e).__name__,
        )
        return RedirectResponse(url=callback.failure(sanitized_error_code(e)))

    log.audit("mcp integration connected via oauth", actor=str(user_id), resource=integration_id)
    log.set(outcome="connected")
    log.set_ns("mcp", success=True)
    log.info(
        f"{LogTag.MCP} mcp_oauth_callback: OAuth complete; connect dispatched to background, redirecting now",
        integration_id=integration_id,
        user_id=user_id,
    )
    return RedirectResponse(
        url=f"{connect_return_url(frontend_url, redirect_path)}"
        f"?id={integration_id}&status=connected&name={quote(integration_name)}"
    )
