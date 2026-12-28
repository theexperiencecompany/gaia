"""Custom integration CRUD operations."""

import asyncio
from datetime import UTC, datetime
import uuid

from mcp_use.client.exceptions import OAuthAuthenticationError

from app.constants.device_bridge import DEVICE_CATEGORY
from app.constants.integrations import IntegrationStatus
from app.constants.log_tags import LogTag
from app.constants.public_pages import PublicPageDomain
from app.db.repositories.errors import AlreadyExistsError
from app.db.repositories.integrations import integration_repository
from app.db.repositories.mcp_credentials import mcp_credentials_repository
from app.db.repositories.user_integrations import user_integration_repository
from app.db.unit_of_work import unit_of_work
from app.db.vector.public_integration_store import remove_public_integration
from app.db.vector.tool_catalog import cleanup_integration_catalog
from app.helpers.integration_helpers import dedup_server_url_key
from app.helpers.mcp_helpers import get_mcp_oauth_redirect_uri
from app.models.integration_models import (
    CreateCustomIntegrationRequest,
    Integration,
    IntegrationUpdate,
    UpdateCustomIntegrationRequest,
)
from app.models.mcp_config import MCPConfig, McpProbeResult
from app.schemas.integrations.responses import CustomIntegrationConnectionResult
from app.services.analytics_service import capture
from app.services.device.device_service import (
    device_server_for_integration,
    forget_deleted_device_server,
)
from app.services.integrations.published_review_queue import queue_published_review
from app.services.integrations.user_integration_status import (
    update_user_integration_status,
)
from app.services.integrations.user_integrations import (
    add_user_integration,
    invalidate_integration_users_caches,
    invalidate_user_integration_caches,
    remove_user_integration,
)
from app.services.mcp.mcp_client import MCPClient, drop_local_sessions
from app.services.mcp.mcp_errors import DCRNotSupportedError, DCRRegistrationError
from app.services.mcp.mcp_oauth import build_oauth_auth_url
from app.services.mcp.mcp_token_store import (
    MCPTokenStore,
    delete_every_credential,
    delete_oauth_discovery,
)
from app.services.mcp.mcp_tools_service import invalidate_mcp_tools_cache
from app.services.public_pages import invalidate_public_pages
from app.utils.favicon_utils import fetch_favicon_from_url
from app.utils.mcp_oauth_utils import OAuthDiscoveryError, OAuthSecurityError
from app.utils.url_safety import CredentialsNeedHttpsError, assert_may_carry_credentials
from shared.py.analytics import UserId
from shared.py.analytics.catalog.integrations import IntegrationConnected
from shared.py.wide_events import log

#: OAuth discovery/DCR failures that are the remote server's policy, not a GAIA
#: fault: they warn (Loki, not Sentry High). A bare ValueError is internal and
#: deliberately absent, so it stays error-level.
_EXPECTED_OAUTH_DISCOVERY_ERRORS: tuple[type[Exception], ...] = (
    DCRRegistrationError,  # identified AS rejection (subclass of ValueError)
    OAuthAuthenticationError,
    DCRNotSupportedError,
    OAuthDiscoveryError,
    OAuthSecurityError,
)


async def create_custom_integration(
    user_id: str,
    request: CreateCustomIntegrationRequest,
    icon_url: str | None = None,
) -> Integration:
    """Create a custom MCP integration and its creator's user_integrations row in one unit.

    server_url keeps the exact user-provided path (servers differ on /mcp vs /mcp/); dedup
    runs on the normalized key. Of two concurrent creates for one URL, the per-creator
    unique index rejects the loser, which then returns the winner.
    """
    log.set(integration={"provider": request.name, "action": "create_custom_integration"})
    # uuid4 collision probability is negligible (~10^-36); no orphan check needed.
    integration_id = str(uuid.uuid4())

    integration = Integration(
        integration_id=integration_id,
        name=request.name,
        description=request.description or "",
        category=request.category,
        managed_by="mcp",
        source="custom",
        is_public=False,
        created_by=user_id,
        icon_url=icon_url,
        display_priority=0,
        is_featured=False,
        mcp_config=MCPConfig(
            server_url=request.server_url,
            server_url_normalized=dedup_server_url_key(request.server_url),
            requires_auth=request.requires_auth,
            auth_type=request.auth_type,
        ),
        created_at=datetime.now(UTC),
        published_at=None,
    )

    try:
        await insert_custom_integration(user_id, integration)
    except AlreadyExistsError:
        winner = await integration_repository.find_custom_by_server_url(request.server_url, user_id)
        if winner is None:
            raise
        log.info(
            f"{LogTag.INTEGRATION} Custom integration create raced; reusing winner",
            user_id=user_id,
            integration_id=winner.integration_id,
        )
        return winner
    return integration


