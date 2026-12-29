"""Unit tests for ToolDedupeMiddleware (in-run exact read-only tool call deduplication)."""

from __future__ import annotations

from typing import Any

from langchain.agents.middleware.types import ToolCallRequest
from langchain_core.messages import ToolCall, ToolMessage
from langgraph.types import Command
import pytest

from app.agents.middleware.executor import MiddlewareExecutor
from app.agents.middleware.loop_guard import LoopGuardMiddleware
from app.agents.middleware.tool_dedupe import (
    DEDUPE_CACHE_HEADER,
    DEDUPE_CACHEABLE_TOOLS,
    TOOL_DEDUPE_HIT_KWARG,
    ToolDedupeMiddleware,
)
from app.constants.llm import LOOP_GUARD_STOP_REPEAT, LOOP_GUARD_WARN_REPEAT
from shared.py.wide_events import log, wide_task
from tests.helpers import tool_call_request

pytestmark = pytest.mark.unit


def _req(
    name: str,
    args: dict[str, Any],
    *,
    call_id: str = "call-1",
    user_id: str | None = "507f1f77bcf86cd799439011",
    thread_id: str | None = "thread-1",
    root_request_id: str | None = "req-1",
) -> ToolCallRequest:
    configurable: dict[str, Any] = {}
    if user_id is not None:
        configurable["user_id"] = user_id
    if thread_id is not None:
        configurable["thread_id"] = thread_id
    if root_request_id is not None:
        configurable["root_request_id"] = root_request_id
    return tool_call_request(
        ToolCall(name=name, args=args, id=call_id),
        configurable=configurable,
        state={"messages": []},
    )


async def test_exact_duplicate_readonly_call_hits_cache_and_skips_handler() -> None:
    mw = ToolDedupeMiddleware()
    calls = 0

    async def handler(request: ToolCallRequest) -> ToolMessage:
        nonlocal calls
        calls += 1
        return ToolMessage(
            content=f"result-{calls}",
            tool_call_id=str(request.tool_call["id"]),
            name=request.tool_call["name"],
            artifact={"source": "search", "items": [1, 2]},
            additional_kwargs={"origin": "fresh"},
        )

    first = await mw.awrap_tool_call(
        _req("web_search_tool", {"query_text": "gaia", "limit": 5}, call_id="c1"),
        handler,
    )
    # Reordered dict keys must normalize to the exact same cache key.
    second = await mw.awrap_tool_call(
        _req("web_search_tool", {"limit": 5, "query_text": "gaia"}, call_id="c2"),
        handler,
    )

    assert calls == 1
    assert isinstance(first, ToolMessage)
    assert isinstance(second, ToolMessage)
    assert first.content == "result-1"
    assert second.tool_call_id == "c2"
    assert second.name == "web_search_tool"
    assert second.status == "success"
    assert second.content == f"{DEDUPE_CACHE_HEADER}result-1"
    assert second.artifact == {"source": "search", "items": [1, 2]}
    assert second.additional_kwargs["origin"] == "fresh"
    assert second.additional_kwargs[TOOL_DEDUPE_HIT_KWARG] is True


@pytest.mark.parametrize("tool_name", sorted(DEDUPE_CACHEABLE_TOOLS))
async def test_every_allowlisted_readonly_tool_is_deduplicated(tool_name: str) -> None:
    mw = ToolDedupeMiddleware()
    calls = 0

    async def handler(request: ToolCallRequest) -> ToolMessage:
        nonlocal calls
        calls += 1
        return ToolMessage(
            content=f"ok-{calls}",
            tool_call_id=str(request.tool_call["id"]),
            name=tool_name,
        )

    await mw.awrap_tool_call(_req(tool_name, {"q": "same"}, call_id="c1"), handler)
    second = await mw.awrap_tool_call(_req(tool_name, {"q": "same"}, call_id="c2"), handler)

    assert calls == 1
    assert isinstance(second, ToolMessage)
    assert second.additional_kwargs.get(TOOL_DEDUPE_HIT_KWARG) is True


