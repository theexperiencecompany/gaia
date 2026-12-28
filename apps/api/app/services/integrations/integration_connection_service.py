"""Integration connection service - handles connect/disconnect logic."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import TypedDict, Unpack

from mcp_use.client.exceptions import OAuthAuthenticationError
from pydantic import BaseModel, ConfigDict

from app.config.oauth_config import (
    CatalogCached,
    all_integrations,
    get_integration_by_id,
)
from app.config.settings import settings
from app.constants.connectors import MANAGED_BY_CONNECTOR
from app.constants.integrations import (
    MAX_ACCOUNTS_PER_INTEGRATION,
    NOT_SET_UP_ON_INSTANCE,
    IntegrationStatus,
)
from app.constants.log_tags import LogTag
from app.db.repositories.errors import RepositoryError
from app.db.unit_of_work import unit_of_work
from app.helpers.mcp_helpers import get_mcp_oauth_redirect_uri
from app.models.connector_cards import (
    ConnectorCardInfo,
)
from app.models.integration_models import IntegrationAccount, UserIntegrationDocument
from app.models.integrations.composio import ComposioConnectLink
from app.models.mcp_config import McpAuthChallenge, McpProbeResult
from app.models.oauth_models import ConnectStart, ManagedBy
from app.schemas.integrations.responses import (
    ConnectIntegrationResponse,
    IntegrationConfigItem,
    IntegrationsConfigResponse,
    IntegrationSuccessResponse,
)
from app.services.composio.auth_config_resolver import auth_config_id_for
from app.services.composio.composio_service import get_composio_service
from app.services.composio.error_detail import AuthConfigNotFoundError, composio_error_fields
from app.services.connect_link_service import build_connect_link_url
from app.services.connectors.connect import connect_connector, disconnect_connector
from app.services.integrations.custom_crud import delete_custom_integration
from app.services.integrations.hook_registry import emit_disconnected
from app.services.integrations.integration_accounts import at_account_limit, get_account_record
from app.services.integrations.integration_resolver import (
    IntegrationResolver,
    ResolvedIntegration,
    can_user_access_integration,
)
from app.services.integrations.user_integration_status import (
    update_user_integration_status,
)
from app.services.integrations.user_integrations import (
    invalidate_user_integration_caches,
    remove_user_integration,
)
from app.services.integrations_fs import schedule_user_integrations_sync
from app.services.mcp.mcp_client import MCPClient, get_mcp_client
from app.services.mcp.mcp_oauth import build_oauth_auth_url
from app.services.mcp.mcp_token_store import MCPTokenStore
from app.services.oauth.oauth_state_service import (
    attach_connected_account,
    create_oauth_state,
    is_safe_redirect_path,
)
from app.utils.url_safety import CredentialsNeedHttpsError, assert_may_carry_credentials
from shared.py.wide_events import log


class _CustomIntegrationOwner(BaseModel):
    """The ``IntegrationResolver.custom_doc`` key a disconnect reads: who created it."""

    model_config = ConfigDict(extra="ignore")

    created_by: str | None = None


@CatalogCached
def build_integrations_config() -> IntegrationsConfigResponse:
    """Build cached integrations configuration response."""
    integration_configs = []
    for integration in all_integrations():
        if integration.managed_by == "internal":
            continue

        integration_configs.append(
            IntegrationConfigItem(
                id=integration.id,
                name=integration.name,
                description=integration.description,
                category=integration.category,
                provider=integration.provider,
                available=integration.available,
                is_special=integration.is_special,
                display_priority=integration.display_priority,
                included_integrations=integration.included_integrations,
                is_featured=integration.is_featured,
                managed_by=integration.managed_by,
                auth_type=integration.auth_type,
                requires_auth=integration.requires_auth,
                slug=integration.id,  # Platform integrations use ID as slug
                origin=integration.origin,
                icon_url=integration.icon_url,
                connector=(
                    ConnectorCardInfo.from_spec(integration.connector_config, from_catalog=True)
                    if integration.connector_config
                    else None
                ),
            )
        )
    return IntegrationsConfigResponse(integrations=integration_configs)


async def _redirect_to_connect_link(
    user_id: str, integration_id: str, integration_name: str, account_id: str | None = None
) -> ConnectIntegrationResponse:
    """Answer with a connect link: the browser that opens it starts the sign-in, so it may finish it."""
    link = await build_connect_link_url(user_id, integration_id, account_id)
    if link is None:
        return ConnectIntegrationResponse(
            status="error",
            integration_id=integration_id,
            name=integration_name,
            error=connect_failure_copy(integration_name),
        )
    log.set(integration={"provider": integration_name, "status": "connect_link"})
    return ConnectIntegrationResponse(
        status="redirect",
        integration_id=integration_id,
        name=integration_name,
        redirect_url=link,
    )


async def _redirect_to_oauth(
    mcp_client: MCPClient,
    integration_id: str,
    integration_name: str,
    redirect_path: str,
    challenge_data: McpAuthChallenge | None = None,
) -> ConnectIntegrationResponse:
    """Build the provider OAuth URL and wrap it in a redirect response."""
    auth_url = await build_oauth_auth_url(
        mcp_client.token_store,
        integration_id=integration_id,
        redirect_uri=get_mcp_oauth_redirect_uri(),
        redirect_path=redirect_path,
        challenge_data=challenge_data,
    )
    log.set(
        integration={
            "provider": integration_name,
            "action": "connect_mcp",
            "status": "redirect",
            "auth_type": "oauth",
        }
    )
    return ConnectIntegrationResponse(
        status="redirect",
        integration_id=integration_id,
        name=integration_name,
        redirect_url=auth_url,
        message="OAuth authentication required",
    )


@dataclass(frozen=True)
class _McpConnectTarget:
    """The user and MCP integration one connect attempt is for."""

    user_id: str
    integration_id: str
    integration_name: str
    redirect_path: str
    is_platform: bool
    through_link: bool = False


async def _handle_auth_required(
    target: _McpConnectTarget,
    mcp_client: MCPClient,
    *,
    detected_auth_type: str | None,
    probe_result: McpProbeResult | None,
) -> ConnectIntegrationResponse:
    """Return bearer_required for bearer servers; everything else gets the OAuth redirect."""
    if not target.is_platform:
        await update_user_integration_status(
            target.user_id, target.integration_id, IntegrationStatus.CREATED
        )

    if detected_auth_type == "bearer":
        return ConnectIntegrationResponse(
            status="error",
            integration_id=target.integration_id,
            name=target.integration_name,
            error="bearer_required",
            message="This integration requires an API key.",
        )

    if target.through_link:
        return await _redirect_to_connect_link(
            target.user_id, target.integration_id, target.integration_name
        )
    # WWW-Authenticate challenge lives under `oauth_challenge`, not top-level —
    # passing the whole result dropped `initial_scope` and re-fetched the PRM.
    return await _redirect_to_oauth(
        mcp_client,
        target.integration_id,
        target.integration_name,
        target.redirect_path,
        challenge_data=probe_result.get("oauth_challenge") if probe_result else None,
    )


def connect_failure_copy(integration_name: str) -> str:
    """User-facing copy for a failed connect; the provider's exception text stays in the logs."""
    return f"Couldn't connect {integration_name}. Please try again."


