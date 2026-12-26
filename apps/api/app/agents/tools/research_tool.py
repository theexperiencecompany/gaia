import asyncio
import time
from typing import Annotated, cast

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool
from langgraph.types import StreamWriter
from pydantic import BaseModel, ConfigDict

from app.agents.tools.research_utils import (
    RankedUrl,
    build_research_cache_key,
    decompose_research_queries,
    rank_and_deduplicate_urls,
)
from app.constants.cache import ONE_HOUR_TTL
from app.constants.log_tags import LogTag
from app.constants.search import (
    CRAWL4AI_PAGE_TIMEOUT_MS,
    DEEP_RESEARCH_CRAWL4AI_BATCH_TIMEOUT_SECONDS,
    DEEP_RESEARCH_CRAWL4AI_SEMAPHORE_COUNT,
    DEEP_RESEARCH_FALLBACK_SEMAPHORE_COUNT,
    SEARCH_DOWN_NOTE,
    SEARCH_PARTLY_DOWN_NOTE,
)
from app.db.redis import get_cache, set_cache
from app.decorators import with_doc, with_rate_limiting
from app.models.agent_models import current_stream_writer, get_user_id
from app.models.web_search_models import ResearchSearchResult
from app.templates.docstrings.research_tool_docs import (
    DEEP_RESEARCH,
    RESEARCH_INSTRUCTIONS,
)
from app.utils.crawl4ai_utils import CrawlBatchParams, batch_fetch_with_crawl4ai
from app.utils.errors import SearchUnavailableError
from app.utils.search import search_for_research
from app.utils.webpage_fetch import fetch_with_httpx
from shared.py.wide_events import log


class ResearchSource(RankedUrl):
    """One ranked source with the fetched page layered on — a sources entry."""

    model_config = ConfigDict(extra="forbid")

    content: str | None
    fetch_error: str | None


class ResearchResult(BaseModel):
    """The research_data frame: what gets cached and what the tool returns."""

    model_config = ConfigDict(extra="forbid")

    query: str
    scope: str
    focus_areas: list[str]
    sub_queries: list[str]
    sources: list[ResearchSource]
    source_count: int
    authoritative_urls: list[str]
    depth: int
    elapsed_seconds: float
    failed_sources: int
    error: str | None
    integrity_note: str


_INTEGRITY_NOTE = (
    "All URLs in `sources` and `authoritative_urls` were returned by real search "
    "queries. Only cite URLs from this list; never invent or guess URLs."
)


async def _run_searches(
    sub_queries: list[str], writer: StreamWriter
) -> list[ResearchSearchResult | BaseException]:
    """Every sub-query searched in parallel; a failed search rides along as its exception."""
    writer({"progress": f"Running {len(sub_queries)} parallel searches..."})

    async def _resilient_search(q: str) -> ResearchSearchResult:
        # search_for_research is @Cacheable-wrapped, which types its return
        # Awaitable[Any] (app/decorators/caching.py); parsed back into the
        # wrapped function's own declared return here.
        return ResearchSearchResult.model_validate(await search_for_research(q, count=5))

    search_results = await asyncio.gather(
        *[_resilient_search(q) for q in sub_queries],
        return_exceptions=True,
    )

    non_empty = [r for r in search_results if isinstance(r, ResearchSearchResult) and r.results]
    total_raw_urls = sum(len(r.results) for r in non_empty)
    writer(
        {
            "progress": (
                f"{len(non_empty)}/{len(sub_queries)} searches returned results "
                f"({total_raw_urls} total URLs before deduplication)"
            )
        }
    )
    return search_results


async def _fetch_sources(
    ranked_urls: list[RankedUrl], query: str, writer: StreamWriter
) -> list[ResearchSource]:
    """Batch crawl4ai fetch, then per-URL httpx and search-snippet fallbacks."""
    writer({"progress": "Fetching sources..."})
    urls_to_fetch = [u.url for u in ranked_urls]
    crawl4ai_contents, crawl4ai_errors = await batch_fetch_with_crawl4ai(
        urls_to_fetch,
        CrawlBatchParams(
            page_timeout_ms=CRAWL4AI_PAGE_TIMEOUT_MS,
            total_timeout_seconds=DEEP_RESEARCH_CRAWL4AI_BATCH_TIMEOUT_SECONDS,
            semaphore_count=DEEP_RESEARCH_CRAWL4AI_SEMAPHORE_COUNT,
            content_query=query,
        ),
    )
    return await _fetch_source_contents(ranked_urls, crawl4ai_contents, crawl4ai_errors, writer)


