"""Multi-provider web search with automatic failover and free-tier budgets.

Provider order (each falls through on error or empty results):
    Exa (20k/mo free) -> Tavily (1k) -> Brave ($5 credit) -> DuckDuckGo
    -> SearXNG (self-hosted, unlimited last resort)

Budget-capped providers stop before exceeding their free allowance, so the
self-hosted floor means search can never incur a bill. perform_search and
search_for_research are the cached entry points the agent tools and the
search API use — perform_search returns a typed WebSearchResult,
search_for_research a ResearchSearchResult.
"""

from app.constants.cache import WEB_SEARCH_CACHE_TTL
from app.decorators.caching import Cacheable
from app.models.web_search_models import (
    ResearchSearchResult,
    SearchResponse,
    SearchResultItem,
    WebSearchResult,
)
from app.utils.search.engine import SearchEngine
from app.utils.search.providers import default_providers

__all__ = [
    "ResearchSearchResult",
    "SearchResponse",
    "WebSearchResult",
    "perform_search",
    "search_for_research",
    "search_for_watch",
]


@Cacheable(
    key_pattern="search:{query}:{count}",
    ttl=WEB_SEARCH_CACHE_TTL,
    namespace="search",
    model=WebSearchResult,
)
async def perform_search(query: str, count: int) -> WebSearchResult:
    """Run the waterfall and return the web/images/answer result (cached)."""
    response = await SearchEngine().search(query, count)
    return WebSearchResult(
        web=response.results,
        images=response.images,
        answer=response.answer,
        query=query,
        provider=response.provider,
    )


@Cacheable(
    key_pattern="research_search:{query}:{count}",
    ttl=WEB_SEARCH_CACHE_TTL,
    namespace="search",
    model=ResearchSearchResult,
)
async def search_for_research(query: str, count: int = 5) -> ResearchSearchResult:
    """Run the waterfall for deep research; returns the results only (cached)."""
    response = await SearchEngine().search(query, count)
    return ResearchSearchResult(results=response.results)


async def search_for_watch(query: str, count: int) -> list[SearchResultItem]:
    """Search again for something that is watched for: never cached, and only on what costs nothing."""
    free = [provider for provider in default_providers() if not provider.monthly_free_limit]
    return (await SearchEngine(free).search(query, count)).results
