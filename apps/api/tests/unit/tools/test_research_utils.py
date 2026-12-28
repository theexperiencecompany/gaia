"""Unit tests for research query decomposition and URL ranking.

decompose_research_queries hits a real LLM — the tests mock the LLM seam
(ainvoke_llm) and pin both the JSON-parse path and the deterministic
heuristic fallback, plus the cache key and the URL ranker.
"""

from collections.abc import Mapping
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from langchain_core.messages import HumanMessage
import pytest

from app.agents.tools.research_utils import (
    build_research_cache_key,
    decompose_research_queries,
    rank_and_deduplicate_urls,
)
from app.utils.log_identifiers import user_text_shape
from tests.helpers import captured_wide_event, last_await


def test_cache_key_is_stable_and_scope_aware() -> None:
    assert build_research_cache_key("q", "web", ["b", "a"], 2) == (
        build_research_cache_key("q", "web", ["a", "b"], 2)
    )
    assert build_research_cache_key("q", "web", ["a"], 2) != (
        build_research_cache_key("q", "web", ["a"], 3)
    )


async def test_decompose_parses_llm_json_response() -> None:
    response = AsyncMock()
    response.text = '["query one", "query two", "query three"]'
    query = f"unique-llm-path-{uuid4()}"
    model = object()
    with (
        patch("app.agents.tools.research_utils.ainvoke_llm", new_callable=AsyncMock) as llm,
        patch("app.agents.tools.research_utils.resolve_model", return_value=model),
    ):
        llm.return_value = response
        queries = await decompose_research_queries(query, "web", "", 1)

    assert queries == ["query one", "query two", "query three"]
    assert len(queries) == 3
    # The label becomes ``agent_name`` on the llm_call wide event, which is how
    # this lane's auxiliary COGS is told apart from every other one-shot helper.
    assert last_await(llm).kwargs["label"] == "research_queries"
    sent_model, messages = last_await(llm).args
    assert sent_model is model
    [message] = messages
    assert isinstance(message, HumanMessage)
    assert f"Topic: {query}" in message.content


@pytest.mark.regression
async def test_what_is_researched_is_logged_by_its_shape() -> None:
    query, scope = f"my divorce {uuid4()}", "custody in Ohio"
    with patch("app.agents.tools.research_utils.ainvoke_llm", new_callable=AsyncMock) as llm:
        llm.side_effect = RuntimeError("llm down")
        async with captured_wide_event() as event:
            await decompose_research_queries(query, scope, "", 1)

    assert event["research_query"] == user_text_shape(query)
    assert event["research_scope"] == user_text_shape(scope)


async def test_decompose_falls_back_to_heuristics_when_llm_fails() -> None:
    query = f"unique-fallback-path-{uuid4()}"
    with patch("app.agents.tools.research_utils.ainvoke_llm", new_callable=AsyncMock) as llm:
        llm.side_effect = RuntimeError("llm down")
        queries = await decompose_research_queries(query, "", "", 2)

    assert queries == [
        query,
        f"{query} overview",
        f"{query} key concepts",
        f"{query} latest developments",
        f"{query} technical overview",
        f"{query} best practices",
    ]


def test_rank_and_deduplicate_urls() -> None:
    results: list[Mapping[str, object] | BaseException] = [
        {"results": [{"url": "https://a.com", "title": "A", "score": "0.8"}]},
        {"results": [{"url": "https://a.com", "title": "A", "score": 0.9}]},
        {"results": [{"url": "not-a-url", "title": "skip"}]},
        Exception("search failed"),
    ]
    ranked = rank_and_deduplicate_urls(results, max_urls=1)

    assert len(ranked) == 1
    assert ranked[0].url == "https://a.com"
    assert ranked[0].appearances == 2
    assert ranked[0].score == pytest.approx(1.7)


def test_rank_weights_appearances_double_over_score() -> None:
    results = [
        {
            "results": [
                {"url": "https://x.com", "score": 0.1},
                {"url": "https://y.com", "score": 3.0},
                {"url": "https://z.com", "score": 2.1},
            ]
        },
        {"results": [{"url": "https://x.com", "score": 0.1}]},
    ]

    ranked = rank_and_deduplicate_urls(results, max_urls=3)

    # rank key = appearances * 2 + score: y 5.0 > x 4.2 > z 4.1
    assert [r.url for r in ranked] == ["https://y.com", "https://x.com", "https://z.com"]