@unit_of_work
async def insert_custom_integration(user_id: str, integration: Integration) -> None:
    """Store a new custom integration and add it to its creator's workspace, in one transaction.

    Raises AlreadyExistsError when the creator already holds its dedup key (a unique index).
    """
    await integration_repository.create(integration)
    await add_user_integration(
        user_id, integration.integration_id, initial_status=IntegrationStatus.CREATED
    )


async def _build_updated_mcp_config(
    request: UpdateCustomIntegrationRequest,
    doc: Integration,
) -> MCPConfig | None:
    """Merge server_url/auth changes onto the existing MCP config, or None if unchanged."""
    if not any([request.server_url, request.requires_auth, request.auth_type]):
        return None

    config_changes: dict[str, object] = {}
    if request.server_url is not None:
        config_changes["server_url"] = request.server_url
        # The dedup key tracks the URL: a path edit must re-key, or the row
        # keeps matching (and colliding on) its old address.
        config_changes["server_url_normalized"] = dedup_server_url_key(request.server_url)
    if request.requires_auth is not None:
        config_changes["requires_auth"] = request.requires_auth
    if request.auth_type is not None:
        config_changes["auth_type"] = request.auth_type
    updated = (
        doc.mcp_config.model_copy(update=config_changes)
        if doc.mcp_config
        else MCPConfig.model_validate(config_changes)
    )
    if updated.requires_auth:
        await assert_may_carry_credentials(updated.server_url)
    return updated


async def _forget_oauth_flows(integration_id: str, user_ids: list[str]) -> None:
    """Drop the discovered OAuth endpoints and the sign-ins the users have started but not finished."""
    await delete_oauth_discovery(integration_id)
    for user_id in user_ids:
        await MCPTokenStore(user_id).delete_oauth_state(integration_id)


async def _move_to_new_server(
    integration_id: str, user_id: str, old_server_url: str, update: IntegrationUpdate
) -> Integration | None:
    """Save an edit that changes the server URL, signing every user out so no credential reaches the new server."""
    user_ids = await user_integration_repository.user_ids_with_integration(integration_id)
    await _forget_oauth_flows(integration_id, user_ids)
    # Per user first: each delete waits for a token refresh in flight, which would store after it.
    for member_id in user_ids:
        await MCPTokenStore(member_id).delete_credentials(integration_id)

    @unit_of_work
    async def move() -> Integration | None:
        await delete_every_credential(integration_id)
        for member_id in user_ids:
            await user_integration_repository.set_status(
                member_id, integration_id, status=IntegrationStatus.CREATED
            )
        return await integration_repository.update(integration_id, update)

    updated = await move()
    # Again: a connect to the old server may have cached its endpoints before the move committed.
    await _forget_oauth_flows(integration_id, user_ids)
    await drop_local_sessions(integration_id, user_ids)
    if not old_server_url:
        return updated
    try:
        await cleanup_integration_catalog(integration_id, old_server_url)
    except Exception as e:
        log.warning(
            f"{LogTag.INTEGRATION} Failed to clean old namespace for",
            integration_id=integration_id,
            error=str(e),
            error_type=type(e).__name__,
            user_id=user_id,
        )
    return updated


