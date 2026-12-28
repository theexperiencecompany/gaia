"""Composio's toolkit catalog as the instance admin browses it.

The whole catalog (~1.6k toolkits, two Composio pages) is cached in Redis and
searched here, so typing in the browser costs no Composio round trip.
"""

from collections.abc import Sequence
from typing import Protocol, TypeVar

import composio_client
from composio_client.types.toolkit_list_response import Item as ToolkitListItem

from app.config.app_logos import own_logo
from app.config.oauth_config import OAUTH_INTEGRATIONS
from app.constants.cache import COMPOSIO_TOOLKIT_CATALOG_KEY, COMPOSIO_TOOLKIT_CATALOG_TTL
from app.constants.composio_categories import COMPOSIO_CATEGORIES
from app.constants.integrations import COMPOSIO_SELF_SERVE_SCHEMES, IntegrationCategory
from app.constants.providers import CredentialProviderName
from app.decorators.caching import Cacheable
from app.helpers.integration_helpers import build_search_patterns
from app.schemas.integrations.composio_setup import (
    ComposioCatalogEntry,
    ComposioCatalogResponse,
    ComposioToolkit,
    ComposioToolkitStatus,
)
from app.services.composio.app_details import app_details
from app.services.composio.auth_config_resolver import resolve_auth_configs
from app.services.composio.auth_config_setup import composio_key_rejected
from app.services.composio.composio_service import get_composio_service
from app.services.composio.instance_toolkits import stored_toolkits
from app.services.providers.provider_credentials_service import (
    resolve as resolve_provider_config,
)
from shared.py.wide_events import log


def _summary(item: ToolkitListItem) -> ComposioToolkit:
    slug = item.slug.lower()
    details = app_details().get(slug)
    return ComposioToolkit(
        slug=slug,
        name=details.name if details else item.name,
        description=details.description if details else item.meta.description,
        logo=own_logo(slug) or item.meta.logo or None,
        categories=[c.name for c in item.meta.categories],
        auth_schemes=list(item.auth_schemes or []),
        composio_managed=bool(item.composio_managed_auth_schemes),
        no_auth=bool(item.no_auth),
        tools_count=int(item.meta.tools_count),
        triggers_count=int(item.meta.triggers_count),
    )


@Cacheable(
    key_pattern=COMPOSIO_TOOLKIT_CATALOG_KEY,
    ttl=COMPOSIO_TOOLKIT_CATALOG_TTL,
)
async def cached_toolkits() -> list[ComposioToolkit]:
    """Return every toolkit in Composio's catalog, from cache when warm."""
    try:
        items = await get_composio_service().list_toolkits()
    except composio_client.AuthenticationError as e:
        raise composio_key_rejected(e) from e
    return [_summary(item) for item in items if not item.is_local_toolkit]


class SearchableApp(Protocol):
    """What the search reads of an app, whichever catalog it is from."""

    @property
    def slug(self) -> str: ...
    @property
    def name(self) -> str: ...
    @property
    def description(self) -> str: ...
    @property
    def categories(self) -> Sequence[str]: ...


_App = TypeVar("_App", bound=SearchableApp)


def _rank(toolkit: SearchableApp, query: str) -> int | None:
    """Lower ranks first; None drops the toolkit from the results.

    The whole query as one phrase ranks first (tiers 0-3). Failing that, the
    toolkit ranks by how many of the query's keywords its own text covers, so a
    multi-word need ("shared expense tracking") still finds "expense" apps.
    """
    name = toolkit.name.lower()
    tiers = (
        name.startswith(query) or toolkit.slug.startswith(query),
        query in name or query in toolkit.slug,
        any(query in c.lower() for c in toolkit.categories),
        query in toolkit.description.lower(),
    )
    phrase_rank = next((rank for rank, hit in enumerate(tiers) if hit), None)
    if phrase_rank is not None:
        return phrase_rank
    keywords = build_search_patterns(query)
    haystack = f"{toolkit.slug} {name} {' '.join(toolkit.categories)} {toolkit.description}".lower()
    coverage = sum(keyword.removesuffix("s") in haystack for keyword in keywords)
    if coverage == 0:
        return None
    return len(tiers) + len(keywords) - coverage