async def test_different_arguments_do_not_collide() -> None:
    mw = ToolDedupeMiddleware()
    calls = 0

    async def handler(request: ToolCallRequest) -> ToolMessage:
        nonlocal calls
        calls += 1
        return ToolMessage(
            content=f"query={request.tool_call['args']['query_text']}",
            tool_call_id=str(request.tool_call["id"]),
            name="web_search_tool",
        )

    r1 = await mw.awrap_tool_call(
        _req("web_search_tool", {"query_text": "a"}, call_id="c1"), handler
    )
    r2 = await mw.awrap_tool_call(
        _req("web_search_tool", {"query_text": "b"}, call_id="c2"), handler
    )

    assert calls == 2
    assert isinstance(r1, ToolMessage) and r1.content == "query=a"
    assert isinstance(r2, ToolMessage) and r2.content == "query=b"


@pytest.mark.parametrize(
    ("tool_name", "failed_message"),
    [
        (
            "web_search_tool",
            ToolMessage(
                content="timeout", tool_call_id="c1", name="web_search_tool", status="error"
            ),
        ),
        (
            "web_search_tool",
            ToolMessage(
                content='{"error": "Search temporarily down"}',
                tool_call_id="c1",
                name="web_search_tool",
            ),
        ),
        (
            "read",
            ToolMessage(
                content="Error: file not found",
                tool_call_id="c1",
                name="read",
            ),
        ),
        (
            "fetch_webpages",
            ToolMessage(
                content='{"webpage_data": "\\n[Fetch failed for https://a.example: timeout]\\n"}',
                tool_call_id="c1",
                name="fetch_webpages",
            ),
        ),
    ],
)
async def test_failed_results_are_never_cached_so_retries_execute(
    tool_name: str,
    failed_message: ToolMessage,
) -> None:
    mw = ToolDedupeMiddleware()
    calls = 0

    async def handler(request: ToolCallRequest) -> ToolMessage:
        nonlocal calls
        calls += 1
        if calls == 1:
            return failed_message
        return ToolMessage(
            content="recovered-payload",
            tool_call_id=str(request.tool_call["id"]),
            name=tool_name,
        )

    first = await mw.awrap_tool_call(_req(tool_name, {"target": "x"}, call_id="c1"), handler)
    second = await mw.awrap_tool_call(_req(tool_name, {"target": "x"}, call_id="c2"), handler)
    third = await mw.awrap_tool_call(_req(tool_name, {"target": "x"}, call_id="c3"), handler)

    assert calls == 2
    assert first is failed_message
    assert isinstance(second, ToolMessage) and second.content == "recovered-payload"
    assert isinstance(third, ToolMessage)
    assert third.content == f"{DEDUPE_CACHE_HEADER}recovered-payload"


@pytest.mark.parametrize(
    "tool_name",
    [
        "bash",
        "write",
        "edit",
        "browser_open",
        "browser_click",
        "finish_task",
        "ask_user",
        "GMAIL_SEND_EMAIL",
    ],
)
async def test_mutating_and_stateful_tools_are_never_cached(tool_name: str) -> None:
    mw = ToolDedupeMiddleware()
    calls = 0

    async def handler(request: ToolCallRequest) -> ToolMessage:
        nonlocal calls
        calls += 1
        return ToolMessage(
            content=f"run-{calls}",
            tool_call_id=str(request.tool_call["id"]),
            name=tool_name,
        )

    r1 = await mw.awrap_tool_call(_req(tool_name, {"arg": "same"}, call_id="c1"), handler)
    r2 = await mw.awrap_tool_call(_req(tool_name, {"arg": "same"}, call_id="c2"), handler)

    assert calls == 2
    assert isinstance(r1, ToolMessage) and r1.content == "run-1"
    assert isinstance(r2, ToolMessage) and r2.content == "run-2"