async def _clear_caches_showing(
    integration_id: str, updated: Integration | None, update: IntegrationUpdate, *, moved: bool
) -> None:
    """Drop what caches show of an edited integration: its public page, its name, its members' catalogs."""
    edited = update.model_dump(exclude_unset=True).keys()
    if updated is not None and updated.is_public:
        await invalidate_public_pages(PublicPageDomain.INTEGRATIONS)
        # Publishing vouched for the old name, words and server.
        await queue_published_review(integration_id)
    if updated is not None and "name" in edited:
        # The roll-up names each app beside its tools.
        await invalidate_mcp_tools_cache()

    # name / description and the connection status all embed into every user's cached
    # catalog item (MyIntegrationItem + connected-list). Bust those users so the
    # change shows next turn instead of lingering for the 24h cache TTL.
    if moved or {"name", "description"} & edited:
        await invalidate_integration_users_caches(integration_id)


async def update_custom_integration(
    user_id: str,
    integration_id: str,
    request: UpdateCustomIntegrationRequest,
) -> Integration | None:
    """Update a custom integration (creator only)."""
    log.set(integration={"provider": integration_id, "action": "update_custom_integration"})
    doc = await integration_repository.get_custom_for_user(integration_id, user_id)

    if not doc:
        return None

    changes: dict[str, object] = {}
    if request.name is not None:
        changes["name"] = request.name
    if request.description is not None:
        changes["description"] = request.description

    mcp_config = await _build_updated_mcp_config(request, doc)
    if mcp_config is not None:
        changes["mcp_config"] = mcp_config

    if not changes:
        return doc
    update = IntegrationUpdate.model_validate(changes)
    old_server_url = doc.mcp_config.server_url if doc.mcp_config else ""
    moved = request.server_url is not None and request.server_url != old_server_url
    if moved:
        updated = await _move_to_new_server(integration_id, user_id, old_server_url, update)
    else:
        updated = await integration_repository.update(integration_id, update)
    await _clear_caches_showing(integration_id, updated, update, moved=moved)
    return updated


async def _adopters_keeping(doc: Integration, owner_id: str) -> set[str]:
    """Return who keeps running a deleted connector: everyone but its owner whose connect approved it."""
    if doc.connector_config is None:
        return set()
    return set(
        await user_integration_repository.user_ids_keeping_connector(doc.integration_id, owner_id)
    )


async def _delete_owned_integration(doc: Integration, user_id: str, integration_id: str) -> bool:
    """Creator-side delete: the row goes, and every member's record, tools and credentials with it."""
    if doc.is_public:
        await remove_public_integration(integration_id)

    affected_user_ids = await user_integration_repository.user_ids_with_integration(integration_id)
    keepers = await _adopters_keeping(doc, user_id)
    if keepers:
        return await _retire_kept_connector(doc, user_id, affected_user_ids, keepers)
    # Read before the delete: the server row cascades away with its integration.
    device_server = (
        await device_server_for_integration(integration_id)
        if doc.category == DEVICE_CATEGORY
        else None
    )
    deleted = await integration_repository.delete_custom(integration_id, user_id)
    if not deleted:
        return False

    if doc.is_public:
        # Only once the row is gone: a marketplace read before that would cache it again.
        await invalidate_public_pages(PublicPageDomain.INTEGRATIONS)

    if device_server is not None:
        await forget_deleted_device_server(device_server)

    for affected_user_id in affected_user_ids:
        await invalidate_user_integration_caches(affected_user_id)

    # Live sessions outlive the rows above and would keep forcing the deleted server's tool-name prefix.
    await drop_local_sessions(integration_id, affected_user_ids)

    try:
        await invalidate_mcp_tools_cache()
    except Exception as e:
        log.warning(
            f"{LogTag.INTEGRATION} Failed to invalidate the MCP tools cache",
            error=str(e),
            error_type=type(e).__name__,
            integration_id=integration_id,
        )

    try:
        server_url = doc.mcp_config.server_url if doc.mcp_config else ""
        await cleanup_integration_catalog(integration_id, server_url)
    except Exception as e:
        log.debug(
            f"{LogTag.INTEGRATION} Catalog deletion failed for",
            integration_id=integration_id,
            error=str(e),
            error_type=type(e).__name__,
        )

    return True