async def _handle_connect_failure(
    target: _McpConnectTarget, error: Exception
) -> ConnectIntegrationResponse:
    """Surface a connection failure as a structured error, never a 500."""
    if not target.is_platform:
        await update_user_integration_status(
            target.user_id, target.integration_id, IntegrationStatus.CREATED
        )
    log.warning(
        f"{LogTag.INTEGRATION} MCP connection failed for",
        integration_id=target.integration_id,
        error=error,
        user_id=target.user_id,
    )
    log.set(
        integration={
            "provider": target.integration_name,
            "action": "connect_mcp",
            "status": "error",
        }
    )
    return ConnectIntegrationResponse(
        status="error",
        integration_id=target.integration_id,
        name=target.integration_name,
        error=connect_failure_copy(target.integration_name),
        message="Connection failed",
    )


async def _refuse_plain_http_credentials(
    target: _McpConnectTarget, server_url: str | None
) -> ConnectIntegrationResponse | None:
    """Return the error a sign-in over plain http to a public host gets, or None when it may go ahead."""
    if server_url is None:
        return None
    try:
        await assert_may_carry_credentials(server_url)
    except CredentialsNeedHttpsError as e:
        log.set(
            integration={
                "provider": target.integration_name,
                "action": "connect_mcp",
                "status": "error",
                "error_type": type(e).__name__,
            }
        )
        return ConnectIntegrationResponse(
            status="error",
            integration_id=target.integration_id,
            name=target.integration_name,
            error=str(e),
            message="This server needs an https:// URL to sign in.",
        )
    return None