@pytest.mark.parametrize("mutator", ["bash", "write", "edit"])
async def test_mutating_tools_invalidate_file_reads_but_preserve_web_cache(mutator: str) -> None:
    mw = ToolDedupeMiddleware()
    file_version = 1
    read_calls = 0
    grep_calls = 0
    web_calls = 0

    async def handler(request: ToolCallRequest) -> ToolMessage:
        nonlocal file_version, read_calls, grep_calls, web_calls
        name = request.tool_call["name"]
        call_id = str(request.tool_call["id"])
        if name == "read":
            read_calls += 1
            return ToolMessage(content=f"file-v{file_version}", tool_call_id=call_id, name=name)
        if name == "grep":
            grep_calls += 1
            return ToolMessage(content=f"grep-v{file_version}", tool_call_id=call_id, name=name)
        if name == "web_search_tool":
            web_calls += 1
            return ToolMessage(content=f"web-{web_calls}", tool_call_id=call_id, name=name)
        file_version += 1
        return ToolMessage(content="mutated", tool_call_id=call_id, name=name)

    await mw.awrap_tool_call(_req("read", {"path": "notes.txt"}, call_id="c1"), handler)
    await mw.awrap_tool_call(_req("grep", {"pattern": "todo"}, call_id="c2"), handler)
    await mw.awrap_tool_call(_req("web_search_tool", {"query_text": "docs"}, call_id="c3"), handler)

    # Before mutation: all three hit cache.
    await mw.awrap_tool_call(_req("read", {"path": "notes.txt"}, call_id="c4"), handler)
    await mw.awrap_tool_call(_req("grep", {"pattern": "todo"}, call_id="c5"), handler)
    await mw.awrap_tool_call(_req("web_search_tool", {"query_text": "docs"}, call_id="c6"), handler)
    assert (read_calls, grep_calls, web_calls) == (1, 1, 1)

    # Mutating tool runs -> invalidates disk-backed reads, keeps external lookups.
    await mw.awrap_tool_call(_req(mutator, {"cmd": "echo hi > notes.txt"}, call_id="c7"), handler)

    fresh_read = await mw.awrap_tool_call(
        _req("read", {"path": "notes.txt"}, call_id="c8"), handler
    )
    fresh_grep = await mw.awrap_tool_call(_req("grep", {"pattern": "todo"}, call_id="c9"), handler)
    cached_web = await mw.awrap_tool_call(
        _req("web_search_tool", {"query_text": "docs"}, call_id="c10"), handler
    )

    assert (read_calls, grep_calls, web_calls) == (2, 2, 1)
    assert isinstance(fresh_read, ToolMessage) and fresh_read.content == "file-v2"
    assert isinstance(fresh_grep, ToolMessage) and fresh_grep.content == "grep-v2"
    assert isinstance(cached_web, ToolMessage)
    assert cached_web.content == f"{DEDUPE_CACHE_HEADER}web-1"


async def test_mutating_tool_that_raises_still_invalidates_file_reads() -> None:
    mw = ToolDedupeMiddleware()
    read_calls = 0

    async def read_handler(request: ToolCallRequest) -> ToolMessage:
        nonlocal read_calls
        read_calls += 1
        return ToolMessage(
            content=f"v{read_calls}",
            tool_call_id=str(request.tool_call["id"]),
            name="read",
        )

    async def failing_bash(_request: ToolCallRequest) -> ToolMessage:
        raise RuntimeError("bash crashed after partial write")

    await mw.awrap_tool_call(_req("read", {"path": "a.txt"}, call_id="c1"), read_handler)
    with pytest.raises(RuntimeError, match="bash crashed"):
        await mw.awrap_tool_call(_req("bash", {"command": "mutate"}, call_id="c2"), failing_bash)

    after = await mw.awrap_tool_call(_req("read", {"path": "a.txt"}, call_id="c3"), read_handler)
    assert read_calls == 2
    assert isinstance(after, ToolMessage) and after.content == "v2"