async def _retire_kept_connector(
    doc: Integration, user_id: str, affected_user_ids: list[str], keepers: set[str]
) -> bool:
    """Delete a connector others keep running: its row stays for them, everyone else is unlinked."""
    leavers = [affected for affected in affected_user_ids if affected not in keepers]
    if not await _retire_and_unlink(doc.integration_id, user_id, leavers):
        return False
    if doc.is_public:
        await invalidate_public_pages(PublicPageDomain.INTEGRATIONS)
    # After the commit: a read before it would cache what the unit is removing.
    await asyncio.gather(
        *(invalidate_user_integration_caches(affected) for affected in affected_user_ids)
    )
    return True


@unit_of_work
async def _retire_and_unlink(integration_id: str, owner_id: str, leavers: list[str]) -> bool:
    """Retire the owner's row and unlink everyone not keeping it, in one transaction."""
    if not await integration_repository.retire_custom(integration_id, owner_id):
        return False
    for leaver in leavers:
        await _unlink_member(leaver, integration_id)
    return True


@unit_of_work
async def _unlink_member(user_id: str, integration_id: str) -> bool:
    """Non-creator delete: drop this user's record and credential, and a retired row nobody else has."""
    if not await remove_user_integration(user_id, integration_id):
        return False
    await mcp_credentials_repository.delete_for_integration(user_id, integration_id)
    await integration_repository.delete_abandoned(integration_id)
    return True


async def delete_custom_integration(user_id: str, integration_id: str) -> bool:
    """Delete or remove a custom integration based on ownership."""
    log.set(integration={"provider": integration_id, "action": "delete_custom_integration"})
    doc = await integration_repository.get_custom(integration_id)

    # No catalog row (a connector copy its publisher deleted) is a member unlink too.
    if doc is not None and doc.created_by == user_id:
        return await _delete_owned_integration(doc, user_id, integration_id)
    return await _unlink_member(user_id, integration_id)


async def create_and_connect_custom_integration(
    user_id: str,
    request: CreateCustomIntegrationRequest,
    mcp_client: MCPClient,
) -> tuple[Integration, CustomIntegrationConnectionResult]:
    """Create a custom integration and attempt connection; a finished connect is captured once."""
    log.set(
        integration={
            "provider": request.name,
            "action": "create_and_connect_custom_integration",
        }
    )
    if request.bearer_token or request.requires_auth:
        await assert_may_carry_credentials(request.server_url)
    icon_url = await fetch_favicon_from_url(request.server_url)
    integration = await create_custom_integration(user_id, request, icon_url)
    connected, result = await _connect_created(user_id, request, integration, mcp_client)
    if result.status == IntegrationStatus.CONNECTED:
        capture(
            UserId(user_id),
            IntegrationConnected(
                integration_id=integration.integration_id,
                auth_type="bearer" if request.bearer_token else "none",
            ),
        )
    return connected, result


async def _connect_created(
    user_id: str,
    request: CreateCustomIntegrationRequest,
    integration: Integration,
    mcp_client: MCPClient,
) -> tuple[Integration, CustomIntegrationConnectionResult]:
    """Connect a freshly created custom integration by bearer token, OAuth or no auth."""
    integration_id = integration.integration_id

    # Bearer token flow - store and connect
    if request.bearer_token:
        return await _connect_with_bearer_token(
            user_id, integration, request.bearer_token, mcp_client
        )

    # Probe for auth requirements
    probe_result: McpProbeResult = await _probe_connection_safely(mcp_client, request.server_url)
    if probe_result.get("error"):
        return integration, _connect_failed(integration_id, probe_result["error"])

    if probe_result.get("requires_auth"):
        await mcp_client.update_integration_auth_status(
            integration_id,
            requires_auth=True,
            auth_type=probe_result.get("auth_type", "oauth"),
        )
        return integration, await _build_oauth_result(mcp_client, integration_id)

    # No auth required - try direct connection
    return await _connect_without_auth(integration, mcp_client)