async def _fetch_source_contents(
    ranked_urls: list[RankedUrl],
    crawl4ai_contents: dict[str, str],
    crawl4ai_errors: dict[str, str],
    writer: StreamWriter,
) -> list[ResearchSource]:
    """Resolve each ranked URL to page content, tiered: batch crawl4ai, then httpx, then snippet."""
    semaphore = asyncio.Semaphore(DEEP_RESEARCH_FALLBACK_SEMAPHORE_COUNT)
    fetch_counter = 0
    total_urls = len(ranked_urls)

    def _source(
        url_info: RankedUrl, content: str | None, fetch_error: str | None
    ) -> ResearchSource:
        return ResearchSource(
            **url_info.model_dump(mode="json"),  # pragma: no mutate -- RankedUrl is all primitives
            content=content,
            fetch_error=fetch_error,
        )

    async def _bounded_fetch(url_info: RankedUrl) -> ResearchSource:
        nonlocal fetch_counter
        async with semaphore:
            url = url_info.url
            errors: list[str] = []

            batch_content = crawl4ai_contents.get(url)
            if batch_content and batch_content.strip():
                fetch_counter += 1
                writer({"progress": f"Fetched source {fetch_counter}/{total_urls}..."})
                return _source(url_info, batch_content, None)

            crawl_error = crawl4ai_errors.get(url)
            if crawl_error:
                errors.append(f"crawl4ai: {crawl_error}")
            else:
                errors.append("crawl4ai: returned no content")

            # Tier 2: httpx + BeautifulSoup (always available)
            try:
                content = await fetch_with_httpx(url)
                fetch_counter += 1
                writer({"progress": f"Fetched source {fetch_counter}/{total_urls}..."})
                return _source(url_info, content, None)
            except Exception as e:
                errors.append(f"httpx: {e}")

            # Tier 3: fall back to search snippet
            fetch_counter += 1
            snippet = url_info.snippet.strip()
            if snippet:
                log.warning(f"{LogTag.TOOL} All fetchers failed, using search snippet", url=url)
                return _source(
                    url_info,
                    f"[Snippet only: full page unavailable]\n\n{snippet}",
                    "; ".join(errors),
                )
            log.warning(
                f"{LogTag.TOOL} All fetchers failed and no snippet to fall back on",
                url=url,
                error="; ".join(errors),
            )
            return _source(url_info, None, "; ".join(errors))

    return await asyncio.gather(*[_bounded_fetch(u) for u in ranked_urls])