async def test_strict_isolation_across_runs_threads_users_and_unscoped_calls() -> None:
    mw = ToolDedupeMiddleware()
    calls = 0

    async def handler(request: ToolCallRequest) -> ToolMessage:
        nonlocal calls
        calls += 1
        return ToolMessage(
            content=f"call-{calls}",
            tool_call_id=str(request.tool_call["id"]),
            name="get_weather",
        )

    # Run A caches.
    r_a1 = await mw.awrap_tool_call(
        _req(
            "get_weather",
            {"city": "Pune"},
            call_id="a1",
            user_id="u1",
            thread_id="t1",
            root_request_id="r1",
        ),
        handler,
    )
    # Run B (different root_request_id) must NOT see Run A's cache.
    r_b = await mw.awrap_tool_call(
        _req(
            "get_weather",
            {"city": "Pune"},
            call_id="b1",
            user_id="u1",
            thread_id="t1",
            root_request_id="r2",
        ),
        handler,
    )
    # Different user_id must NOT see Run A's cache.
    r_u2 = await mw.awrap_tool_call(
        _req(
            "get_weather",
            {"city": "Pune"},
            call_id="u2",
            user_id="u2",
            thread_id="t1",
            root_request_id="r1",
        ),
        handler,
    )
    # Different thread_id must NOT see Run A's cache.
    r_t2 = await mw.awrap_tool_call(
        _req(
            "get_weather",
            {"city": "Pune"},
            call_id="t2",
            user_id="u1",
            thread_id="t2",
            root_request_id="r1",
        ),
        handler,
    )
    # Unscoped calls (no thread_id and no root_request_id) never share state.
    r_unscoped1 = await mw.awrap_tool_call(
        _req(
            "get_weather",
            {"city": "Pune"},
            call_id="x1",
            user_id=None,
            thread_id=None,
            root_request_id=None,
        ),
        handler,
    )
    r_unscoped2 = await mw.awrap_tool_call(
        _req(
            "get_weather",
            {"city": "Pune"},
            call_id="x2",
            user_id=None,
            thread_id=None,
            root_request_id=None,
        ),
        handler,
    )

    assert calls == 6
    assert [
        m.content
        for m in (r_a1, r_b, r_u2, r_t2, r_unscoped1, r_unscoped2)
        if isinstance(m, ToolMessage)
    ] == [
        "call-1",
        "call-2",
        "call-3",
        "call-4",
        "call-5",
        "call-6",
    ]


async def test_cached_snapshot_is_isolated_from_downstream_mutation_and_handles_multimodal_content() -> (
    None
):
    mw = ToolDedupeMiddleware()
    calls = 0

    async def handler(request: ToolCallRequest) -> ToolMessage:
        nonlocal calls
        calls += 1
        return ToolMessage(
            content=[{"type": "text", "text": "image description"}],
            tool_call_id=str(request.tool_call["id"]),
            name="read",
            artifact={"tags": ["a"]},
            additional_kwargs={"meta": {"k": "v"}},
        )

    first = await mw.awrap_tool_call(_req("read", {"path": "img.png"}, call_id="c1"), handler)
    assert isinstance(first, ToolMessage)
    # Mutate returned object in place (simulating downstream middleware).
    first.artifact["tags"].append("mutated")
    first.additional_kwargs["meta"]["k"] = "mutated"

    second = await mw.awrap_tool_call(_req("read", {"path": "img.png"}, call_id="c2"), handler)
    assert calls == 1
    assert isinstance(second, ToolMessage)
    assert second.content == [DEDUPE_CACHE_HEADER, {"type": "text", "text": "image description"}]
    assert second.artifact == {"tags": ["a"]}
    assert second.additional_kwargs["meta"] == {"k": "v"}


async def test_command_results_are_passed_through_uncached() -> None:
    mw = ToolDedupeMiddleware()
    calls = 0

    async def handler(_request: ToolCallRequest) -> Command[str]:
        nonlocal calls
        calls += 1
        return Command[str](update={"selected_tool_ids": [f"t{calls}"]})

    first = await mw.awrap_tool_call(_req("read", {"path": "a.txt"}, call_id="c1"), handler)
    second = await mw.awrap_tool_call(_req("read", {"path": "a.txt"}, call_id="c2"), handler)

    assert calls == 2
    assert isinstance(first, Command)
    assert isinstance(second, Command)


