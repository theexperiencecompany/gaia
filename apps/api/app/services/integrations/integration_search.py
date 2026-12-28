"""The one integration search every agent tier runs.

The comms discovery tool and the workflow assistant's tools ask the same two
questions ("which of the user's integrations match X?" and "what could they add
from the marketplace?"); answering them here keeps the matching, the
connected-first ordering and the owned-integration exclusion from drifting
between tiers.
"""

import asyncio

from app.config.oauth_config import (
    MCP_DIRECTORY,
    find_integration_by_name,
    get_integration_by_id,
)
from app.constants.integrations import (
    MAX_INTEGRATION_SEARCH_RESULTS,
    MAX_MY_INTEGRATIONS_RESULTS,
    MAX_SUGGESTED_FOR_LLM,
    IntegrationStatus,
)
from app.constants.providers import CredentialProviderName
from app.helpers.integration_helpers import build_search_matcher, one_line
from app.models.integration_models import FindIntegrationsResult, FoundIntegration
from app.schemas.integrations.composio_setup import ComposioToolkit
from app.schemas.integrations.responses import CommunityIntegrationItem, MyIntegrationItem
from app.services.composio.toolkit_catalog import (
    addable_without_credentials,
    annotate,
    cached_toolkits,
    primary_category,
    search_toolkits,
    takes_users_key,
)
from app.services.integrations.addable_apps import AddableApp, directory_app
from app.services.integrations.catalog_lookup import (
    catalog_connectors_named,
    request_words,
    surface_rank,
)
from app.services.integrations.community_service import list_community_integrations
from app.services.integrations.my_integrations import get_my_integrations
from app.services.providers.provider_credentials_service import (
    resolve as resolve_provider_config,
)


async def match_public_integrations(
    query: str, *, exclude_ids: set[str], limit: int
) -> list[CommunityIntegrationItem]:
    """Return up to limit marketplace integrations matching query, excluding exclude_ids.

    Over-fetches by the excluded count so an excluded entry ranking above the
    limit cannot crowd out a valid one.
    """
    excluded = {integration_id.lower() for integration_id in exclude_ids}
    community = await list_community_integrations(search=query, limit=limit + len(excluded))
    return [item for item in community.integrations if item.integration_id.lower() not in excluded][
        :limit
    ]


def match_integration(items: list[MyIntegrationItem], name: str) -> MyIntegrationItem | None:
    """Return the item whose id or name equals name, else the platform one whose short name does.

    Case-insensitive. The user's own custom integration wins over a platform namesake.
    """
    needle = name.strip().lower()
    if not needle:
        return None
    by_priority = sorted(items, key=lambda item: item.source != "custom")
    by_id_or_name = next(
        (item for item in by_priority if needle in (item.id.lower(), item.name.lower())), None
    )
    if by_id_or_name is not None:
        return by_id_or_name
    platform = find_integration_by_name(needle)
    if platform is None:
        return None
    return next((item for item in by_priority if item.id == platform.id), None)


def _one_per_provider(
    items: list[MyIntegrationItem], query: str
) -> list[tuple[MyIntegrationItem, list[str]]]:
    """Pair the best item per provider for query with the ids of the others it stands for."""
    words = request_words(query)
    ranked = sorted(items, key=lambda item: surface_rank(item.id, item.name, words))
    leads: dict[str, tuple[MyIntegrationItem, list[str]]] = {}
    for item in ranked:
        integration = get_integration_by_id(item.id)
        provider = integration.provider_key if integration else item.id
        if provider in leads:
            leads[provider][1].append(item.id)
        else:
            leads[provider] = (item, [])
    return list(leads.values())


def _own_hit(item: MyIntegrationItem, alternatives: list[str]) -> FoundIntegration:
    hit = FoundIntegration(
        id=item.id,
        name=item.name,
        description=one_line(item.description),
        category=item.category,
        source=item.source,
        status=item.status,
        slug=item.slug,
        icon_url=item.icon_url,
    )
    if alternatives:
        hit["alternatives"] = alternatives
    return hit


def _public_hit(item: CommunityIntegrationItem) -> FoundIntegration:
    return FoundIntegration(
        id=item.integration_id,
        name=item.name,
        description=one_line(item.description),
        category=item.category,
        source="public",
        status="not_added",
        slug=item.slug,
        icon_url=item.icon_url,
    )


def _directory_hit(app: AddableApp) -> FoundIntegration:
    return FoundIntegration(
        id=app.slug,
        name=app.name,
        description=app.description,
        category=app.item.category,
        source="platform",
        status="not_added",
        slug=app.slug,
        icon_url=app.item.icon_url,
    )


