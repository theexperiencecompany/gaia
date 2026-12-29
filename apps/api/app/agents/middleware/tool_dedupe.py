"""In-run exact deduplication middleware for pure read-only tool calls.

Eliminates wasted duplicate lookups (identical tool name + identical normalized
arguments called again within the same executor run) without touching mutating
or stateful tools and without hiding failures from legitimate retries.

State is strictly scoped per run (user_id, thread_id, root_request_id) inside
a bounded LRU so the singleton executor graph never leaks results across users or
separate runs. Any mutating workspace tool (bash, write, edit, etc.) invalidates
cached file-read entries for that run so post-edit reads always hit fresh disk.
"""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Awaitable, Callable
import copy
from dataclasses import dataclass
from typing import Any, Literal, override

from langchain.agents.middleware import AgentMiddleware
from langchain.agents.middleware.types import ToolCallRequest
from langchain_core.messages import ToolMessage
from langgraph.types import Command

from app.agents.core.run_progress import call_key
from app.agents.core.subagents.call_record import tool_call_failed
from app.agents.llm.multimodal import (
    MessageContent,
    approx_content_chars,
    extract_text_content,
)
from app.constants.log_tags import LogTag
from app.models.agent_models import AgentConfigurable, runtime_configurable
from app.services.hil.utils import raw_tool_call
from shared.py.wide_events import log

#: Strictly pure/idempotent read-only lookup tools eligible for in-run dedupe.
DEDUPE_CACHEABLE_TOOLS: frozenset[str] = frozenset(
    {
        "web_search_tool",
        "fetch_webpages",
        "read",
        "grep",
        "glob",
        "find",
        "query_json",
        "get_weather",
    }
)

#: Disk-backed read tools whose cached entries must be invalidated after a workspace mutation.
FILE_READ_CACHE_TOOLS: frozenset[str] = frozenset({"read", "grep", "glob", "find", "query_json"})

#: Mutating tools that may alter workspace files and therefore invalidate cached file reads.
WORKSPACE_MUTATING_TOOLS: frozenset[str] = frozenset(
    {"bash", "write", "edit", "download", "spawn_subagent"}
)

#: Prefix prepended to deduplicated tool responses so the model avoids looping again.
DEDUPE_CACHE_HEADER = "[cached duplicate call — already fetched earlier in this run]\n"

#: Marker stamped on ``ToolMessage.additional_kwargs`` for deduplicated cache hits.
TOOL_DEDUPE_HIT_KWARG = "tool_dedupe_hit"

#: Default LRU bounds keeping in-process memory flat across long-lived workers.
TOOL_DEDUPE_MAX_TRACKED_RUNS = 256
TOOL_DEDUPE_MAX_ENTRIES_PER_RUN = 128
TOOL_DEDUPE_MAX_CONTENT_CHARS = 250_000

#: Substring emitted by ``fetch_webpages`` when one or more URLs fail to fetch.
_FETCH_FAILED_MARKER = "[Fetch failed for "

#: ``(user_id, thread_id, root_request_id)`` scoping one executor run.
RunKey = tuple[str, str, str]


@dataclass(frozen=True, slots=True)
class _CachedToolResult:
    """Snapshot of a successful read-only ToolMessage stored for in-run replay."""

    content: MessageContent
    status: Literal["success", "error"]
    artifact: Any
    additional_kwargs: dict[str, Any]


class _RunToolCache:
    """Bounded per-run cache of successful read-only tool call results."""

    __slots__ = ("_max_entries", "entries", "hits")

    def __init__(self, max_entries: int) -> None:
        self.entries: OrderedDict[tuple[str, str], _CachedToolResult] = OrderedDict()
        self.hits = 0
        self._max_entries = max_entries

    def get(self, cache_key: tuple[str, str]) -> _CachedToolResult | None:
        cached = self.entries.get(cache_key)
        if cached is not None:
            self.entries.move_to_end(cache_key)
        return cached

    def put(self, cache_key: tuple[str, str], value: _CachedToolResult) -> None:
        self.entries[cache_key] = value
        self.entries.move_to_end(cache_key)
        while len(self.entries) > self._max_entries:
            self.entries.popitem(last=False)

    def invalidate_file_reads(self) -> int:
        """Drop all cached file-read entries for this run; return number removed."""
        stale_keys = [key for key in self.entries if key[0] in FILE_READ_CACHE_TOOLS]
        for key in stale_keys:
            self.entries.pop(key, None)
        return len(stale_keys)