async def test_wide_event_counter_and_lru_bounds() -> None:
    mw = ToolDedupeMiddleware(max_tracked_runs=2, max_entries_per_run=2, max_content_chars=20)
    calls = 0

    async def handler(request: ToolCallRequest) -> ToolMessage:
        nonlocal calls
        calls += 1
        query = str(request.tool_call["args"]["query_text"])
        content = "x" * 50 if query == "oversized" else f"ans-{query}-{calls}"
        return ToolMessage(
            content=content,
            tool_call_id=str(request.tool_call["id"]),
            name="web_search_tool",
        )

    # Oversized output is not cached.
    await mw.awrap_tool_call(
        _req("web_search_tool", {"query_text": "oversized"}, call_id="o1"), handler
    )
    await mw.awrap_tool_call(
        _req("web_search_tool", {"query_text": "oversized"}, call_id="o2"), handler
    )
    assert calls == 2

    # Two hits in the same run increment the wide-event counter.
    async with wide_task("test_dedupe"):
        await mw.awrap_tool_call(
            _req("web_search_tool", {"query_text": "k1"}, call_id="k1a"), handler
        )
        await mw.awrap_tool_call(
            _req("web_search_tool", {"query_text": "k1"}, call_id="k1b"), handler
        )
        await mw.awrap_tool_call(
            _req("web_search_tool", {"query_text": "k1"}, call_id="k1c"), handler
        )
        event = log.get()
        assert event["tool_dedupe"] == {"hits": 2, "last_tool": "web_search_tool"}

    # max_entries_per_run=2 evicts LRU entry k1 when k2 and k3 are inserted.
    await mw.awrap_tool_call(_req("web_search_tool", {"query_text": "k2"}, call_id="k2"), handler)
    await mw.awrap_tool_call(_req("web_search_tool", {"query_text": "k3"}, call_id="k3"), handler)
    before = calls
    await mw.awrap_tool_call(_req("web_search_tool", {"query_text": "k1"}, call_id="k1d"), handler)
    assert calls == before + 1


async def test_loop_guard_repeat_limits_still_enforce_with_dedupe_innermost() -> None:
    """With ToolDedupeMiddleware inner to LoopGuardMiddleware, duplicates skip work AND still hit loop-guard stops."""
    executor = MiddlewareExecutor([LoopGuardMiddleware(), ToolDedupeMiddleware()])
    calls = 0

    async def run_tool(request: ToolCallRequest) -> ToolMessage:
        nonlocal calls
        calls += 1
        return ToolMessage(
            content="search results",
            tool_call_id=str(request.tool_call["id"]),
            name="web_search_tool",
        )

    results: list[ToolMessage] = []
    for i in range(1, LOOP_GUARD_STOP_REPEAT + 1):
        res = await executor.wrap_tool_invocation(
            _req("web_search_tool", {"query_text": "stuck"}, call_id=f"c{i}"),
            run_tool,
        )
        assert isinstance(res, ToolMessage)
        results.append(res)

    # Underlying tool ran ONLY ONCE across all repeated calls!
    assert calls == 1
    # Call 2 served cleanly from dedupe cache without triggering repeat warning yet.
    assert results[1].additional_kwargs.get(TOOL_DEDUPE_HIT_KWARG) is True
    assert results[1].status == "success"
    # Repeat warning still fires at LOOP_GUARD_WARN_REPEAT.
    assert results[LOOP_GUARD_WARN_REPEAT - 1].additional_kwargs.get("loop_guard_warned") is True
    # Hard stop still fires at LOOP_GUARD_STOP_REPEAT.
    assert results[LOOP_GUARD_STOP_REPEAT - 1].status == "error"
    assert results[LOOP_GUARD_STOP_REPEAT - 1].additional_kwargs.get("loop_guard_stopped") is True
