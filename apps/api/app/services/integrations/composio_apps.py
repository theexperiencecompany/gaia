"""The marketplace's Composio apps: every toolkit a user can add with one sign-in."""

from app.config.oauth_config import all_integrations
from app.constants.integrations import MANAGED_BY_COMPOSIO, IntegrationCategory
from app.constants.providers import CredentialProviderName
from app.db.repositories.user_integrations import user_integration_repository
from app.schemas.integrations.composio_setup import ComposioToolkit
from app.schemas.integrations.responses import ComposioAppsResponse, MyIntegrationItem
from app.services.composio.toolkit_catalog import (
    addable_without_credentials,
    cached_toolkits,
    primary_category,
    search_toolkits,
)
from app.services.providers.provider_credentials_service import (
    resolve as resolve_provider_config,
)
from shared.py.wide_events import log


async def _already_listed(user_id: str) -> set[str]:
    """Return the slugs the user's lists already show: the catalog's and their own additions."""
    listed = {
        row.integration_id for row in await user_integration_repository.list_for_user(user_id)
    }
    for integration in all_integrations():
        listed.add(integration.id)
        if integration.composio_config:
            listed.add(integration.composio_config.toolkit.lower())
    return listed


def _item(toolkit: ComposioToolkit) -> MyIntegrationItem:
    return MyIntegrationItem(
        id=toolkit.slug,
        name=toolkit.name,
        description=toolkit.description,
        category=primary_category(toolkit),
        source="platform",
        managed_by=MANAGED_BY_COMPOSIO,
        status="not_connected",
        requires_auth=True,
        auth_type="oauth",
        slug=toolkit.slug,
        origin="user",
        icon_url=toolkit.logo,
        tool_count=toolkit.tools_count,
    )


async def addable_composio_apps(
    user_id: str, query: str, category: IntegrationCategory | None, offset: int, limit: int
) -> ComposioAppsResponse:
    """Return one page of the apps the user can still add; empty without a Composio key."""
    if await resolve_provider_config(CredentialProviderName.COMPOSIO) is None:
        log.set_ns("composio_apps", configured=False)
        return ComposioAppsResponse(items=[], total=0, categories=[])
    listed = await _already_listed(user_id)
    addable = [
        toolkit
        for toolkit in await cached_toolkits()
        if addable_without_credentials(toolkit) and toolkit.slug not in listed
    ]
    matches = [
        toolkit
        for toolkit in search_toolkits(addable, query, None)
        if category is None or primary_category(toolkit) == category
    ]
    log.set_ns("composio_apps", addable=len(addable), matches=len(matches))
    return ComposioAppsResponse(
        items=[_item(toolkit) for toolkit in matches[offset : offset + limit]],
        total=len(matches),
        categories=sorted({primary_category(toolkit) for toolkit in addable}),
    )