async def _probe_connection_safely(mcp_client: MCPClient, server_url: str) -> McpProbeResult:
    """Probe connection with error handling."""
    try:
        return await mcp_client.probe_connection(server_url)
    except Exception as e:
        return {"error": str(e)}


async def _connect_with_bearer_token(
    user_id: str, integration: Integration, bearer_token: str, mcp_client: MCPClient
) -> tuple[Integration, CustomIntegrationConnectionResult]:
    """Store bearer token and attempt connection."""
    integration_id = integration.integration_id
    token_store = MCPTokenStore(user_id)
    await token_store.store_bearer_token(integration_id, bearer_token)

    try:
        tools = await mcp_client.connect(integration_id)
        await update_user_integration_status(user_id, integration_id, IntegrationStatus.CONNECTED)
    except Exception as e:
        return await _reread(integration), _connect_failed(integration_id, str(e), type(e).__name__)
    return await _reread(integration), CustomIntegrationConnectionResult(
        status=IntegrationStatus.CONNECTED, tools_count=len(tools) if tools else 0
    )


async def _connect_without_auth(
    integration: Integration, mcp_client: MCPClient
) -> tuple[Integration, CustomIntegrationConnectionResult]:
    """Attempt connection without authentication."""
    try:
        tools = await mcp_client.connect(integration.integration_id)
    except OAuthAuthenticationError:
        await mcp_client.update_integration_auth_status(
            integration.integration_id, requires_auth=True, auth_type="oauth"
        )
        return integration, await _build_oauth_result(mcp_client, integration.integration_id)
    except Exception as e:
        return integration, _connect_failed(integration.integration_id, str(e), type(e).__name__)
    return integration, CustomIntegrationConnectionResult(
        status=IntegrationStatus.CONNECTED, tools_count=len(tools) if tools else 0
    )


def _connect_failed(
    integration_id: str, error: str, error_type: str | None = None
) -> CustomIntegrationConnectionResult:
    """Warn a custom server's connect failure and answer it to its owner, who added that server."""
    log.warning(
        f"{LogTag.INTEGRATION} Custom integration connect failed",
        error=error,
        error_type=error_type,
        integration_id=integration_id,
    )
    log.set(integration={"id": integration_id, "status": "error"})
    return CustomIntegrationConnectionResult(status="failed", error=error)


async def _reread(integration: Integration) -> Integration:
    """Return the row as the connect left it, or as created when it was deleted meanwhile."""
    return await integration_repository.get(integration.integration_id) or integration


async def _build_oauth_result(
    mcp_client: MCPClient, integration_id: str
) -> CustomIntegrationConnectionResult:
    """Build OAuth redirect result."""
    try:
        auth_url = await build_oauth_auth_url(
            mcp_client.token_store,
            integration_id=integration_id,
            redirect_uri=get_mcp_oauth_redirect_uri(),
            redirect_path="/integrations",
        )
        return CustomIntegrationConnectionResult(status="requires_oauth", oauth_url=auth_url)
    except CredentialsNeedHttpsError as e:
        return _connect_failed(integration_id, str(e), type(e).__name__)
    except _EXPECTED_OAUTH_DISCOVERY_ERRORS as e:
        # Remote-server policy (its redirect_uri allowlist, missing AS metadata,
        # DCR disabled), returned to the user; warn to keep it out of Sentry High.
        log.warning(
            f"{LogTag.INTEGRATION} OAuth discovery failed",
            error=str(e),
            error_type=type(e).__name__,
            integration_id=integration_id,
        )
        return CustomIntegrationConnectionResult(
            status="failed", error=f"OAuth required but discovery failed: {e}"
        )
    except Exception as e:
        # Unexpected internal failure in build_oauth_auth_url; keep error-level
        # monitoring so a GAIA bug that blocks OAuth is not hidden as a warning.
        log.error(
            f"{LogTag.INTEGRATION} OAuth discovery failed unexpectedly",
            error=str(e),
            error_type=type(e).__name__,
            integration_id=integration_id,
        )
        return CustomIntegrationConnectionResult(
            status="failed", error=f"OAuth required but discovery failed: {e}"
        )
