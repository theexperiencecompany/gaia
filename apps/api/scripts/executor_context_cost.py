"""Count what one executor model call carries, by part, for a browser run.

Builds the executor's real static prompt and the real tool list it binds (the
graph's own EXECUTOR_BOUND_TOOL_IDS, executor_tool_dict and middleware tools,
grouped by tool-registry category). With --thread it also reads an executor
thread from the checkpointer and counts the context block and the history in it,
plus the tools that thread had bound by retrieval or by a tool's own binding.

Tokens are counted with LangChain's count_tokens_approximately (about 4 chars a
token), the counter the summarization middleware itself uses, so the figures are
comparable with each other and with the fold trigger, not with a provider bill.

Usage (from apps/api, with the API's environment loaded):
    uv run python -m scripts.executor_context_cost
    uv run python -m scripts.executor_context_cost --thread executor_<conversation id>
"""

from __future__ import annotations

import argparse
import asyncio
from collections import defaultdict
from collections.abc import Iterable, Sequence

from langchain_core.messages import AnyMessage, SystemMessage
from langchain_core.messages.utils import count_tokens_approximately
from langchain_core.tools import BaseTool, StructuredTool
from langgraph.graph import StateGraph

from app.agents.context.slots import PromptSlot, slot_of
from app.agents.core.graph_builder.build_graph import (
    EXECUTOR_BOUND_TOOL_IDS,
    executor_middleware,
    executor_tool_dict,
)
from app.agents.core.graph_builder.checkpointer_manager import CheckpointerManager
from app.agents.tools.core.registry import UNKNOWN_TOOL_CATEGORY, ToolRegistry
from app.agents.tools.core.retrieval import get_retrieve_tools_function
from app.config.settings import settings
from app.helpers.message_helpers import create_system_message
from app.override.langgraph_bigtool.utils import State

#: Tools that are not in a registry category: the graph and its middleware add them.
_GRAPH_GROUP = "executor graph"
_CONTEXT_SLOTS = frozenset(
    {PromptSlot.DYNAMIC_STABLE, PromptSlot.ONBOARDING, PromptSlot.MEMORY_RECALL}
)


def _tool_tokens(tools: Sequence[BaseTool]) -> int:
    return count_tokens_approximately([], tools=list(tools))


def _text_tokens(text: str) -> int:
    return count_tokens_approximately([SystemMessage(content=text)])


def _bound_tools(registry: ToolRegistry, selected_ids: Iterable[str]) -> list[BaseTool]:
    """Return the tools the executor binds: retrieve_tools, the bound ids, middleware tools, then selected ids."""
    tool_dict = executor_tool_dict(registry)
    retrieve = StructuredTool.from_function(coroutine=get_retrieve_tools_function())
    middleware_tools = [
        tool
        for middleware in executor_middleware(chat_llm=None)
        for tool in getattr(middleware, "tools", [])
        if isinstance(tool, BaseTool)
    ]
    ids = [*EXECUTOR_BOUND_TOOL_IDS, *selected_ids]
    named = {
        tool.name: tool for tool in [retrieve, *(tool_dict[i] for i in ids), *middleware_tools]
    }
    return list(named.values())


def _group_of(registry: ToolRegistry, tool_name: str) -> str:
    category = registry.get_category_of_tool(tool_name)
    return _GRAPH_GROUP if category == UNKNOWN_TOOL_CATEGORY else category


async def _thread_messages(thread_id: str) -> tuple[list[AnyMessage], list[str]]:
    """Read an executor thread's messages and retrieved tool ids through LangGraph's own state read."""
    if not settings.POSTGRES_URL:
        raise SystemExit("POSTGRES_URL is not set: --thread reads the executor's checkpointer.")
    manager = await CheckpointerManager(settings.POSTGRES_URL).setup()
    try:
        reader = StateGraph(State)  # ty: ignore[invalid-argument-type]  # langgraph's state bound names dunder keys ty does not see on a TypedDict
        reader.add_node("read", lambda state: state)
        reader.set_entry_point("read")
        graph = reader.compile(checkpointer=manager.get_checkpointer())
        snapshot = await graph.aget_state({"configurable": {"thread_id": thread_id}})
    finally:
        await manager.close()
    if not snapshot.values:
        raise SystemExit(f"No checkpoint for thread {thread_id!r}.")
    return list(snapshot.values["messages"]), list(snapshot.values.get("selected_tool_ids", []))


def _print_rows(rows: list[tuple[str, int]]) -> None:
    width = max(len(name) for name, _ in rows)
    for name, tokens in rows:
        print(f"{name:<{width}}  {tokens:>8,}")
    print(f"{'total':<{width}}  {sum(tokens for _, tokens in rows):>8,}")


async def main(thread_id: str | None) -> None:
    registry = ToolRegistry()
    registry.setup()
    messages, selected = await _thread_messages(thread_id) if thread_id else ([], [])

    rows: list[tuple[str, int]] = [
        ("system prompt", _text_tokens(str(create_system_message(agent_type="executor").content)))
    ]
    groups: dict[str, list[BaseTool]] = defaultdict(list)
    for tool in _bound_tools(registry, selected):
        groups[_group_of(registry, tool.name)].append(tool)
    rows.extend(
        (f"tools: {group} ({len(tools)})", _tool_tokens(tools))
        for group, tools in sorted(groups.items(), key=lambda item: -_tool_tokens(item[1]))
    )
    if messages:
        thread = [m for m in messages if slot_of(m) is not PromptSlot.STATIC]
        context = [m for m in thread if slot_of(m) in _CONTEXT_SLOTS]
        history = [m for m in thread if slot_of(m) not in _CONTEXT_SLOTS]
        rows.append(("context + memory block", count_tokens_approximately(context)))
        rows.append(("history", count_tokens_approximately(history)))
    _print_rows(rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--thread", help="an executor thread id (executor_<conversation id>)")
    asyncio.run(main(parser.parse_args().thread))
