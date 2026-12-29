"""The marketplace's apps beyond the built-in ones, GAIA's and the published ones: each is added by the user who connects it."""

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from time import monotonic

import composio_client

from app.config.oauth_config import (
    MCP_DIRECTORY,
    all_integrations,
    get_integration_by_id,
    get_integration_by_server_url,
)
from app.config.similar_apps import similar_app_ids
from app.constants.integrations import MANAGED_BY_COMPOSIO, IntegrationCategory
from app.constants.log_tags import LogTag
from app.constants.providers import CredentialProviderName
from app.db.repositories.integrations import integration_repository
from app.db.repositories.user_integrations import user_integration_repository
from app.helpers.integration_helpers import normalize_server_url
from app.models.integration_models import (
    IntegrationResponse,
    IntegrationWithCreator,
    WrittenPage,
)
from app.models.oauth_models import OAuthIntegration
from app.schemas.integrations.composio_setup import ComposioToolkit
from app.schemas.integrations.responses import (
    AddableAppCategoriesResponse,
    AddableAppCategory,
    AddableAppsResponse,
    MyIntegrationItem,
    SimilarApp,
)
from app.services.composio.toolkit_catalog import (
    addable_without_credentials,
    cached_toolkits,
    primary_category,
    search_toolkits,
    takes_users_key,
)
from app.services.integrations.my_integrations import custom_item
from app.services.providers.provider_credentials_service import (
    resolve as resolve_provider_config,
)
from app.utils.errors import AppError
from shared.py.wide_events import log

APPS_SHOWN_PER_CATEGORY = 6
_CATALOG_TTL_SECONDS = 60.0


def _name_key(name: str) -> str:
    """Return the name's letters and digits, so a company's app and its MCP server compare equal."""
    return "".join(ch for ch in name.lower() if ch.isalnum()).removesuffix("mcp")


async def _already_listed(user_id: str | None) -> tuple[set[str], set[str]]:
    """Return the ids and the names already listed elsewhere: the catalog's, and the user's own additions."""
    ids: set[str] = set()
    if user_id is not None:
        rows = await user_integration_repository.list_for_user(user_id)
        ids.update(row.integration_id for row in rows)
    names: set[str] = set()
    for integration in all_integrations():
        ids.add(integration.id)
        names.add(_name_key(integration.name))
        if integration.composio_config:
            ids.add(integration.composio_config.toolkit.lower())
    return ids, names


@dataclass(frozen=True, slots=True)
class AddableApp:
    """An app to add, from the MCP directory, from Composio or published by a user, with what the search reads of it."""

    item: MyIntegrationItem
    categories: Sequence[str]
    takes_key: bool = False

    @property
    def slug(self) -> str:
        """Return the id the app is added by."""
        return self.item.id

    @property
    def name(self) -> str:
        """Return the app's name."""
        return self.item.name

    @property
    def description(self) -> str:
        """Return what the user can do with the app."""
        return self.item.description


def directory_app(server: OAuthIntegration) -> AddableApp:
    """Return a server of the MCP directory as an app to add."""
    item = MyIntegrationItem(
        id=server.id,
        name=server.name,
        description=server.description,
        category=server.category,
        source="platform",
        managed_by=server.managed_by,
        status="not_connected",
        requires_auth=server.requires_auth,
        auth_type=server.auth_type,
        slug=server.id,
        origin=server.origin,
        icon_url=server.icon_url,
    )
    return AddableApp(item, categories=(server.category,))