def search_toolkits(toolkits: Sequence[_App], query: str, category: str | None) -> list[_App]:
    """Filter by category, then order by how closely name, slug, category or description match."""
    in_category = [t for t in toolkits if category is None or category in t.categories]
    needle = query.strip().lower()
    if not needle:
        return in_category
    ranked = [(rank, t) for t in in_category if (rank := _rank(t, needle)) is not None]
    # sorted is stable, so toolkits of one rank keep Composio's order
    return [t for _, t in sorted(ranked, key=lambda entry: entry[0])]


def _normalize_toolkit_name(value: str) -> str:
    """Lowercase alphanumerics only, so "Google Calendar" == "google_calendar"."""
    return "".join(ch for ch in value.lower() if ch.isalnum())


async def find_toolkit(name: str) -> ComposioToolkit | None:
    """Return the catalog toolkit named exactly the given name, ignoring case and separators.

    Exact matching only: a fuzzy hit on a generic word ("notes", "search") must
    never silently add the wrong service.
    """
    normalized = _normalize_toolkit_name(name)
    if not normalized:
        return None
    return next(
        (
            toolkit
            for toolkit in await cached_toolkits()
            if normalized
            in (_normalize_toolkit_name(toolkit.slug), _normalize_toolkit_name(toolkit.name))
        ),
        None,
    )


def primary_category(toolkit: ComposioToolkit) -> IntegrationCategory:
    """Return the category GAIA files the toolkit under, else that of Composio's first category it knows, else OTHER."""
    if details := app_details().get(toolkit.slug):
        return details.category
    mapped = (COMPOSIO_CATEGORIES.get(name.lower()) for name in toolkit.categories)
    return next((category for category in mapped if category), IntegrationCategory.OTHER)


def addable_without_credentials(toolkit: ComposioToolkit) -> bool:
    """Whether a user can add the toolkit themselves: Composio's hosted page signs them in, or takes their own key."""
    return not toolkit.no_auth and (
        toolkit.composio_managed
        or any(scheme in COMPOSIO_SELF_SERVE_SCHEMES for scheme in toolkit.auth_schemes)
    )


def takes_users_key(toolkit: ComposioToolkit) -> bool:
    """Whether adding the toolkit asks the user for a key, where GAIA's own connector does it better."""
    return not toolkit.composio_managed and "DCR_OAUTH" not in toolkit.auth_schemes


async def annotate(toolkits: Sequence[ComposioToolkit]) -> list[ComposioCatalogEntry]:
    """Mark each toolkit built-in, enabled, available or unsupported on this instance."""
    resolved = await resolve_auth_configs()
    enabled = await stored_toolkits()
    code_by_toolkit = {
        i.composio_config.toolkit.lower(): i.id for i in OAUTH_INTEGRATIONS if i.composio_config
    }
    entries: list[ComposioCatalogEntry] = []
    for toolkit in toolkits:
        integration_id = code_by_toolkit.get(toolkit.slug) or (
            toolkit.slug if toolkit.slug in enabled else None
        )
        status: ComposioToolkitStatus
        if toolkit.slug in code_by_toolkit:
            status = "built_in"
        elif integration_id is not None:
            status = "enabled"
        elif toolkit.no_auth:
            status = "unsupported"
        else:
            status = "available"
        entries.append(
            ComposioCatalogEntry(
                **toolkit.model_dump(),
                status=status,
                integration_id=integration_id,
                set_up=integration_id is not None and integration_id in resolved,
            )
        )
    return entries


async def catalog_page(
    query: str, category: str | None, offset: int, limit: int
) -> ComposioCatalogResponse:
    """Return one page of the searched catalog with each entry's state here; empty without a Composio key."""
    if await resolve_provider_config(CredentialProviderName.COMPOSIO) is None:
        log.set_ns("composio_catalog", configured=False)
        return ComposioCatalogResponse(composio_configured=False, items=[], total=0, categories=[])
    toolkits = await cached_toolkits()
    matches = search_toolkits(toolkits, query, category)
    page = await annotate(matches[offset : offset + limit])
    categories = sorted({c for t in toolkits for c in t.categories})
    log.set_ns("composio_catalog", total=len(toolkits), matches=len(matches), page=len(page))
    return ComposioCatalogResponse(
        composio_configured=True, items=page, total=len(matches), categories=categories
    )
