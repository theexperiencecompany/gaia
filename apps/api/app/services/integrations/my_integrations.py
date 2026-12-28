"""The current user's personalized integration catalog.

get_my_integrations is the single server-side merge of the platform catalog,
the user's custom integrations, and their connection status — the work the web
client used to do across three calls (/config + /status + /users/me/integrations).
It returns lightweight items (status + tool_count, no per-tool schemas); full
tools are fetched on demand via get_integration_tools.
"""

import asyncio

from app.config.oauth_config import get_integration_by_id
from app.constants.cache import MY_INTEGRATIONS_SNAPSHOT_KEY, ONE_DAY_TTL
from app.constants.integrations import IntegrationStatus
from app.decorators.caching import Cacheable
from app.models.integration_models import (
    IntegrationResponse,
    UserIntegrationResponse,
    UserIntegrationsListResponse,
)
from app.models.oauth_models import OAuthIntegration
from app.schemas.integrations.responses import (
    CommunityIntegrationCreator,
    IntegrationConfigItem,
    IntegrationToolsResponse,
    MyIntegrationItem,
    MyIntegrationsResponse,
    MyIntegrationStatus,
)
from app.services.composio.auth_config_resolver import (
    composio_integrations,
    resolve_auth_configs,
)
from app.services.connectors.service import spec_is_trusted
from app.services.connectors.tool_list import build_connector_tool_list
from app.services.hil.preferences import get_hil_preferences
from app.services.integrations.integration_connection_service import build_integrations_config
from app.services.integrations.integration_resolver import (
    IntegrationResolver,
    can_user_access_integration,
)
from app.services.integrations.integration_status import get_all_integrations_status
from app.services.integrations.user_integrations import get_user_integrations
from app.services.tools.tools_service import get_integration_tool_list, get_tool_categories
from app.utils.errors import create_error
from shared.py.wide_events import log


async def get_my_integrations(user_id: str) -> MyIntegrationsResponse:
    """Catalog snapshot overlaid with the live status map, both directions.

    The snapshot cache key is exactly (user_id); the live map is never part of
    a cache key. Upgrades (snapshot stale, provider now connected) and
    downgrades (auth-MCP credential unusable) both apply here, mirroring the
    frontend reconcile, so direct /me consumers see the same state as the UI.
    """
    log.set(component="my_integrations", operation="get_my_integrations", user={"id": user_id})
    snapshot = await get_my_integrations_snapshot(user_id)
    status_map = await get_all_integrations_status(user_id)
    return _apply_live_status_overlay(snapshot, status_map)


async def get_my_integrations_snapshot(user_id: str) -> MyIntegrationsResponse:
    """Return the cached catalog from Postgres without external status checks."""
    snapshot = await _get_cached_my_integrations_snapshot(user_id)
    return await _flag_instance_setup(snapshot)


async def _flag_instance_setup(snapshot: MyIntegrationsResponse) -> MyIntegrationsResponse:
    """Mark Composio integrations this instance has no auth config for.

    Applied outside the per-user cache: an admin's save must show at once.
    """
    resolved = await resolve_auth_configs()
    missing = {i.id for i in composio_integrations() if i.id not in resolved}
    if not missing:
        return snapshot
    items = [
        item.model_copy(update={"instance_setup_required": True})
        if item.source == "platform" and item.id in missing
        else item
        for item in snapshot.integrations
    ]
    return snapshot.model_copy(update={"integrations": items})


def _apply_live_status_overlay(
    snapshot: MyIntegrationsResponse, status_map: dict[str, bool]
) -> MyIntegrationsResponse:
    """Overlay live statuses onto a cached snapshot without extra I/O."""
    changed = False
    items: list[MyIntegrationItem] = []
    for item in snapshot.integrations:
        live = status_map.get(item.id)
        if live is True and item.status != IntegrationStatus.CONNECTED:
            items.append(
                item.model_copy(update={"status": IntegrationStatus.CONNECTED, "expired_at": None})
            )
            changed = True
        elif (
            live is False
            and item.status == IntegrationStatus.CONNECTED
            and item.managed_by == "mcp"
            and item.requires_auth
        ):
            items.append(item.model_copy(update={"status": IntegrationStatus.CREATED}))
            changed = True
        else:
            items.append(item)
    if not changed:
        return snapshot
    return snapshot.model_copy(update={"integrations": items})


@Cacheable(
    key_pattern=MY_INTEGRATIONS_SNAPSHOT_KEY,
    ttl=ONE_DAY_TTL,
)
async def _get_cached_my_integrations_snapshot(user_id: str) -> MyIntegrationsResponse:
    added, category_counts = await asyncio.gather(
        get_user_integrations(user_id),
        get_tool_categories(),
    )
    return _build_my_integrations_response(user_id, added, category_counts)


