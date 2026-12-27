"""The graph a spawn_subagent call runs.

The generic counterpart to SubAgentFactory.create_provider_subagent: no
provider, no integration, whatever tool space its parent hands down. It is a real
compiled graph rather than a hand-rolled loop so a spawned subagent gets the same
middleware every other agent has — above all the HIL gate, which is what lets a
gated tool inside a spawn pause for the user's approval instead of being refused.

Cached per (tool_space, tool-runtime signature): the tool registry is global, so
the graph is user-agnostic — the same assumption build_executor_graph makes.

The middleware stack arrives as a factory rather than being built here: the
module that composes middleware stacks is also the one that constructs
SubagentMiddleware, so importing it from this side would close a cycle.
"""

import asyncio
from collections.abc import Callable, ItemsView, Iterator, Mapping, Sequence
from typing import Any, override

from langchain_core.language_models import LanguageModelLike
from langchain_core.tools import BaseTool
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver

from app.agents.core.graph_builder.checkpointer_manager import get_checkpointer_manager
from app.agents.core.graph_manager import CompiledAgentGraph
from app.agents.core.nodes.pre_model_hooks import worker_pre_model_hooks
from app.agents.tools.coding.bash_tool import build_bash_tool
from app.agents.tools.core.tool_runtime_config import (
    ToolRuntimeConfig,
    build_create_agent_tool_kwargs,
)
from app.agents.tools.execute.execute_tool import build_execute_tool
from app.agents.tools.finish_task_tool import finish_task
from app.constants.general import FINISH_TASK_NAME, SPAWN_AGENT_NAME
from app.constants.log_tags import LogTag
from app.db.vector.catalog_store import get_catalog_store
from app.models.agent_models import AnyAgentMiddleware
from app.override.langgraph_bigtool.agent_config import AgentConfig, HookConfig
from app.override.langgraph_bigtool.create_agent import create_agent
from shared.py.wide_events import log

#: What ``_cache_key`` produces: (model identity, tool space, initial tool names,
#: retrieve-tools enabled, subagents-in-retrieve enabled).
SpawnGraphCacheKey = tuple[str, str, tuple[str, ...], bool, bool]

_graph_cache: dict[SpawnGraphCacheKey, CompiledAgentGraph] = {}
_cache_lock = asyncio.Lock()


class _SpawnTools(Mapping[str, BaseTool]):
    """The parent's live registry less what a spawn may never call, plus finish_task.

    Live, not a copy: the graph is compiled once, and an integration activated after that
    registers tools the next spawn inherits.
    """

    def __init__(self, registry: Mapping[str, BaseTool], excluded: set[str]) -> None:
        self._registry = registry
        self._excluded = frozenset(excluded)
        self._scoped_tools: dict[str, BaseTool] = {}
        if "bash" in registry and "bash" not in self._excluded:
            self._scoped_tools["bash"] = build_bash_tool(self)
        if "execute" in registry and "execute" not in self._excluded:
            self._scoped_tools["execute"] = build_execute_tool(self)

    @override
    def __getitem__(self, name: str) -> BaseTool:
        if name == FINISH_TASK_NAME:
            return finish_task
        if name in self._excluded:
            raise KeyError(name)
        if name in self._scoped_tools:
            return self._scoped_tools[name]
        return self._registry[name]

    @override
    def __iter__(self) -> Iterator[str]:
        yield FINISH_TASK_NAME
        for name in self._registry:
            if name != FINISH_TASK_NAME and name not in self._excluded:
                yield name

    @override
    def __len__(self) -> int:
        return sum(1 for _ in self)

    @override
    def items(self) -> ItemsView[str, BaseTool]:
        """Return every pair from one read of the registry: it rebuilds itself on each lookup by name."""
        tools = {
            name: self._scoped_tools.get(name, tool)
            for name, tool in self._registry.items()
            if name not in self._excluded
        }
        tools[FINISH_TASK_NAME] = finish_task
        return tools.items()


