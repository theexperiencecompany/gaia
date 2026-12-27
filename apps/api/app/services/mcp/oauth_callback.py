"""What the MCP OAuth callback does once the route has parsed the redirect.

The route owns the redirect URLs; this module owns the provider-error
recovery, the code exchange and the bookkeeping that follows it.
"""

from dataclasses import dataclass

from app.constants.log_tags import LogTag
from app.db.repositories.user_integrations import user_integration_repository
from app.services.analytics_service import capture
from app.services.integrations.user_integration_status import reconnect_or_unknown
from app.services.integrations.user_integrations import invalidate_user_integration_caches
from app.services.mcp.mcp_client import MCPClient
from app.services.mcp.mcp_oauth import build_scope_retry_url, handle_oauth_callback
from shared.py.analytics import UserId
from shared.py.analytics.catalog.integrations import IntegrationConnected
from shared.py.wide_events import log

KNOWN_OAUTH_ERRORS = frozenset(
    {
        "access_denied",
        "invalid_request",
        "unauthorized_client",
        "unsupported_response_type",
        "invalid_scope",
        "server_error",
        "temporarily_unavailable",
    }
)


@dataclass(frozen=True)
class ScopeRetry:
    """The provider rejected a scope; send the browser back through authorization."""

    url: str


@dataclass(frozen=True)
class ProviderError:
    """The provider's OAuth error, as the code the frontend displays."""

    code: str


async def resolve_provider_error(
    client: MCPClient,
    *,
    integration_id: str,
    redirect_uri: str,
    redirect_path: str,
    error: str,
    error_description: str | None,
) -> ScopeRetry | ProviderError:
    """Retry a rejected scope, else map the provider's error to a user-facing code."""
    log.warning(
        f"{LogTag.MCP} OAuth error returned by provider",
        integration_id=integration_id,
        oauth_error=error,
        oauth_error_description=error_description,
    )
    # Some servers advertise scopes a dynamically registered client can't request
    # (e.g. agentmail's "user:org:read"); drop the rejected scope and retry.
    # Best-effort: a Redis/discovery failure here must not turn this into a 500.
    if error == "invalid_scope":
        try:
            retry_url = await build_scope_retry_url(
                client.token_store, integration_id, error_description, redirect_uri, redirect_path
            )
            if retry_url:
                return ScopeRetry(url=retry_url)
        except Exception as retry_err:
            log.warning(
                f"{LogTag.MCP} Scope retry URL build failed",
                integration_id=integration_id,
                error_type=type(retry_err).__name__,
            )
    try:
        await client.token_store.clear_excluded_scopes(integration_id)
    except Exception as clear_err:
        log.warning(
            f"{LogTag.MCP} Failed to clear excluded scopes",
            integration_id=integration_id,
            error_type=type(clear_err).__name__,
        )
    if error == "server_error":
        return ProviderError(code="oauth_server_error")
    if error in KNOWN_OAUTH_ERRORS:
        return ProviderError(code=error)
    return ProviderError(code="authorization_failed")


def sanitized_error_code(exc: Exception) -> str:
    """Return a generic code for the redirect instead of the raw exception message."""
    message = str(exc).lower()
    if "state" in message:
        return "invalid_state"
    if "token" in message:
        return "token_exchange_failed"
    if "discovery" in message:
        return "discovery_failed"
    return "connection_failed"


async def complete_oauth(
    client: MCPClient,
    *,
    user_id: str,
    integration_id: str,
    code: str,
    state_token: str,
    redirect_uri: str,
    response_issuer: str | None,
) -> None:
    """Exchange the code, then dispatch the full connect to the background."""
    is_reconnect = await reconnect_or_unknown(
        user_integration_repository.has_connected_before(user_id, integration_id), integration_id
    )
    # handle_oauth_callback stores tokens, flips status, and dispatches the full
    # connect (handshake + tools/list + schema conversion + indexing) in the
    # background — the redirect fires in ~1-2s instead of 8-29s.
    await handle_oauth_callback(
        client.token_store,
        integration_id=integration_id,
        code=code,
        state=state_token,
        redirect_uri=redirect_uri,
        connect_after_oauth=client.connect_after_oauth,
        response_issuer=response_issuer,
    )
    # OAuth succeeded — clear any scope exclusions accumulated during retries.
    # Best-effort: a Redis hiccup must not turn a successful connect into an
    # error redirect (a stale exclusion entry expires on its own).
    try:
        await client.token_store.clear_excluded_scopes(integration_id)
    except Exception as clear_err:
        log.warning(
            f"{LogTag.MCP} Failed to clear excluded scopes after OAuth success",
            integration_id=integration_id,
            error_type=type(clear_err).__name__,
        )
    await invalidate_user_integration_caches(user_id)
    capture(
        UserId(user_id),
        IntegrationConnected(
            integration_id=integration_id, connection_method="oauth", is_reconnect=is_reconnect
        ),
    )
