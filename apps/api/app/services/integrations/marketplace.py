"""Marketplace integration functions - get_all_integrations, get_integration_details."""

import asyncio
from typing import TypedDict, cast

from app.config.oauth_config import all_integrations
from app.constants.log_tags import LogTag
from app.db.repositories.integrations import integration_repository
from app.db.repositories.users import user_repository
from app.models.integration_models import (
    Integration,
    IntegrationResponse,
    MarketplaceResponse,
    StoredIntegrationTool,
)
from app.models.oauth_models import OAuthIntegration
from app.services.integrations.integration_resolver import (
    IntegrationResolver,
    can_user_access_integration,
    is_integration_public,
)
from app.services.mcp.mcp_tools_service import get_all_mcp_tools, get_integration_tools
from shared.py.wide_events import log


class CreatorDoc(TypedDict):
    """Creator name and picture overlaid on a custom integration."""

    name: str | None
    picture: str | None


class _CreatedBy(TypedDict, total=False):
    created_by: str | None


async def get_all_integrations(
    category: str | None = None,
    include_custom_public: bool = True,
) -> MarketplaceResponse:
    """Get all available integrations for the marketplace."""
    log.set(integration={"provider": category or "all", "action": "get_all_integrations"})

    async def fetch_custom_integrations() -> list[IntegrationResponse]:
        if not include_custom_public:
            return []

        integrations = await integration_repository.list_public_custom(category)
        return [
            IntegrationResponse.from_integration(i, clone_count=i.clone_count) for i in integrations
        ]

    all_mcp_tools, custom_integrations = await asyncio.gather(
        get_all_mcp_tools(),
        fetch_custom_integrations(),
    )

    platform_integrations = []
    for oauth_int in all_integrations():
        if not oauth_int.available:
            continue
        if category and category != "all" and oauth_int.category != category:
            continue

        response = IntegrationResponse.from_oauth_integration(oauth_int)

        # Hydrate tools from global store (SSoT format: {"tools": [...], "name": ..., "icon_url": ...})
        stored_data = all_mcp_tools.get(oauth_int.id)
        if stored_data and stored_data.tools:
            response.tools = list(stored_data.tools)

        platform_integrations.append(response)

    listed = platform_integrations + custom_integrations
    listed.sort(key=lambda x: (-x.display_priority, x.name))
    featured = [i for i in listed if i.is_featured]

    return MarketplaceResponse(
        featured=featured,
        integrations=listed,
        total=len(listed),
    )


def assemble_integration_response(
    platform_integration: OAuthIntegration | None,
    custom_doc: dict[str, object] | None,
    stored_tools: list[StoredIntegrationTool] | None,
    creator_doc: CreatorDoc | None,
) -> IntegrationResponse | None:
    """Assemble an IntegrationResponse from already-resolved pieces.

    Shared by the single-fetch (get_integration_details) and batch-prefetched
    (get_user_integrations) paths so the two can't drift. Platform metadata comes
    from the catalog OAuthIntegration; custom metadata from the stored doc;
    stored MCP tools and creator info are overlaid when present.
    """
    if platform_integration:
        response = IntegrationResponse.from_oauth_integration(platform_integration)
    elif custom_doc:
        try:
            response = IntegrationResponse.from_integration(Integration.model_validate(custom_doc))
        except Exception as e:
            log.error(
                f"{LogTag.INTEGRATION} Failed to parse integration",
                error=str(e),
                error_type=type(e).__name__,
            )
            return None
    else:
        return None

    if stored_tools and not response.tools:
        response.tools = list(stored_tools)

    if creator_doc:
        response.creator = {"name": creator_doc["name"], "picture": creator_doc["picture"]}

    return response


async def get_integration_details(
    integration_id: str,
    *,
    user_id: str | None = None,
    public_only: bool = False,
) -> IntegrationResponse | None:
    """Get single integration details by ID, respecting visibility when a caller is given."""
    log.set(integration={"provider": integration_id, "action": "get_integration_details"})
    resolved = await IntegrationResolver.resolve(integration_id)
    if not resolved:
        return None
    if public_only and not is_integration_public(resolved):
        return None
    if user_id is not None and not await can_user_access_integration(resolved, user_id):
        return None
    stored_tools = await get_integration_tools(integration_id)

    # Creator lives only on custom integration docs; platform entries have none.
    # Equivalent under mutation: only truthiness is read, so "" behaves as None.
    creator_doc: CreatorDoc | None = None  # pragma: no mutate
    custom_doc: _CreatedBy | None = cast("_CreatedBy | None", resolved.custom_doc)
    created_by = custom_doc.get("created_by") if custom_doc else None
    if created_by:
        try:
            creator = await user_repository.get(created_by)
            if creator:
                creator_doc = CreatorDoc(name=creator.name, picture=creator.picture)
        except Exception as e:
            log.debug(
                f"{LogTag.INTEGRATION} Failed to fetch creator info for",
                created_by=created_by,
                error=str(e),
                error_type=type(e).__name__,
            )

    return assemble_integration_response(
        resolved.platform_integration, resolved.custom_doc, stored_tools, creator_doc
    )
