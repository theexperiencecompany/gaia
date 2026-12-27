"""The marketplace's apps beyond the built-in ones: each is added by the user who connects it."""

from collections import defaultdict

from app.config.oauth_config import all_integrations
from app.constants.integrations import MANAGED_BY_COMPOSIO, IntegrationCategory
from app.constants.providers import CredentialProviderName
from app.db.repositories.user_integrations import user_integration_repository
from app.schemas.integrations.composio_setup import ComposioToolkit
from app.schemas.integrations.responses import (
    AddableAppCategoriesResponse,
    AddableAppCategory,
    AddableAppsResponse,
    MyIntegrationItem,
)
from app.services.composio.toolkit_catalog import (
    addable_without_credentials,
    cached_toolkits,
    primary_category,
    search_toolkits,
    takes_users_key,
)
from app.services.providers.provider_credentials_service import (
    resolve as resolve_provider_config,
)
from shared.py.wide_events import log

APPS_SHOWN_PER_CATEGORY = 6


def _name_key(name: str) -> str:
    """Return the name's letters and digits, so a company's app and its MCP server compare equal."""
    return "".join(ch for ch in name.lower() if ch.isalnum()).removesuffix("mcp")


async def _already_listed(user_id: str) -> tuple[set[str], set[str]]:
    """Return the ids and the names the user's lists already show: the catalog's and their own additions."""
    ids = {row.integration_id for row in await user_integration_repository.list_for_user(user_id)}
    names: set[str] = set()
    for integration in all_integrations():
        ids.add(integration.id)
        names.add(_name_key(integration.name))
        if integration.composio_config:
            ids.add(integration.composio_config.toolkit.lower())
    return ids, names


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


async def _addable(user_id: str) -> list[ComposioToolkit]:
    """Return every app the user can still add, one per name; none without a Composio key.

    Of two with one name, the one that signs in without asking for a key is listed.
    """
    if await resolve_provider_config(CredentialProviderName.COMPOSIO) is None:
        log.set_ns("addable_apps", configured=False)
        return []
    ids, names = await _already_listed(user_id)
    apps: dict[str, ComposioToolkit] = {}
    for toolkit in await cached_toolkits():
        name = _name_key(toolkit.name)
        if name in names or toolkit.slug in ids or not addable_without_credentials(toolkit):
            continue
        listed = apps.get(name)
        if listed is None or (takes_users_key(listed) and not takes_users_key(toolkit)):
            apps[name] = toolkit
    return list(apps.values())


async def addable_apps(
    user_id: str, query: str, category: IntegrationCategory | None, offset: int, limit: int
) -> AddableAppsResponse:
    """Return one page of the apps the user can still add, best match first."""
    matches = [
        toolkit
        for toolkit in search_toolkits(await _addable(user_id), query, None)
        if category is None or primary_category(toolkit) == category
    ]
    log.set_ns("addable_apps", matches=len(matches))
    return AddableAppsResponse(
        items=[_item(toolkit) for toolkit in matches[offset : offset + limit]],
        total=len(matches),
    )


async def addable_app_categories(user_id: str) -> AddableAppCategoriesResponse:
    """Return each category's number of apps to add and its first few, for a page that shows them all."""
    by_category: defaultdict[IntegrationCategory, list[ComposioToolkit]] = defaultdict(list)
    for toolkit in await _addable(user_id):
        by_category[primary_category(toolkit)].append(toolkit)
    return AddableAppCategoriesResponse(
        categories=[
            AddableAppCategory(
                category=category,
                total=len(apps),
                first=[_item(toolkit) for toolkit in apps[:APPS_SHOWN_PER_CATEGORY]],
            )
            for category, apps in sorted(by_category.items())
        ]
    )
