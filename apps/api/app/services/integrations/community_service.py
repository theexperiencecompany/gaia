"""Community marketplace service functions."""

from typing import cast

from app.constants.cache import COMMUNITY_CACHE_TTL
from app.constants.log_tags import LogTag
from app.constants.public_pages import COMMUNITY_INTEGRATIONS_CACHE_PREFIX
from app.db.chroma.public_integrations_store import search_public_integrations
from app.db.redis import get_cache, set_cache
from app.db.repositories.integrations import integration_repository
from app.models.integration_models import PublicIntegrationSearchHit
from app.schemas.integrations.responses import CommunityListResponse
from app.services.integrations.integration_service import (
    format_community_integrations,
)
from shared.py.wide_events import log


async def list_community_integrations(
    sort: str = "popular",
    category: str = "all",
    limit: int = 20,
    offset: int = 0,
    search: str | None = None,
) -> CommunityListResponse:
    """List public integrations for the community marketplace."""
    log.set(
        integration={
            "provider": category or "all",
            "action": "list_community_integrations",
        }
    )
    limit = min(limit, 100)

    # Search path - semantic search first, fallback to a database search
    if search and search.strip():
        return await _search_community_integrations(search.strip(), category, limit, offset)

    # Browse path - cached database query
    return await _browse_community_integrations(sort, category, limit, offset)


async def _search_community_integrations(
    query: str,
    category: str,
    limit: int,
    offset: int,
) -> CommunityListResponse:
    """Search community integrations with semantic search + database fallback."""
    # ChromaDB semantic search first; falls back to the database on infra errors since
    # search_public_integrations raises rather than returning an empty list.
    try:
        search_results = await search_public_integrations(
            query=query,
            limit=limit,
        )
    except Exception as e:
        log.warning(
            f"{LogTag.INTEGRATION} Semantic search unavailable, using database fallback",
            error=str(e),
            error_type=type(e).__name__,
        )
        search_results = []

    hits = [PublicIntegrationSearchHit.model_validate(result) for result in search_results]
    integration_ids = [hit.integration_id for hit in hits if hit.integration_id]

    if integration_ids:
        integrations = await integration_repository.community_by_ids(integration_ids)
        by_id = {i.integration_id: i for i in integrations}
        ordered = [by_id[iid] for iid in integration_ids if iid in by_id]

        # Filtered here, not in the vector search: ChromaDB only indexes
        # integration_id, so post-filtering can return fewer than `limit` rows.
        if category and category != "all":
            ordered = [i for i in ordered if i.category == category]

        # An empty result here falls through to the database path (as a no-hit
        # search does), which filters by category and may reach lower-ranked rows.
        if ordered:
            return CommunityListResponse(
                integrations=format_community_integrations(ordered),
                total=len(ordered),
                has_more=False,
            )

    # Fallback to the database substring search
    log.info(f"{LogTag.INTEGRATION} ChromaDB returned no results, falling back to the database")
    total = await integration_repository.count_community_search(query, category)
    integrations = await integration_repository.community_search(
        query, category, offset=offset, limit=limit
    )

    return CommunityListResponse(
        integrations=format_community_integrations(integrations),
        total=total,
        has_more=(offset + len(integrations)) < total,
    )


async def _browse_community_integrations(
    sort: str,
    category: str,
    limit: int,
    offset: int,
) -> CommunityListResponse:
    """Browse community integrations with caching."""
    cache_key = f"{COMMUNITY_INTEGRATIONS_CACHE_PREFIX}:{sort}:{category}:{limit}:{offset}"
    # Only the model_dump() written below lives under this key.
    cached = cast("dict[str, object] | None", await get_cache(cache_key))
    if cached:
        return CommunityListResponse.model_validate(cached)

    total = await integration_repository.count_community_browse(category)
    integrations = await integration_repository.community_browse(
        sort, category, offset=offset, limit=limit
    )

    response = CommunityListResponse(
        integrations=format_community_integrations(integrations),
        total=total,
        has_more=(offset + len(integrations)) < total,
    )

    await set_cache(cache_key, response.model_dump(), ttl=COMMUNITY_CACHE_TTL)
    return response