@tool
@with_rate_limiting("deep_research")
@with_doc(DEEP_RESEARCH)
async def deep_research(
    config: RunnableConfig,
    query: Annotated[str, "The main research question or topic to investigate"],
    scope: Annotated[
        str,
        "Specific angle or focus (e.g. 'technical implementation', 'market trends', 'historical context')",
    ] = "",
    depth: Annotated[
        int,
        "Research depth: 1=quick (3 searches, 5 sources), 2=standard (6 searches, 10 sources), 3=deep (9 searches, 20 sources)",
    ] = 2,
    focus_areas: Annotated[
        list[str] | None,
        "Specific subtopics or aspects to prioritize (e.g. ['performance', 'cost', 'adoption'])",
    ] = None,
) -> dict[str, object]:
    # The return is an open JSON object, not a model: the exit branches return
    # different key sets, the cache-hit branch spreads a Redis-deserialized
    # payload, and a LangChain tool serializes a dict (not a model) as JSON.
    log.set(tool={"name": "deep_research", "action": "research"})
    focus_areas = focus_areas or []
    get_user_id(config)  # a run that names no user is refused before any fetch

    writer = current_stream_writer()
    start_time = time.time()
    if depth not in (1, 2, 3):
        return {
            "error": "Invalid depth. Use 1 (quick), 2 (standard), or 3 (deep).",
            "query": query,
            "data": None,
        }
    max_sources_by_depth = {1: 5, 2: 10, 3: 20}
    max_sources = max_sources_by_depth[depth]

    # ── Phase 0: Full-result cache check ────────────────────────────────────
    cache_key = build_research_cache_key(query, scope, focus_areas, depth)
    cached_result = cast("dict[str, object] | None", await get_cache(cache_key))
    if cached_result:
        writer({"progress": "Loaded research from cache!"})
        writer({"research_data": cached_result})
        return {
            **cached_result,
            "cached": True,
            "instructions": RESEARCH_INSTRUCTIONS,
        }

    try:
        # ── Phase 1: Query decomposition ────────────────────────────────────
        writer({"progress": "Planning research strategy..."})
        focus_areas_str = " | ".join(focus_areas) if focus_areas else ""
        sub_queries = await decompose_research_queries(query, scope, focus_areas_str, depth)
        writer(
            {
                "progress": f"Generated {len(sub_queries)} targeted search queries",
                "research_queries": sub_queries,
            }
        )

        # ── Phase 2: Parallel searches ────────────────────────────────────────
        search_results = await _run_searches(sub_queries, writer)

        # ── Phase 3: Deduplicate + rank URLs ────────────────────────────────
        ranked_urls = rank_and_deduplicate_urls(search_results, max_urls=max_sources)
        found_urls = [u.url for u in ranked_urls]
        writer(
            {
                "progress": f"Found {len(ranked_urls)} unique sources, fetching full content...",
                "found_urls": found_urls,
            }
        )

        down = sum(isinstance(r, SearchUnavailableError) for r in search_results)
        if not ranked_urls and down:
            note = SEARCH_DOWN_NOTE if down == len(search_results) else SEARCH_PARTLY_DOWN_NOTE
            return {"error": note, "query": query, "data": None}
        if not ranked_urls:
            return {
                "error": (
                    "Search returned no results for the given query. "
                    "No URLs were found: do not fabricate links. "
                    "Try broadening the search or inform the user that no sources were found."
                ),
                "query": query,
                "searched_queries": sub_queries,
                "source_count": 0,
                "data": None,
            }

        # ── Phase 4: Batch crawl4ai fetch + bounded fallback fetches ─────────
        sources = await _fetch_sources(ranked_urls, query, writer)

        valid_sources = [s for s in sources if s.content]
        failed_count = len(sources) - len(valid_sources)

        elapsed = round(time.time() - start_time, 2)
        writer(
            {
                "progress": (
                    f"Research complete! {len(valid_sources)} sources fetched "
                    f"({failed_count} failed) in {elapsed}s"
                )
            }
        )

        # ── Build result ─────────────────────────────────────────────────────
        # Include the authoritative list of real URLs so the LLM cannot fabricate others
        research = ResearchResult(
            query=query,
            scope=scope,
            focus_areas=focus_areas,
            sub_queries=sub_queries,
            sources=valid_sources,
            source_count=len(valid_sources),
            authoritative_urls=[s.url for s in valid_sources],
            depth=depth,
            elapsed_seconds=elapsed,
            failed_sources=failed_count,
            error=None,
            integrity_note=_INTEGRITY_NOTE,
        )
        result = cast(
            "dict[str, object]", research.model_dump(mode="json")
        )  # pragma: no mutate -- every field is JSON-native

        # Only cache when we have content — avoid masking transient fetch failures
        if valid_sources:
            await set_cache(cache_key, result, ttl=ONE_HOUR_TTL)

        writer({"research_data": result})

        return {
            **result,
            "cached": False,
            "instructions": RESEARCH_INSTRUCTIONS,
        }

    except Exception as e:
        log.error(f"{LogTag.TOOL} Deep research error", error_type=type(e).__name__, exc_info=True)
        return {"error": str(e), "query": query, "data": None}