class ToolDedupeMiddleware(AgentMiddleware):
    """Deduplicate exact repeated read-only tool calls within a single executor run."""

    def __init__(
        self,
        *,
        max_tracked_runs: int = TOOL_DEDUPE_MAX_TRACKED_RUNS,
        max_entries_per_run: int = TOOL_DEDUPE_MAX_ENTRIES_PER_RUN,
        max_content_chars: int = TOOL_DEDUPE_MAX_CONTENT_CHARS,
    ) -> None:
        super().__init__()
        self._max_tracked_runs = max_tracked_runs
        self._max_entries_per_run = max_entries_per_run
        self._max_content_chars = max_content_chars
        self._runs: OrderedDict[RunKey, _RunToolCache] = OrderedDict()

    @override
    async def awrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], Awaitable[ToolMessage | Command[str]]],
    ) -> ToolMessage | Command[str]:
        call = raw_tool_call(request)
        tool_name, tool_call_id = call.name, call.id
        configurable: AgentConfigurable = runtime_configurable(request)
        run_key = self._run_key(configurable)

        # Without a run identifier we cannot safely isolate the cache, so bypass it.
        if run_key is None:
            return await handler(request)

        if tool_name in WORKSPACE_MUTATING_TOOLS:
            try:
                return await handler(request)
            finally:
                existing = self._runs.get(run_key)
                if existing is not None:
                    invalidated = existing.invalidate_file_reads()
                    if invalidated:
                        log.debug(
                            f"{LogTag.AGENT} Tool dedupe invalidated file-read cache after mutation",
                            tool_name=tool_name,
                            invalidated_entries=invalidated,
                        )

        if tool_name not in DEDUPE_CACHEABLE_TOOLS:
            return await handler(request)

        run_cache = self._cache_for(run_key)
        cache_key = (tool_name, call_key(call.args))
        cached = run_cache.get(cache_key)
        if cached is not None:
            run_cache.hits += 1
            log.set_ns("tool_dedupe", hits=run_cache.hits, last_tool=tool_name)
            log.debug(
                f"{LogTag.AGENT} Tool dedupe cache hit — skipped duplicate read-only call",
                tool_name=tool_name,
                hits=run_cache.hits,
            )
            return self._build_cached_message(
                cached,
                tool_name=tool_name,
                tool_call_id=tool_call_id,
            )

        result = await handler(request)
        if self._is_cacheable_result(tool_name, result):
            assert isinstance(result, ToolMessage)
            run_cache.put(
                cache_key,
                _CachedToolResult(
                    content=copy.deepcopy(result.content),
                    status=result.status,
                    artifact=copy.deepcopy(result.artifact),
                    additional_kwargs=copy.deepcopy(dict(result.additional_kwargs)),
                ),
            )
        return result

    def _is_cacheable_result(self, tool_name: str, result: ToolMessage | Command[str]) -> bool:
        if not isinstance(result, ToolMessage):
            return False
        if tool_call_failed(result):
            return False
        if approx_content_chars(result.content) > self._max_content_chars:
            return False
        if tool_name == "fetch_webpages" and _FETCH_FAILED_MARKER in extract_text_content(
            result.content
        ):
            return False
        return True

    @staticmethod
    def _build_cached_message(
        cached: _CachedToolResult,
        *,
        tool_name: str,
        tool_call_id: str,
    ) -> ToolMessage:
        content: MessageContent
        if isinstance(cached.content, str):
            content = f"{DEDUPE_CACHE_HEADER}{cached.content}"
        else:
            content = [DEDUPE_CACHE_HEADER, *copy.deepcopy(cached.content)]
        additional_kwargs = {
            **copy.deepcopy(cached.additional_kwargs),
            TOOL_DEDUPE_HIT_KWARG: True,
        }
        return ToolMessage(
            content=content,
            tool_call_id=tool_call_id,
            name=tool_name,
            status=cached.status,
            artifact=copy.deepcopy(cached.artifact),
            additional_kwargs=additional_kwargs,
        )

    def _cache_for(self, run_key: RunKey) -> _RunToolCache:
        cache = self._runs.get(run_key)
        if cache is None:
            cache = _RunToolCache(self._max_entries_per_run)
            self._runs[run_key] = cache
            while len(self._runs) > self._max_tracked_runs:
                self._runs.popitem(last=False)
        else:
            self._runs.move_to_end(run_key)
        return cache

    @staticmethod
    def _run_key(configurable: AgentConfigurable) -> RunKey | None:
        thread_id = str(configurable.get("thread_id") or "")
        root_request_id = str(configurable.get("root_request_id") or "")
        if not thread_id and not root_request_id:
            return None
        user_id = str(configurable.get("user_id") or "")
        return (user_id, thread_id, root_request_id)


__all__ = [
    "DEDUPE_CACHEABLE_TOOLS",
    "DEDUPE_CACHE_HEADER",
    "FILE_READ_CACHE_TOOLS",
    "TOOL_DEDUPE_HIT_KWARG",
    "WORKSPACE_MUTATING_TOOLS",
    "ToolDedupeMiddleware",
]