class McpConnectOptions(TypedDict, total=False):
    """Optional connect_mcp_integration() inputs; is_platform and through_link default to False."""

    server_url: str | None
    is_platform: bool
    probe_result: McpProbeResult | None
    bearer_token: str | None
    through_link: bool


async def connect_mcp_integration(
    user_id: str,
    integration_id: str,
    integration_name: str,
    requires_auth: bool,
    redirect_path: str,
    **options: Unpack[McpConnectOptions],
) -> ConnectIntegrationResponse:
    """Handle MCP integration connection."""
    server_url = options.get("server_url")
    probe_result: McpProbeResult | None = options.get("probe_result")
    bearer_token = options.get("bearer_token")
    target = _McpConnectTarget(
        user_id=user_id,
        integration_id=integration_id,
        integration_name=integration_name,
        redirect_path=redirect_path,
        is_platform=options.get("is_platform", False),  # pragma: no mutate — only read as `not`
        through_link=options.get("through_link", False),  # pragma: no mutate — only read as truthy
    )
    log.set(integration={"provider": integration_name, "action": "connect_mcp"})
    mcp_client = await get_mcp_client(user_id=user_id)

    # Bearer token flow - store and connect directly
    if bearer_token:
        if refused := await _refuse_plain_http_credentials(target, server_url):
            return refused
        return await _connect_with_bearer_token(target, bearer_token, mcp_client)

    # Use provided probe_result or perform probe if needed
    if server_url and not requires_auth and probe_result is None:
        probe_result = await mcp_client.probe_connection(server_url)

    # Check if probe detected auth requirement
    detected_auth_type: str | None = None
    if probe_result and not requires_auth and probe_result.get("requires_auth"):
        detected_auth_type = probe_result.get("auth_type", "oauth")
        await mcp_client.update_integration_auth_status(
            integration_id, requires_auth=True, auth_type=detected_auth_type
        )
        requires_auth = True

    if requires_auth:
        if refused := await _refuse_plain_http_credentials(target, server_url):
            return refused
        return await _handle_auth_required(
            target, mcp_client, detected_auth_type=detected_auth_type, probe_result=probe_result
        )

    try:
        tools = await mcp_client.connect(integration_id)
    except OAuthAuthenticationError:
        # mcp-use only learned auth was needed at connect time — route to OAuth.
        return await _handle_auth_required(
            target, mcp_client, detected_auth_type=None, probe_result=None
        )
    except Exception as e:
        return await _handle_connect_failure(target, e)

    tools_count = len(tools) if tools else 0
    await invalidate_user_integration_caches(user_id)

    log.set(
        integration={
            "provider": integration_name,
            "action": "connect_mcp",
            "status": "connected",
            "auth_type": "bearer" if bearer_token else "none",
            "tools_count": tools_count,
        }
    )
    return ConnectIntegrationResponse(
        status="connected",
        integration_id=integration_id,
        name=integration_name,
        tools_count=tools_count,
        message="Integration connected successfully",
    )


@unit_of_work
async def _roll_back_connect(
    token_store: MCPTokenStore, target: _McpConnectTarget, error: Exception
) -> ConnectIntegrationResponse:
    """Clean up the stored credentials of a failed connect and record the failure, together."""
    await token_store.delete_credentials(target.integration_id)
    return await _handle_connect_failure(target, error)