def _composio_hit(toolkit: ComposioToolkit) -> FoundIntegration:
    return FoundIntegration(
        id=toolkit.slug,
        name=toolkit.name,
        description=one_line(toolkit.description),
        category=primary_category(toolkit),
        source="composio",
        # Without a Composio-managed sign-in, an admin must enter the app's own credentials first.
        status="not_added" if addable_without_credentials(toolkit) else "needs_setup",
        slug=None,
        icon_url=toolkit.logo,
    )


async def _composio_toolkits(
    query: str, *, exclude_ids: set[str], exclude_names: set[str]
) -> list[ComposioToolkit]:
    """Catalogue toolkits matching query that have a sign-in, best match first.

    Empty when this instance has no Composio key: there is no catalogue to offer.
    """
    if await resolve_provider_config(CredentialProviderName.COMPOSIO) is None:
        return []
    candidates = [
        toolkit
        for toolkit in search_toolkits(await cached_toolkits(), query, None)
        if not toolkit.no_auth
        # One that asks for a key loses to the connector GAIA ships for it.
        and (not takes_users_key(toolkit) or not catalog_connectors_named(toolkit.slug))
        and toolkit.slug.lower() not in exclude_ids
        and toolkit.name.lower() not in exclude_names
    ]
    available = {entry.slug for entry in await annotate(candidates) if entry.status == "available"}
    return [toolkit for toolkit in candidates if toolkit.slug in available]


async def find_integrations(user_id: str, query: str) -> FindIntegrationsResult:
    """Find the user's own integrations, plus ones they could add when query is not blank.

    Own integrations come first (connected first), then marketplace hits, companies'
    own servers from the MCP directory, then Composio catalogue toolkits. Errors from the marketplace or the catalogue
    propagate: an empty answer would read as "nothing exists".
    """
    mine = (await get_my_integrations(user_id)).integrations
    matches = build_search_matcher(query)
    own = [
        item
        for item in mine
        if item.available
        and matches(f"{item.id} {item.name} {item.category} {item.description}".lower())
    ]
    # A query names one thing: a provider reachable several ways (its integration, its CLI)
    # is one hit, the way the request reads, naming the others as alternatives.
    # Listing everything keeps every integration.
    own_hits = _one_per_provider(own, query) if query.strip() else [(item, []) for item in own]
    # Connected first: if a cap ever bites, what gets dropped is an integration
    # the user has not set up, never one they can already use.
    own_hits.sort(key=lambda hit: hit[0].status != IntegrationStatus.CONNECTED)
    own_shown = own_hits[:MAX_MY_INTEGRATIONS_RESULTS]
    hits = [_own_hit(item, alternatives) for item, alternatives in own_shown]
    truncated = len(own_hits) > len(own_shown)

    if not query.strip():
        return FindIntegrationsResult(integrations=hits, truncated=truncated, query=query)

    owned_ids = {item.id.lower() for item in mine}
    servers = [
        app
        for app in search_toolkits([directory_app(i) for i in MCP_DIRECTORY], query, None)
        if app.slug not in owned_ids
    ]
    servers_shown = servers[:MAX_SUGGESTED_FOR_LLM]
    # The company's own server stands for its Composio toolkit.
    listed_names = {name.lower() for name in (*(i.name for i in mine), *(a.name for a in servers))}
    public, toolkits = await asyncio.gather(
        match_public_integrations(
            query, exclude_ids=owned_ids, limit=MAX_INTEGRATION_SEARCH_RESULTS + 1
        ),
        _composio_toolkits(query, exclude_ids=owned_ids, exclude_names=listed_names),
    )
    public_shown = public[:MAX_INTEGRATION_SEARCH_RESULTS]
    hits.extend(_public_hit(item) for item in public_shown)
    hits.extend(_directory_hit(app) for app in servers_shown)
    listed_ids = {item.integration_id.lower() for item in public_shown}
    new_toolkits = [toolkit for toolkit in toolkits if toolkit.slug.lower() not in listed_ids]
    toolkits_shown = new_toolkits[:MAX_SUGGESTED_FOR_LLM]
    hits.extend(_composio_hit(toolkit) for toolkit in toolkits_shown)
    truncated = (
        truncated
        or len(public) > len(public_shown)
        or len(servers) > len(servers_shown)
        or len(new_toolkits) > len(toolkits_shown)
    )
    return FindIntegrationsResult(integrations=hits, truncated=truncated, query=query)
