"""The community-integration search and browse service; the repository's own matching is proven on Postgres."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.constants.public_pages import PUBLIC_LIST_CACHE_PREFIXES, PublicPageDomain
from app.models.integration_models import PublicIntegrationSearchHit
from app.schemas.integrations.responses import CommunityIntegrationItem
from app.services.integrations import community_service
from tests.helpers import last_await

_SVC = "app.services.integrations.community_service"


def _hit(integration_id: str, category: str) -> SimpleNamespace:
    return SimpleNamespace(integration_id=integration_id, category=category)


def _as_items(rows: list[SimpleNamespace]) -> list[CommunityIntegrationItem]:
    """Stand-in for format_community_integrations, keeping id and category."""
    return [
        CommunityIntegrationItem(
            integration_id=r.integration_id,
            slug=r.integration_id,
            name=r.integration_id,
            description="",
            category=r.category,
        )
        for r in rows
    ]


async def test_semantic_search_results_respect_the_category_filter() -> None:
    """A category filter must constrain semantic-search hits too, not just the fallback: pgvector indexes no category."""
    hits = [
        PublicIntegrationSearchHit(integration_id="int-a", relevance_score=0.9),
        PublicIntegrationSearchHit(integration_id="int-b", relevance_score=0.9),
    ]
    hydrated = [_hit("int-a", "productivity"), _hit("int-b", "developer")]

    with (
        patch(f"{_SVC}.search_public_integrations", new=AsyncMock(return_value=hits)),
        patch(
            f"{_SVC}.integration_repository.community_by_ids",
            new=AsyncMock(return_value=hydrated),
        ),
        patch(f"{_SVC}.format_community_integrations", new=_as_items),
    ):
        result = await community_service._search_community_integrations(
            "notes", "productivity", limit=20, offset=0
        )

    assert [r.integration_id for r in result.integrations] == ["int-a"]
    assert result.total == 1


async def test_semantic_search_category_all_keeps_every_hit() -> None:
    """The "all" category is the no-filter sentinel."""
    hits = [
        PublicIntegrationSearchHit(integration_id="int-a", relevance_score=0.9),
        PublicIntegrationSearchHit(integration_id="int-b", relevance_score=0.9),
    ]
    hydrated = [_hit("int-a", "productivity"), _hit("int-b", "developer")]
    search = AsyncMock(return_value=hits)

    with (
        patch(f"{_SVC}.search_public_integrations", new=search),
        patch(
            f"{_SVC}.integration_repository.community_by_ids",
            new=AsyncMock(return_value=hydrated),
        ),
        patch(f"{_SVC}.format_community_integrations", new=_as_items),
    ):
        result = await community_service._search_community_integrations(
            "notes", "all", limit=20, offset=0
        )

    assert [r.integration_id for r in result.integrations] == ["int-a", "int-b"]
    search.assert_awaited_once_with(query="notes", limit=20)


async def test_semantic_hits_all_filtered_out_falls_back_to_the_db_path() -> None:
    """Every hit filtered out falls back to the database path, which can surface rows the vector search ranked below the cut."""
    hits = [PublicIntegrationSearchHit(integration_id="int-b", relevance_score=0.9)]
    hydrated = [_hit("int-b", "developer")]
    fallback = [_hit("int-c", "productivity")]

    with (
        patch(f"{_SVC}.search_public_integrations", new=AsyncMock(return_value=hits)),
        patch(
            f"{_SVC}.integration_repository.community_by_ids",
            new=AsyncMock(return_value=hydrated),
        ),
        patch(
            f"{_SVC}.integration_repository.count_community_search",
            new=AsyncMock(return_value=1),
        ),
        patch(
            f"{_SVC}.integration_repository.community_search",
            new=AsyncMock(return_value=fallback),
        ),
        patch(f"{_SVC}.format_community_integrations", new=_as_items),
    ):
        result = await community_service._search_community_integrations(
            "notes", "productivity", limit=20, offset=0
        )

    assert [r.integration_id for r in result.integrations] == ["int-c"]


async def test_vector_search_failure_propagates_instead_of_falling_back_to_the_db() -> None:
    database_search = AsyncMock(return_value=[])
    with (
        patch(
            f"{_SVC}.search_public_integrations",
            new=AsyncMock(side_effect=RuntimeError("pgvector down")),
        ),
        patch(f"{_SVC}.integration_repository.community_search", new=database_search),
    ):
        with pytest.raises(RuntimeError, match="pgvector down"):
            await community_service._search_community_integrations(
                "notes", "all", limit=20, offset=0
            )

    database_search.assert_not_awaited()


async def test_the_browse_list_is_cached_under_the_prefix_an_integration_change_clears() -> None:
    with (
        patch.object(community_service, "get_cache", AsyncMock(return_value=None)) as get_cache,
        patch.object(community_service, "set_cache", new_callable=AsyncMock) as set_cache,
        patch.object(community_service, "integration_repository") as repo,
    ):
        repo.count_community_browse = AsyncMock(return_value=0)
        repo.community_browse = AsyncMock(return_value=[])
        await community_service._browse_community_integrations("popular", "all", 100, 200)

    key = "marketplace:community:popular:all:100:200"
    get_cache.assert_awaited_once_with(key)
    assert last_await(set_cache).args[0] == key
    assert key.startswith(f"{PUBLIC_LIST_CACHE_PREFIXES[PublicPageDomain.INTEGRATIONS]}:")
