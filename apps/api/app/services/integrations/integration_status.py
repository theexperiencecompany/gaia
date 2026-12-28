"""Which integrations a user has connected, read once and cached.

Below oauth_service on purpose: the workflow layer asks this question
(integration_requirements) and oauth_service imports the workflow
layer for pause/resume, so the reader lives where both can import it.
"""

from __future__ import annotations

from app.config.oauth_config import all_integrations
from app.constants.cache import OAUTH_STATUS_KEY
from app.constants.integrations import (
    MANAGED_BY_COMPOSIO,
    MANAGED_BY_MCP,
    IntegrationStatus,
)
from app.constants.log_tags import LogTag
from app.db.repositories.user_integrations import user_integration_repository
from app.decorators.caching import Cacheable
from app.services.composio.composio_service import get_composio_service
from app.services.integrations.user_integrations import (
    get_custom_auth_mcp_ids,
    get_user_integrations,
)
from app.services.mcp.mcp_token_store import MCPTokenStore
from app.utils.exceptions import ProviderNotConfiguredError
from shared.py.wide_events import OAuthContext, log


async def get_all_integrations_status(user_id: str) -> dict[str, bool]:
    """Return live connection statuses; stale auth-MCPs read as disconnected.

    Read-only: stale credentials are overlaid as False without writing the database.
    Persistence of the downgrade happens on the failure paths that own the
    transition (MCP connect failure, missing-token build), not on a GET.
    """
    base = await _get_cached_integrations_status(user_id)
    stale_mcp_ids = await _find_stale_mcp_ids(user_id, base)
    if not stale_mcp_ids:
        return dict(base)
    return {**base, **dict.fromkeys(stale_mcp_ids, False)}


@Cacheable(ttl=86400, key_pattern=f"{OAUTH_STATUS_KEY}:{{user_id}}")
async def _get_cached_integrations_status(user_id: str) -> dict[str, bool]:
    """Return connection status for every integration for user_id.

    Checks the user_integrations table first (canonical), falling back to
    external services for platform integrations connected before it existed.
    The cache key is exactly (user_id): every argument is part of the key.
    """
    result: dict[str, bool] = {}

    user_integrations = await user_integration_repository.list_for_user(user_id)
    db_status = {
        ui.integration_id: ui.status == IntegrationStatus.CONNECTED for ui in user_integrations
    }
    if any(ui.approved_connector is not None for ui in user_integrations):
        # A connector whose spec changed past what the user approved lists as expired.
        listed = await get_user_integrations(user_id)
        db_status.update(
            {
                item.integration_id: False
                for item in listed.integrations
                if item.status == IntegrationStatus.EXPIRED
            }
        )

    # Track which platform integrations need external verification
    composio_providers = []
    composio_id_to_provider = {}

    for integration in all_integrations():
        if not integration.available:
            result[integration.id] = False
            continue

        # A stored CONNECTED row is trusted as stored.
        if db_status.get(integration.id):
            result[integration.id] = True
            continue

        # A created/expired (or absent) Composio row is an attempt, not a grant:
        # ask the provider. This heals a lost OAuth callback on the read path.
        if integration.managed_by == MANAGED_BY_COMPOSIO:
            composio_providers.append(integration.provider)
            composio_id_to_provider[integration.id] = integration.provider
            continue

        # MCP and other managed rows: not stored CONNECTED means not connected;
        # the stale overlay below downgrades the rest.
        result[integration.id] = False

    if composio_providers:
        result.update(
            await _composio_connected(user_id, composio_providers, composio_id_to_provider)
        )

    # Include custom integrations from the database that are connected
    for integration_id, is_connected in db_status.items():
        if integration_id not in result:
            result[integration_id] = is_connected

    log.set(oauth=OAuthContext(operation="status"), result_count=len(result))
    return result


async def _find_stale_mcp_ids(user_id: str, base_statuses: dict[str, bool]) -> set[str]:
    """Auth-MCPs that read connected but whose credentials are unusable.

    Covers platform and custom auth-MCPs (customs never appear in the
    catalog). Read-only overlay: no writes, persistence lives on the
    owning failure transitions.
    """
    platform_ids = {integration.id for integration in all_integrations()}
    auth_mcp_ids = {
        integration.id
        for integration in all_integrations()
        if integration.managed_by == MANAGED_BY_MCP
        and integration.mcp_config
        and integration.mcp_config.requires_auth
    }
    connected_ids = {iid for iid, ok in base_statuses.items() if ok}
    candidates = [iid for iid in connected_ids if iid in auth_mcp_ids]
    custom_candidates = [iid for iid in connected_ids if iid not in platform_ids]
    candidates += await get_custom_auth_mcp_ids(custom_candidates)
    if not candidates:
        return set()
    connected_map = await MCPTokenStore(user_id).are_connected(candidates)
    return {iid for iid, ok in connected_map.items() if not ok}


async def _composio_connected(
    user_id: str, providers: list[str], id_to_provider: dict[str, str]
) -> dict[str, bool]:
    """Batch-check Composio status; no Composio key or a failed check reads every one as not connected."""
    try:
        status_map = await get_composio_service().check_connection_status(providers, user_id)
    except ProviderNotConfiguredError:
        return dict.fromkeys(id_to_provider, False)
    except Exception as e:
        log.error(
            f"{LogTag.OAUTH} Error batch checking Composio integrations",
            error=str(e),
            error_type=type(e).__name__,
            user_id=user_id,
        )
        return dict.fromkeys(id_to_provider, False)
    return {
        integration_id: status_map.get(provider, False)
        for integration_id, provider in id_to_provider.items()
    }
