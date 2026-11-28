"""The current user's personalized integration catalog.

get_my_integrations is the single server-side merge of the platform catalog,
the user's custom integrations, and their connection status — the work the web
client used to do across three calls (/config + /status + /users/me/integrations).
It returns lightweight items (status + tool_count, no per-tool schemas); full
tools are fetched on demand via get_integration_tools.
"""

import asyncio
from typing import cast

from app.constants.cache import MY_INTEGRATIONS_SNAPSHOT_KEY, ONE_DAY_TTL
from app.constants.integrations import IntegrationStatus
from app.decorators.caching import Cacheable
from app.models.integration_models import UserIntegrationsListResponse
from app.schemas.integrations.responses import (
    CommunityIntegrationCreator,
    IntegrationToolApproval,
    IntegrationToolsResponse,
    MyIntegrationItem,
    MyIntegrationsResponse,
    MyIntegrationStatus,
)
from app.services.composio.auth_config_resolver import (
    composio_integrations,
    resolve_auth_configs,
)
from app.services.hil.preferences import get_hil_preferences
from app.services.hil.tool_key import ConnectorCommand, parse_hil_tool_key
from app.services.integrations.integration_connection_service import build_integrations_config
from app.services.integrations.integration_resolver import IntegrationResolver
from app.services.integrations.integration_status import get_all_integrations_status
from app.services.integrations.user_integrations import (
    check_user_has_integration,
    get_user_integrations,
)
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
    """Return the cached catalog from Mongo without external status checks."""
    snapshot = cast(
        MyIntegrationsResponse,
        await _get_cached_my_integrations_snapshot(user_id),
    )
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
    model=MyIntegrationsResponse,
)
async def _get_cached_my_integrations_snapshot(user_id: str) -> MyIntegrationsResponse:
    added, category_counts = await asyncio.gather(
        get_user_integrations(user_id),
        get_tool_categories(),
    )
    return _build_my_integrations_response(added, category_counts)


def _build_my_integrations_response(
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
        ui = added_by_id.get(cfg.id.lower())
        # Mongo-only snapshot: not added means not connected here; liveness
        # arrives via the overlay in get_my_integrations, never here.
        status: MyIntegrationStatus = ui.status if ui is not None else "not_connected"
        tool_count = (
            (len(ui.integration.tools) or counts.get(cfg.id.lower(), 0))
            if ui is not None
            else counts.get(cfg.id.lower(), 0)
        )
        items.append(
            MyIntegrationItem(
                id=cfg.id,
                name=cfg.name,
                description=cfg.description,
                category=cfg.category,
                source="platform",
                managed_by=cfg.managed_by,
                status=status,
                expired_at=ui.expired_at if ui is not None else None,
                tools_setup=ui.tools_setup if ui is not None else None,
                requires_auth=cfg.requires_auth,
                auth_type=cfg.auth_type,
                is_featured=cfg.is_featured,
                display_priority=cfg.display_priority,
                available=cfg.available,
                slug=cfg.slug,
                origin=cfg.origin,
                icon_url=cfg.icon_url,
                tool_count=tool_count,
                connector=cfg.connector,
            )
        )

    for ui in added.integrations:
        if ui.integration_id.lower() in platform_ids:
            continue  # platform integrations are already emitted above
        integ = ui.integration
        items.append(
            MyIntegrationItem(
                id=ui.integration_id,
                name=integ.name,
                description=integ.description,
                category=integ.category,
                source="custom",
                managed_by=integ.managed_by,
                status=ui.status,
                expired_at=ui.expired_at,
                tools_setup=ui.tools_setup,
                requires_auth=integ.requires_auth,
                auth_type=integ.auth_type,
                is_featured=integ.is_featured,
                display_priority=integ.display_priority,
                icon_url=integ.icon_url,
                slug=integ.slug,
                tool_count=len(integ.tools),
                is_public=integ.is_public,
                created_by=integ.created_by,
                published_at=integ.published_at,
                clone_count=integ.clone_count,
                creator=CommunityIntegrationCreator.model_validate(integ.creator)
                if integ.creator
                else None,
                connector=integ.connector,
                no_longer_published=ui.no_longer_published,
            )
        )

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

    if resolved.source == "custom":
        visible = (
            resolved.is_public
            or resolved.created_by == user_id
            or await check_user_has_integration(user_id, integration_id)
        )
        if not visible:
            raise create_error(
                message="Integration not accessible",
                why="This integration is private and not in your workspace",
                status_code=403,
            )

    tools = (
        await _connector_approvals(user_id, integration_id)
        if resolved.connector_config is not None
        else await get_integration_tool_list(integration_id)
    )
    return IntegrationToolsResponse(integration_id=integration_id, tools=tools, count=len(tools))


async def _connector_approvals(user_id: str, connector_id: str) -> list[IntegrationToolApproval]:
    """List each connector command type the user chose to allow or ask, under its approval key."""
    prefs = await get_hil_preferences(user_id)
    return [
        IntegrationToolApproval(name=command.command_type, destructive=True, approval_key=key)
        for key in prefs.tool_overrides
        if isinstance(command := parse_hil_tool_key(key), ConnectorCommand)
        and command.connector_id == connector_id
    ]
