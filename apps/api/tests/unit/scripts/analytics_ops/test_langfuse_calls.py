"""Lost folds and digests are read off Langfuse's API as counts, each once, and never with their prompt."""

from __future__ import annotations

from dataclasses import asdict
from datetime import UTC, datetime, timedelta
import json
from typing import Any

import httpx
import pytest
from scripts.analytics_ops import langfuse_calls as module
from scripts.analytics_ops.langfuse_calls import LangfuseCalls, SeenCall, langfuse_calls

from app.agents.middleware import compaction
from app.config.settings import settings
from app.constants.llm_ledger import LlmStep

USER = "6a40d2f0c1b2a3d4e5f60718"
THREAD = "executor_8f2a1c4e-0b3d-4a71-9c62-5d8e1f0a7b34"
START = datetime(2026, 12, 16, tzinfo=UTC)
END = START + timedelta(days=1)
SECRET = "the user's divorce lawyer"
FOLD = {"lc_source": "summarization", "langgraph_node": "agent"}
TOOL_NODE = {"langgraph_node": "tools"}
DIGEST_PROMPT = [{"role": "system", "content": f"You compress tool outputs for an AI. {SECRET}"}]


def _generation(
    metadata: dict[str, Any], *, at: float = 0.0, prompt: object = SECRET, **changed: Any
) -> dict[str, Any]:
    started = START + timedelta(hours=5, seconds=at)
    return {
        "id": f"obs-{at}",
        "startTime": started.isoformat(),
        "endTime": (started + timedelta(seconds=3)).isoformat(),
        "model": "gpt-6-luna",
        "usageDetails": {
            "input": 9_000,
            "input_cache_read": 1_000,
            "input_cache_creation": 500,
            "output": 300,
            "output_reasoning": 200,
            "total": 11_000,
        },
        "metadata": {
            "llm_label": "executor_agent",
            "user_id": USER,
            "thread_id": THREAD,
            "langgraph_step": 4,
            **metadata,
        },
        "input": prompt,
        **changed,
    }


