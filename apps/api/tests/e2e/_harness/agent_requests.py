"""Drive the real comms, executor and spawn graphs on a scripted model and return the request bodies they send."""

from collections.abc import AsyncGenerator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any
from unittest.mock import AsyncMock, patch

from langchain_core.language_models import LanguageModelLike
from langchain_core.messages import AnyMessage
from langgraph.errors import GraphRecursionError
from langgraph.store.memory import InMemoryStore

from app.agents.context.tiers import AgentTier
from app.agents.core.graph_builder.build_graph import executor_tool_dict
from app.agents.core.subagents import spawn_agent
from app.agents.middleware import create_subagent_middleware
from app.agents.tools.core.registry import get_tool_registry, init_tool_registry
from app.agents.tools.core.tool_runtime_config import build_executor_child_tool_runtime_config
from app.constants.agents import EXECUTOR_SPAWN_EXCLUDED_TOOLS
from app.core.lazy_loader import providers
from tests._harness.context_chain import HarnessUser, seed_only
from tests._harness.context_sources import ContextSources, memory
from tests._harness.openai_responses import RecordedResponsesApi, Turn
from tests.e2e._harness.graph_run import comms_graph, executor_graph, run_graph


@dataclass(frozen=True)
class Asker:
    """Someone asking something: who they are, what GAIA knows of them, and their words."""

    user: HarnessUser
    knows: ContextSources
    query: str
    #: The chat their run keeps its files under, a new one for each background run.
    folder: str = "conv-1"


ADA = Asker(
    HarnessUser(
        user_id="64b7f0c2a1d3e4f5a6b7c8d9",
        name="Ada",
        email="ada@example.com",
        timezone="Asia/Kolkata",
        preferences={"response_style": "brief"},
    ),
    ContextSources(
        core_memory="- Prefers short answers.",
        memories=[memory("Ships on Fridays", mentioned="2026-02-01")],
        skills="## Available skills\n- inbox-triage",
        connected_integrations=[{"id": "gmail", "name": "Gmail"}],
        global_instructions="Reply in plain English.",
    ),
    "what is on my plate today?",
)
BO = Asker(
    HarnessUser(
        user_id="64b7f0c2a1d3e4f5a6b7c8da",
        name="Bo",
        email="bo@example.com",
        timezone="Europe/Paris",
    ),
    ContextSources(
        connected_integrations=[{"id": "notion", "name": "Notion"}],
        tracked_todos="Tracked: move flat",
    ),
    "plan my week",
)

DONE: Turn = [("finish_task", {"result": "done", "outcome": "done"})]


def load(*names: str) -> Turn:
    return [("retrieve_tools", {"exact_tool_names": list(names)})]


#: Every tier that opens a request of its own.
AGENTS = (AgentTier.COMMS, AgentTier.EXECUTOR, AgentTier.SPAWN)


@asynccontextmanager
async def _spawn_graph(llm: LanguageModelLike) -> AsyncGenerator[Any]:
    """Build the graph an executor's spawn runs, as SubagentMiddleware asks for it."""
    if not providers.is_initialized("tool_registry"):
        init_tool_registry()
    registry = executor_tool_dict(await get_tool_registry())
    with (
        patch.object(spawn_agent, "_graph_cache", {}),
        patch.object(spawn_agent, "get_catalog_store", AsyncMock(return_value=InMemoryStore())),
        patch.object(spawn_agent, "get_checkpointer_manager", AsyncMock(side_effect=RuntimeError)),
    ):
        yield await spawn_agent.get_spawn_graph(
            llm=llm,
            registry=registry,
            excluded_tool_names={*EXECUTOR_SPAWN_EXCLUDED_TOOLS, "spawn_subagent"},
            tool_space="general",
            runtime=build_executor_child_tool_runtime_config(),
            middleware_factory=lambda: create_subagent_middleware(chat_llm=llm),
        )


@asynccontextmanager
async def _graph(tier: AgentTier, llm: LanguageModelLike) -> AsyncGenerator[Any]:
    build = {
        AgentTier.COMMS: lambda: comms_graph([], model=llm),
        AgentTier.EXECUTOR: lambda: executor_graph([], model=llm),
        AgentTier.SPAWN: lambda: _spawn_graph(llm),
    }[tier]
    async with build() as graph:
        yield graph


def _caller(asker: Asker) -> dict[str, Any]:
    """Return who a run is for, segmented as the runner drives it: a cut pauses it, so it is never told its steps run out."""
    user_id = asker.user.user_id
    return {"user_id": user_id, "session_id": f"conv-{user_id}", "segmented": True}


async def _first_state(tier: AgentTier, asker: Asker, **channels: Sequence[str]) -> dict[str, Any]:
    seed = await seed_only(
        tier,
        user=asker.user,
        sources=asker.knows,
        query=asker.query,
        configurable_overrides={"vfs_session_id": asker.folder},
    )
    return {"messages": seed, "todos": [], **{name: list(ids) for name, ids in channels.items()}}


async def agent_requests(
    tier: AgentTier,
    script: Sequence[Turn],
    *,
    asker: Asker = ADA,
    loaded: Sequence[str] = (),
    opens_with: Sequence[str] = (),
    follow_ups: Sequence[Sequence[AnyMessage]] = (),
) -> list[dict[str, Any]]:
    """Return every request body one thread of tier sends: a first run, then one per follow_ups entry."""
    api = RecordedResponsesApi(script)
    first = await _first_state(tier, asker, selected_tool_ids=loaded, opens_with=opens_with)
    async with _graph(tier, api.model()) as graph:
        for state in (first, *({"messages": list(messages)} for messages in follow_ups)):
            await run_graph(graph, "", state=state, **_caller(asker))
    return api.bodies


async def resumed_requests(
    tier: AgentTier, script: Sequence[Turn], *, cut_after: int
) -> list[dict[str, Any]]:
    """Return every request body of a run stopped after cut_after graph steps and resumed from its checkpoint."""
    api = RecordedResponsesApi(script)
    first = await _first_state(tier, ADA, selected_tool_ids=())
    async with _graph(tier, api.model()) as graph:
        cut = await run_graph(graph, "", state=first, recursion_limit=cut_after, **_caller(ADA))
        assert isinstance(cut.error, GraphRecursionError), "the run ended before the cut"
        await graph.ainvoke(None, {"configurable": {"thread_id": "t-1", **_caller(ADA)}})
    return api.bodies