def _platform_item(
    cfg: IntegrationConfigItem | OAuthIntegration,
    ui: UserIntegrationResponse | None,
    counts: dict[str, int],
) -> MyIntegrationItem:
    """One catalogued integration with the user's connection state, if they added it."""
    # Database-only snapshot: not added means not connected here; liveness
    # arrives via the overlay in get_my_integrations, never here.
    status: MyIntegrationStatus = ui.status if ui is not None else "not_connected"
    catalog_count = counts.get(cfg.id.lower(), 0)
    tool_count = (len(ui.integration.tools) or catalog_count) if ui is not None else catalog_count
    return MyIntegrationItem(
        id=cfg.id,
        name=cfg.name,
        description=cfg.description,
        category=cfg.category,
        source="platform",
        managed_by=cfg.managed_by,
        status=status,
        expired_at=ui.expired_at if ui is not None else None,
        last_verified_at=ui.last_verified_at if ui is not None else None,
        tools_setup=ui.tools_setup if ui is not None else None,
        read_issue=ui.read_issue if ui is not None else None,
        requires_auth=cfg.requires_auth,
        auth_type=cfg.auth_type,
        is_featured=cfg.is_featured,
        display_priority=cfg.display_priority,
        available=cfg.available,
        slug=cfg.id,
        origin=cfg.origin,
        icon_url=cfg.icon_url,
        tool_count=tool_count,
        connector=cfg.connector if isinstance(cfg, IntegrationConfigItem) else None,
    )


def custom_item(
    integration: IntegrationResponse,
    ui: UserIntegrationResponse | None = None,
    *,
    viewer_id: str | None = None,
) -> MyIntegrationItem:
    """One integration somebody made, with the viewer's connection state, if they added it.

    Its creator's id is named only to the creator.
    """
    is_mine = viewer_id is not None and integration.created_by == viewer_id
    return MyIntegrationItem(
        id=integration.integration_id,
        name=integration.name,
        description=integration.description,
        category=integration.category,
        source="custom",
        managed_by=integration.managed_by,
        status=ui.status if ui is not None else "not_connected",
        expired_at=ui.expired_at if ui is not None else None,
        last_verified_at=ui.last_verified_at if ui is not None else None,
        tools_setup=ui.tools_setup if ui is not None else None,
        read_issue=ui.read_issue if ui is not None else None,
        requires_auth=integration.requires_auth,
        auth_type=integration.auth_type,
        is_featured=integration.is_featured,
        display_priority=integration.display_priority,
        icon_url=integration.icon_url,
        slug=integration.slug,
        tool_count=len(integration.tools),
        is_public=integration.is_public,
        created_by=viewer_id if is_mine else None,
        published_at=integration.published_at,
        clone_count=integration.clone_count,
        creator=CommunityIntegrationCreator.model_validate(integration.creator)
        if integration.creator
        else None,
        connector=integration.connector,
        no_longer_published=ui.no_longer_published if ui is not None else False,
    )


def _build_my_integrations_response(
    user_id: str,
    added: UserIntegrationsListResponse,
    category_counts: dict[str, int],
) -> MyIntegrationsResponse:
    config = build_integrations_config()

    # Registry tool counts are keyed by (often upper-case) category; the user's
    # own tool lists give exact counts for custom/MCP integrations.
    counts = {name.lower(): count for name, count in category_counts.items()}
    added_by_id = {ui.integration_id.lower(): ui for ui in added.integrations}
    platform_ids = {item.id.lower() for item in config.integrations}

    items: list[MyIntegrationItem] = []

    for cfg in config.integrations:
        items.append(_platform_item(cfg, added_by_id.get(cfg.id.lower()), counts))

    for ui in added.integrations:
        if ui.integration_id.lower() in platform_ids:
            continue  # platform integrations are already emitted above
        user_toolkit = get_integration_by_id(ui.integration_id)
        if user_toolkit is not None:
            # A Composio toolkit this user added: catalogued for them alone, so it
            # is never a custom integration row and never in the shared config.
            items.append(_platform_item(user_toolkit, ui, counts))
            continue
        items.append(custom_item(ui.integration, ui, viewer_id=user_id))

    log.set(result_count=len(items), outcome="success")
    return MyIntegrationsResponse(integrations=items, total=len(items))


async def get_integration_tools(integration_id: str, user_id: str) -> IntegrationToolsResponse:
    """Full tool list for one integration, on demand.

    Authorization: platform integrations are always readable; a custom integration
    is readable only when it is public, owned by the caller, or already in the
    caller's workspace — so one user can't read another's private MCP tools. Raises
    AppError(403) otherwise.
    """
    resolved = await IntegrationResolver.resolve_for_user(integration_id, user_id)
    if resolved is None:
        return IntegrationToolsResponse(integration_id=integration_id, tools=[], count=0)

    if resolved.source == "custom" and not await can_user_access_integration(resolved, user_id):
        raise create_error(
            message="Integration not accessible",
            why="This integration is private and not in your workspace",
            status_code=403,
        )

    if resolved.connector_config is not None:
        prefs = await get_hil_preferences(user_id)
        connector_tools = build_connector_tool_list(
            integration_id,
            resolved.connector_config,
            prefs.tool_overrides,
            trusted=spec_is_trusted(resolved, user_id),
        )
        return IntegrationToolsResponse(
            integration_id=integration_id,
            connector_tools=connector_tools,
            count=len(connector_tools),
        )
    tools = await get_integration_tool_list(integration_id)
    return IntegrationToolsResponse(integration_id=integration_id, tools=tools, count=len(tools))