async def _connect_with_bearer_token(
    target: _McpConnectTarget,
    bearer_token: str,
    mcp_client: MCPClient,
) -> ConnectIntegrationResponse:
    """Store bearer token and attempt connection."""
    token_store = MCPTokenStore(target.user_id)
    await token_store.store_bearer_token(target.integration_id, bearer_token)
    log.set(integration={"auth_type": "bearer"})

    try:
        tools = await mcp_client.connect(target.integration_id)
    except Exception as e:
        # Rollback: clean up stored credentials on connection failure
        failed = await _roll_back_connect(token_store, target, e)
        await invalidate_user_integration_caches(target.user_id)
        return failed
    # Busts the full per-user integration cache set (status + tools:user:*).
    await update_user_integration_status(
        target.user_id, target.integration_id, IntegrationStatus.CONNECTED
    )

    tools_count = len(tools) if tools else 0
    log.set(
        integration={
            "provider": target.integration_name,
            "action": "connect_mcp",
            "status": "connected",
            "tools_count": tools_count,
        }
    )
    return ConnectIntegrationResponse(
        status="connected",
        integration_id=target.integration_id,
        name=target.integration_name,
        tools_count=tools_count,
        message="Integration connected successfully",
    )


def _composio_connect_target(
    record: UserIntegrationDocument | None,
    integration_name: str,
    reconnect_account_id: str,
) -> IntegrationAccount | str | None:
    """Return the expired account to sign back in, None for a new one, or why the connect is refused."""
    if not reconnect_account_id:
        if at_account_limit(record):
            return (
                f"You can connect up to {MAX_ACCOUNTS_PER_INTEGRATION} {integration_name} "
                "accounts. Remove one to add another."
            )
        return None
    account = record.find_account(reconnect_account_id) if record else None
    if account is None:
        return f"That {integration_name} account is no longer connected. Add it again instead."
    if account.status == IntegrationStatus.CONNECTED:
        return f"{account.display_name} is already connected."
    return account


async def connect_composio_integration(
    user_id: str,
    integration_id: str,
    integration_name: str,
    provider: str,
    redirect_path: str,
    start: ConnectStart | None = None,
) -> ConnectIntegrationResponse:
    """Start a Composio sign-in: a new account, or a fresh one for an expired account in place."""
    log.set(integration={"provider": provider, "action": "connect_composio"})
    integration = get_integration_by_id(integration_id)
    if integration is None or await auth_config_id_for(integration) is None:
        log.set(integration={"provider": provider, "status": "not_set_up"})
        return ConnectIntegrationResponse(
            status="error",
            integration_id=integration_id,
            name=integration_name,
            error=f"{integration_name} {NOT_SET_UP_ON_INSTANCE}",
        )
    composio_service = get_composio_service()

    start = start or ConnectStart()
    record = await get_account_record(user_id, integration_id)
    target = _composio_connect_target(record, integration_name, start.replaces_account_id)
    if isinstance(target, str):
        return ConnectIntegrationResponse(
            status="error", integration_id=integration_id, name=integration_name, error=target
        )
    if start.through_link:
        return await _redirect_to_connect_link(
            user_id, integration_id, integration_name, target.id if target else None
        )

    state_token = await create_oauth_state(
        user_id=user_id,
        redirect_path=redirect_path,
        integration_id=integration_id,
        start=start,
    )

    connect_link: ComposioConnectLink
    if target is not None and not settings.CONNECT_STARTER_CHECK:
        # Same Composio account, live again the moment it is signed in, before the callback.
        connect_link = await composio_service.reauthorize_account(
            target.connected_account_id, state_token
        )
    else:
        # Adding a further account must not demote a working integration to pending.
        if record is None or not record.accounts:
            await update_user_integration_status(user_id, integration_id, IntegrationStatus.CREATED)
        connect_link = await composio_service.connect_account(
            provider, user_id, state_token=state_token
        )
    # Composio mints the account before the user authorizes it, and the hosted
    # Connect Link redirects back without naming it.
    await attach_connected_account(state_token, connect_link["connection_id"])

    log.set(
        integration={
            "provider": provider,
            "action": "connect_composio",
            "managed_by": "composio",
            "auth_type": "oauth2",
            "status": "redirect",
            "reconnect_account": target is not None,
        }
    )
    return ConnectIntegrationResponse(
        status="redirect",
        integration_id=integration_id,
        name=integration_name,
        redirect_url=connect_link["redirect_url"],
        message="OAuth authentication required",
    )