def _cache_key(
    llm: LanguageModelLike, tool_space: str, runtime: ToolRuntimeConfig
) -> SpawnGraphCacheKey:
    """Return what makes two spawn graphs interchangeable.

    The model belongs in the key since it's bound into the compiled graph.
    Keyed by model identity, not object identity: two handles on the same
    model (via llm.with_config(configurable=...)) are genuinely interchangeable.
    """
    model = getattr(llm, "model_name", None) or getattr(llm, "model", None) or type(llm).__name__
    return (
        str(model),
        tool_space,
        tuple(runtime.initial_tool_names),
        runtime.enable_retrieve_tools,
        runtime.include_subagents_in_retrieve,
    )


async def get_spawn_graph(
    llm: LanguageModelLike,
    registry: Mapping[str, BaseTool],
    excluded_tool_names: set[str],
    tool_space: str,
    runtime: ToolRuntimeConfig,
    middleware_factory: Callable[[], Sequence[AnyAgentMiddleware]],
) -> CompiledAgentGraph:
    """Return the compiled graph for this parent's spawn configuration, built once."""
    key = _cache_key(llm, tool_space, runtime)
    cached = _graph_cache.get(key)
    if cached is not None:
        return cached

    async with _cache_lock:
        cached = _graph_cache.get(key)
        if cached is not None:
            return cached
        graph = await _build_spawn_graph(
            llm, registry, excluded_tool_names, tool_space, runtime, middleware_factory
        )
        _graph_cache[key] = graph
        return graph


async def _build_spawn_graph(
    llm: LanguageModelLike,
    registry: Mapping[str, BaseTool],
    excluded_tool_names: set[str],
    tool_space: str,
    runtime: ToolRuntimeConfig,
    middleware_factory: Callable[[], Sequence[AnyAgentMiddleware]],
) -> CompiledAgentGraph:
    store = await get_catalog_store()

    # ``excluded_tool_names`` always contains spawn_subagent (SubagentMiddleware
    # adds it), so a spawned subagent cannot spawn again — the middleware stack
    # below is built with SubagentStackOptions(enabled=False) for the same reason.
    scoped_tools = _SpawnTools(registry, excluded_tool_names)

    kwargs: dict[str, Any] = {
        "llm": llm,
        "tool_registry": scoped_tools,
        "agent_config": AgentConfig(agent_name=SPAWN_AGENT_NAME, middleware=middleware_factory()),
        # No todo hook and no memory end-hook: a spawn is a one-shot scratch
        # task, not an agent that owns a task list or learns per-integration
        # facts about the user.
        "hooks_config": HookConfig(
            pre_model_hooks=worker_pre_model_hooks(drains_subagent_inbox=True)
        ),
    }
    kwargs.update(
        build_create_agent_tool_kwargs(
            runtime,
            tool_space=tool_space,
            bindable_tool_names=scoped_tools.keys(),
        )
    )

    builder = create_agent(**kwargs)

    try:
        checkpointer_manager = await get_checkpointer_manager()
        checkpointer: BaseCheckpointSaver[str] = checkpointer_manager.get_checkpointer()
    except Exception as e:
        # A spawn's thread must be durable while it is parked on an approval —
        # the decision can arrive hours later in another process. In-memory means
        # such a pause cannot be resumed, so this is a real degradation.
        log.warning(
            f"{LogTag.AGENT} PostgreSQL checkpointer unavailable for spawned subagents; "
            "using InMemorySaver — HIL pauses inside a spawn will not survive a restart",
            error_type=type(e).__name__,
            error=str(e),
        )
        checkpointer = InMemorySaver()

    graph = builder.compile(store=store, name=SPAWN_AGENT_NAME, checkpointer=checkpointer)
    log.info(
        f"{LogTag.AGENT} Built spawned-subagent graph",
        tool_space=tool_space,
        tools=len(scoped_tools),
        retrieve_tools=runtime.enable_retrieve_tools,
    )
    return graph