def _composio_app(toolkit: ComposioToolkit) -> AddableApp:
    item = MyIntegrationItem(
        id=toolkit.slug,
        # Only one app of a name is listed, so what told the two apart is noise.
        name=toolkit.name.removesuffix(" MCP"),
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
    return AddableApp(item, toolkit.categories, takes_key=takes_users_key(toolkit))


# (built at, apps): building all of them takes 66 ms of CPU, and a crawl of the app pages asks 45 times a second.
_catalog: tuple[float, list[AddableApp]] | None = None


async def _composio_catalog() -> list[AddableApp]:
    """Return Composio's apps that need no credential of GAIA's; none without a Composio key."""
    if await resolve_provider_config(CredentialProviderName.COMPOSIO) is None:
        log.set_ns("addable_apps", composio=False)
        return []
    global _catalog
    if _catalog is None or monotonic() - _catalog[0] >= _CATALOG_TTL_SECONDS:
        apps = [_composio_app(t) for t in await cached_toolkits() if addable_without_credentials(t)]
        _catalog = (monotonic(), apps)
    return _catalog[1]


async def _composio_apps() -> list[AddableApp]:
    """Return Composio's apps, or none while it cannot be reached: the companies' own servers are still there to add."""
    try:
        return await _composio_catalog()
    except (AppError, composio_client.APIError) as e:
        log.error(
            f"{LogTag.COMPOSIO} Listing the marketplace without Composio's apps",
            error_type=type(e).__name__,
            error=str(e),
        )
        return []


def _published_app(integration: IntegrationWithCreator) -> AddableApp:
    response = IntegrationResponse.from_integration(integration, integration.clone_count)
    creator = integration.creator
    item = custom_item(
        response.model_copy(
            update={
                "slug": integration.slug or response.slug,
                "creator": creator.model_dump() if creator else None,
            }
        )
    )
    return AddableApp(item, categories=(integration.category,))


async def _published_apps() -> list[AddableApp]:
    """Return what users published, most added first, one per server and none GAIA already lists."""
    servers: set[str] = set()
    apps: list[AddableApp] = []
    for integration in await integration_repository.community_browse(
        "popular", "all", offset=0, limit=0
    ):
        if integration.mcp_config:
            server = normalize_server_url(integration.mcp_config.server_url)
            if server in servers or get_integration_by_server_url(server):
                continue
            servers.add(server)
        apps.append(_published_app(integration))
    return apps


async def _addable(user_id: str | None) -> list[AddableApp]:
    """Return every app the user can still add, the companies' own servers first and published ones last; all of them for None.

    GAIA's are one per name: of two, the one that signs in without asking for a key.
    A published one keeps its place beside a namesake: its card says who made it.
    """
    ids, names = await _already_listed(user_id)
    apps: dict[str, AddableApp] = {}
    for app in (*map(directory_app, MCP_DIRECTORY), *await _composio_apps()):
        name = _name_key(app.name)
        if name in names or app.slug in ids:
            continue
        listed = apps.get(name)
        if listed is None or (listed.takes_key and not app.takes_key):
            apps[name] = app
    published = [app for app in await _published_apps() if app.slug not in ids]
    return [*apps.values(), *published]


async def addable_apps(
    user_id: str | None, query: str, category: IntegrationCategory | None, offset: int, limit: int
) -> AddableAppsResponse:
    """Return one page of the apps the user can still add, best match first."""
    matches = [
        app
        for app in search_toolkits(await _addable(user_id), query, None)
        if category is None or app.item.category == category
    ]
    log.set_ns("addable_apps", matches=len(matches))
    return AddableAppsResponse(
        items=[app.item for app in matches[offset : offset + limit]],
        total=len(matches),
    )


async def addable_app_categories(user_id: str | None) -> AddableAppCategoriesResponse:
    """Return each category's number of apps to add and its first few, for a page that shows them all."""
    by_category: defaultdict[str, list[MyIntegrationItem]] = defaultdict(list)
    for app in await _addable(user_id):
        by_category[app.item.category].append(app.item)
    return AddableAppCategoriesResponse(
        categories=[
            AddableAppCategory(
                category=IntegrationCategory(category),
                total=len(apps),
                first=apps[:APPS_SHOWN_PER_CATEGORY],
            )
            for category, apps in sorted(by_category.items())
        ]
    )


def _page_slug(app_id: str) -> str:
    return app_id.replace("_", "-")


async def app_at_page(page_slug: str) -> AddableApp | None:
    """Return the app beyond the catalog whose marketplace page this is; pages spell an id with hyphens.

    Raises while Composio cannot be reached: a page that is only out of reach must not read as gone.
    """
    server = next((s for s in MCP_DIRECTORY if _page_slug(s.id) == page_slug), None)
    if server is not None:
        return directory_app(server)
    return next((a for a in await _composio_catalog() if _page_slug(a.slug) == page_slug), None)


async def pages_offered() -> list[WrittenPage]:
    """Return the written pages of apps still offered here: a page outlives an app Composio withdraws.

    While Composio cannot be reached they are all returned, since none is known to be gone.
    """
    pages = await integration_repository.written_pages()
    try:
        composio = await _composio_catalog()
    except (AppError, composio_client.APIError) as e:
        log.error(
            f"{LogTag.COMPOSIO} Listing every written page without knowing which apps are gone",
            error_type=type(e).__name__,
            error=str(e),
        )
        return pages
    offered = {i.id for i in (*all_integrations(), *MCP_DIRECTORY)} | {app.slug for app in composio}
    withdrawn = [page.integration_id for page in pages if page.integration_id not in offered]
    log.set_ns("written_pages", withdrawn=len(withdrawn), withdrawn_ids=withdrawn[:20])
    return [page for page in pages if page.integration_id in offered]


async def apps_like(integration_id: str) -> list[SimilarApp]:
    """Return the apps that do a similar job, closest first; one this instance cannot offer is left out."""
    ids = similar_app_ids().get(integration_id, ())
    if not ids:
        return []
    composio = {app.slug: app.item for app in await _composio_apps()}
    similar = [get_integration_by_id(app_id) or composio.get(app_id) for app_id in ids]
    return [
        SimilarApp(
            integration_id=app.id,
            slug=app.id,
            name=app.name,
            description=app.description,
            category=app.category,
            icon_url=app.icon_url,
        )
        for app in similar
        if app is not None
    ]