def _connect_error(resolved: ResolvedIntegration, message: str) -> ConnectIntegrationResponse:
    return ConnectIntegrationResponse(
        status="error", integration_id=resolved.integration_id, name=resolved.name, error=message
    )


async def _connect_refusal(resolved: ResolvedIntegration, user_id: str) -> str | None:
    """Why this user cannot start connecting the integration at all; None when they can."""
    if not await can_user_access_integration(resolved, user_id):
        return f"Integration {resolved.integration_id} is not accessible"
    platform = resolved.platform_integration
    if resolved.source == "platform" and platform and not platform.available:
        return f"Integration {resolved.integration_id} is not available yet"
    return None


async def _start_connect(
    user_id: str,
    resolved: ResolvedIntegration,
    *,
    redirect_path: str,
    bearer_token: str | None,
    connector_fields: Mapping[str, str] | None,
    start: ConnectStart | None,
) -> ConnectIntegrationResponse:
    """Start the connect flow of the integration's kind."""
    integration_id = resolved.integration_id
    if resolved.managed_by == "mcp":
        return await connect_mcp_integration(
            user_id=user_id,
            integration_id=integration_id,
            integration_name=resolved.name,
            requires_auth=resolved.requires_auth,
            redirect_path=redirect_path,
            server_url=resolved.mcp_config.server_url if resolved.mcp_config else None,
            is_platform=resolved.source == "platform",
            bearer_token=bearer_token,
            through_link=start is not None and start.through_link,
        )
    if resolved.managed_by == "composio":
        provider = resolved.platform_integration.provider if resolved.platform_integration else None
        if not provider:
            return _connect_error(resolved, "Provider not configured")
        return await connect_composio_integration(
            user_id=user_id,
            integration_id=integration_id,
            integration_name=resolved.name,
            provider=provider,
            redirect_path=redirect_path,
            start=start,
        )
    if resolved.managed_by == MANAGED_BY_CONNECTOR:
        return await connect_connector(user_id, integration_id, connector_fields)
    return _connect_error(resolved, f"Unsupported integration type: {resolved.managed_by}")


async def initiate_integration_connection(
    user_id: str,
    resolved: ResolvedIntegration,
    *,
    redirect_path: str = "/integrations",
    bearer_token: str | None = None,
    connector_fields: Mapping[str, str] | None = None,
    start: ConnectStart | None = None,
) -> ConnectIntegrationResponse:
    """Start a resolved integration's connect flow; shared by POST /connect and /connect-link.

    A raised failure is logged with the provider's text and answered with connect_failure_copy.
    """
    integration_id = resolved.integration_id
    refusal = await _connect_refusal(resolved, user_id)
    if refusal is not None:
        return _connect_error(resolved, refusal)
    try:
        return await _start_connect(
            user_id,
            resolved,
            redirect_path=redirect_path
            if is_safe_redirect_path(redirect_path)
            else "/integrations",
            bearer_token=bearer_token,
            connector_fields=connector_fields,
            start=start,
        )
    except AuthConfigNotFoundError as e:
        log.error(
            f"{LogTag.INTEGRATION} Integration has no auth config in this Composio project",
            integration_id=integration_id,
            auth_config_id=e.auth_config_id,
            user_id=user_id,
        )
        log.set(integration={"id": integration_id, "status": "not_set_up"})
        return _connect_error(resolved, f"{resolved.name} {NOT_SET_UP_ON_INSTANCE}")
    except Exception as e:
        log.error(
            f"{LogTag.INTEGRATION} Failed to initiate connection",
            integration_id=integration_id,
            user_id=user_id,
            **composio_error_fields(e),
        )
        log.set(integration={"id": integration_id, "status": "error"})
        return _connect_error(resolved, connect_failure_copy(resolved.name))