class _Langfuse:
    """Answers the observations API from a fixed list, filtered and paged as the real one does."""

    def __init__(self, generations: list[dict[str, Any]], page_size: int = 2) -> None:
        self.generations = generations
        self.page_size = page_size
        self.requests: list[httpx.QueryParams] = []
        self.failures = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        params = request.url.params
        self.requests.append(params)
        if self.failures:
            self.failures -= 1
            return httpx.Response(502)
        assert request.url.path == "/api/public/observations"
        matching = [
            each
            for each in self.generations
            if all(
                each["metadata"].get(rule["key"]) == rule["value"]
                for rule in json.loads(params.get("filter", "[]"))
            )
        ]
        page = int(params["page"])
        shown = matching[(page - 1) * self.page_size : page * self.page_size]
        pages = -(-len(matching) // self.page_size)
        return httpx.Response(200, json={"data": shown, "meta": {"totalPages": pages}})

    def reader(self) -> LangfuseCalls:
        return LangfuseCalls(
            httpx.AsyncClient(transport=httpx.MockTransport(self), base_url="http://langfuse.test")
        )


async def test_a_fold_is_read_as_its_counts_and_whose_it_was() -> None:
    [call] = await _Langfuse([_generation(FOLD)]).reader().lost(START, END)

    assert call == SeenCall(
        step=LlmStep.FOLD,
        started_at=START + timedelta(hours=5),
        ended_at=START + timedelta(hours=5, seconds=3),
        model="gpt-6-luna",
        agent_name="history_fold",
        user_id=USER,
        thread_id=THREAD,
        input_tokens=10_500,
        cached_tokens=1_000,
        cache_write_tokens=500,
        output_tokens=500,
        reasoning_tokens=200,
    )


async def test_no_word_of_a_prompt_leaves_the_reader() -> None:
    calls = await (
        _Langfuse([_generation(FOLD), _generation(TOOL_NODE, at=60, prompt=DIGEST_PROMPT)])
        .reader()
        .lost(START, END)
    )

    assert [call.step for call in calls] == [LlmStep.FOLD, LlmStep.DIGEST]
    assert SECRET not in str([asdict(call) for call in calls])


async def test_a_fold_that_already_wrote_its_row_is_not_lost() -> None:
    """Since #2748 folds go through ainvoke_llm; reading one back would count it twice."""
    langfuse = _Langfuse([_generation({**FOLD, "llm_label": "history_fold"})])

    assert await langfuse.reader().lost(START, END) == []


async def test_a_tools_own_helper_is_not_a_digest() -> None:
    """Every one-shot a tool makes runs in the tool node too, and always wrote its row."""
    langfuse = _Langfuse([_generation(TOOL_NODE, prompt="You judge approvals")])

    assert await langfuse.reader().lost(START, END) == []


async def test_a_fold_made_in_the_tool_node_is_one_fold() -> None:
    """Both filters return it."""
    langfuse = _Langfuse([_generation({**FOLD, **TOOL_NODE})])

    [call] = await langfuse.reader().lost(START, END)
    assert call.step is LlmStep.FOLD


async def test_copies_of_a_call_count_once() -> None:
    """786 folds listed on 2026-12-04 were 372 calls."""
    langfuse = _Langfuse([_generation(FOLD, at=at) for at in (0.0, 0.004, 0.035, 90.0)])

    calls = await langfuse.reader().lost(START, END)

    assert [(call.started_at - START).total_seconds() for call in calls] == [18_000.0, 18_090.0]


@pytest.mark.parametrize(
    "changed",
    [
        {"metadata": {**FOLD, "user_id": "6a40d2f0c1b2a3d4e5f60799"}},
        {"model": "gpt-5.6-luna"},
        {"usageDetails": {"input": 9_001, "output": 300}},
        {"usageDetails": {"input": 9_000, "input_cache_read": 1_001, "output": 300}},
        {"usageDetails": {"input": 9_000, "output": 301}},
    ],
    ids=["owner", "model", "input", "cached", "output"],
)
async def test_calls_that_differ_are_two_calls_however_close(changed: dict[str, Any]) -> None:
    same = _generation(FOLD, usageDetails={"input": 9_000, "output": 300})
    langfuse = _Langfuse([same, {**same, **changed}])

    assert len(await langfuse.reader().lost(START, END)) == 2


async def test_a_call_that_failed_before_using_anything_is_no_call() -> None:
    langfuse = _Langfuse(
        [
            _generation(FOLD, usageDetails=None),
            _generation(FOLD, at=10, endTime=None),
            _generation(FOLD, at=20, model=None),
        ]
    )

    assert await langfuse.reader().lost(START, END) == []


async def test_every_page_is_read_and_the_window_is_asked_for_in_utc() -> None:
    langfuse = _Langfuse([_generation(FOLD, at=10.0 * n) for n in range(5)])

    assert len(await langfuse.reader().around(START, END)) == 5
    assert [params["page"] for params in langfuse.requests] == ["1", "2", "3"]
    first = langfuse.requests[0]
    assert (first["type"], first["fromStartTime"], first["toStartTime"]) == (
        "GENERATION",
        "2026-12-16T00:00:00.000Z",
        "2026-12-17T00:00:00.000Z",
    )
    assert "filter" not in first


async def test_a_failed_page_is_asked_for_again(monkeypatch: pytest.MonkeyPatch) -> None:
    async def at_once(_seconds: float) -> None:
        return None

    monkeypatch.setattr("asyncio.sleep", at_once)
    langfuse = _Langfuse([_generation(FOLD)])
    langfuse.failures = 3

    assert len(await langfuse.reader().around(START, END)) == 1

    langfuse.failures = 4
    with pytest.raises(httpx.HTTPStatusError):
        await langfuse.reader().around(START, END)


async def test_it_opens_on_the_apps_own_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "LANGFUSE_HOST", "http://langfuse.test")
    monkeypatch.setattr(settings, "LANGFUSE_PUBLIC_KEY", "pk")
    monkeypatch.setattr(settings, "LANGFUSE_SECRET_KEY", "sk")

    async with langfuse_calls() as calls:
        client = calls._client
        assert client.base_url == "http://langfuse.test"
        assert client.auth is not None
        request = next(client.auth.auth_flow(client.build_request("GET", "/")))

    assert request.headers["Authorization"] == "Basic cGs6c2s="


async def test_missing_keys_stop_the_run_by_name() -> None:
    with pytest.raises(SystemExit, match="LANGFUSE_HOST"):
        async with langfuse_calls():
            pytest.fail("opened without keys")


def test_the_digest_is_told_by_the_prompt_it_is_really_sent() -> None:
    assert module._DIGEST_PROMPT in compaction._COMPACTION_SUMMARIZER_SYSTEM_PROMPT