async def disconnect_integration(user_id: str, integration_id: str) -> IntegrationSuccessResponse:
    """Disconnect an integration for the user."""
    log.set(integration={"provider": integration_id, "action": "disconnect"})
    resolved = await IntegrationResolver.resolve_for_user(integration_id, user_id)
    if not resolved:
        raise ValueError(f"Integration {integration_id} not found")

    if resolved.managed_by == MANAGED_BY_CONNECTOR:
        # A catalog one lists without a record; nobody can add a withdrawn one again; a custom one stays.
        await disconnect_connector(
            user_id,
            integration_id,
            remove=resolved.source == "platform" or resolved.no_longer_published,
        )

    elif resolved.source == "custom":
        mcp_client = await get_mcp_client(user_id=user_id)
        await mcp_client.disconnect(integration_id)
        await remove_user_integration(user_id, integration_id)
        owner = _CustomIntegrationOwner.model_validate(resolved.custom_doc or {})
        if owner.created_by == user_id:
            await delete_custom_integration(user_id, integration_id)

    elif resolved.managed_by == "composio":
        composio_service = get_composio_service()
        provider = resolved.platform_integration.provider if resolved.platform_integration else None
        if not provider:
            raise ValueError(f"Provider not configured for {integration_id}")
        await composio_service.delete_all_connected_accounts(user_id=user_id, provider=provider)

    elif resolved.managed_by == "mcp":
        mcp_client = await get_mcp_client(user_id=user_id)
        await mcp_client.disconnect(integration_id)
        await remove_user_integration(user_id, integration_id)

    else:
        raise ValueError(f"Integration {integration_id} disconnect not supported")

    await _invalidate_caches(user_id, integration_id, resolved.managed_by)
    await emit_disconnected(user_id, integration_id)

    # Reflect the reduced connected set in the user's workspace VFS.
    schedule_user_integrations_sync(user_id)

    log.set(
        integration={
            "provider": integration_id,
            "action": "disconnect",
            "managed_by": resolved.managed_by,
            "status": "disconnected",
        }
    )
    return IntegrationSuccessResponse(
        message=f"Successfully disconnected {resolved.name}",
        integration_id=integration_id,
    )


async def remove_from_workspace(user_id: str, integration_id: str) -> bool:
    """Remove an integration from the workspace, revoking its accounts first when it has any."""
    record = await get_account_record(user_id, integration_id)
    if record is None or not record.accounts:
        return await remove_user_integration(user_id, integration_id)
    await disconnect_integration(user_id, integration_id)
    # A disconnect keeps a custom integration's row to reconnect; removing it must not.
    await remove_user_integration(user_id, integration_id)
    return True


async def _invalidate_caches(user_id: str, integration_id: str, managed_by: ManagedBy) -> None:
    """Invalidate relevant caches after disconnect."""
    # Determine whether to delete record or set status to "created"
    if managed_by in ("mcp", MANAGED_BY_CONNECTOR):
        log.info(
            f"{LogTag.INTEGRATION} Disconnect already settled the record",
            integration_id=integration_id,
        )
    else:
        # Check if it's a platform integration (defined in oauth_config.py)
        # If get_integration_by_id returns a value, it's a platform integration
        platform_integration = get_integration_by_id(integration_id)
        if platform_integration:
            # Platform integrations: delete the record entirely
            try:
                await remove_user_integration(user_id, integration_id)
                log.info(
                    f"{LogTag.INTEGRATION} Removed platform integration record",
                    integration_id=integration_id,
                )
            except RepositoryError as e:
                log.warning(
                    f"{LogTag.INTEGRATION} Failed to remove integration record",
                    error=str(e),
                    error_type=type(e).__name__,
                    user_id=user_id,
                    integration_id=integration_id,
                )
        else:
            # Custom integrations: preserve in workspace by setting status to "created"
            try:
                await update_user_integration_status(
                    user_id, integration_id, IntegrationStatus.CREATED
                )
                log.info(
                    f"{LogTag.INTEGRATION} Updated status to 'created' for custom integration",
                    integration_id=integration_id,
                )
            except RepositoryError as e:
                log.warning(
                    f"{LogTag.INTEGRATION} Failed to update status",
                    error=str(e),
                    error_type=type(e).__name__,
                    user_id=user_id,
                    integration_id=integration_id,
                )

    # Bust the full per-user integration cache set AFTER the record mutation above,
    # so a cache hiccup can't leave the record stale. Best-effort (never raises).
    await invalidate_user_integration_caches(user_id)
