"""Every user's request opens on the same bytes, and each call of a run extends the one before it.

OpenAI bills a token read from its prompt cache at a tenth, and reads only a prefix some
earlier request ended a breakpoint at, byte for byte. Caching was fixed here several times
and broke again unseen, so these read the request bodies the real client builds for the real
graphs. A failure names the first thing that differs: move it after the static prompt, or
load it mid-run, rather than editing the test.
"""

from collections.abc import AsyncGenerator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import timedelta
from itertools import pairwise
import json
from typing import Any
from unittest.mock import AsyncMock, patch

from langchain_core.language_models import LanguageModelLike
from langchain_core.messages import AIMessage, AnyMessage, ToolMessage
from langgraph.store.memory import InMemoryStore
import pytest

from app.agents.context.tiers import AgentTier
from app.agents.core.graph_builder.build_graph import executor_tool_dict
from app.agents.core.subagents import spawn_agent
from app.agents.middleware import create_subagent_middleware
from app.agents.tools.core.registry import get_tool_registry, init_tool_registry
from app.agents.tools.core.tool_runtime_config import build_executor_child_tool_runtime_config
from app.constants.agents import EXECUTOR_SPAWN_EXCLUDED_TOOLS
from app.core.lazy_loader import providers
from tests._harness.context_chain import FIXED_NOW, HarnessUser, seed_only
from tests._harness.context_sources import ContextSources, memory
from tests._harness.openai_responses import RecordedResponsesApi, Turn
from tests.e2e._harness.graph_run import call, comms_graph, executor_graph, run_graph

pytestmark = pytest.mark.e2e


@dataclass(frozen=True)
class Asker:
    """Someone asking something: who they are, what GAIA knows of them, and their words."""

    user: HarnessUser
    knows: ContextSources
    query: str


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
HANDOFF: dict[str, object] = call("call_executor", {"task": "check the inbox"})["args"]


def _load(*names: str) -> Turn:
    return [("retrieve_tools", {"exact_tool_names": list(names)})]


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


async def _requests(
    tier: AgentTier,
    script: Sequence[Turn],
    *,
    asker: Asker = ADA,
    loaded: Sequence[str] = (),
    follow_ups: Sequence[Sequence[AnyMessage]] = (),
) -> list[dict[str, Any]]:
    """Return every request body one thread of tier sends: a first run, then one per follow_ups entry."""
    api = RecordedResponsesApi(script)
    seed = await seed_only(tier, user=asker.user, sources=asker.knows, query=asker.query)
    first: dict[str, Any] = {"messages": seed, "todos": [], "selected_tool_ids": list(loaded)}
    async with _graph(tier, api.model()) as graph:
        for state in (first, *({"messages": list(messages)} for messages in follow_ups)):
            user_id = asker.user.user_id
            await run_graph(graph, "", state=state, user_id=user_id, session_id=f"conv-{user_id}")
    return api.bodies


def _shared_prefix(body: dict[str, Any]) -> dict[str, Any]:
    """Return all that decides what a request can read from another's cache: its settings, tools and marked opening."""
    items = body["input"]
    marked = [n for n, item in enumerate(items) if "prompt_cache_breakpoint" in json.dumps(item)]
    assert marked == [0], f"the breakpoint sits on input items {marked}, not on the static prompt"
    return {**body, "input": items[: marked[0] + 1]}


def _assert_extends(earlier: dict[str, Any], later: dict[str, Any]) -> None:
    """Assert later opens with earlier, whole: anything else re-bills what follows the difference."""
    assert {**later, "input": []} == {**earlier, "input": []}
    assert later["input"][: len(earlier["input"])] == earlier["input"]
    assert len(later["input"]) > len(earlier["input"])


@pytest.mark.parametrize("tier", AGENTS)
async def test_two_users_requests_are_the_same_up_to_the_breakpoint(tier: AgentTier) -> None:
    (adas, *_) = await _requests(tier, ["Hi."])
    (bos, *_) = await _requests(tier, ["Hi."], asker=BO, loaded=["get_weather"])

    assert json.dumps(_shared_prefix(adas)) == json.dumps(_shared_prefix(bos))
    # The users really differ, so equal bytes above are the prefix's doing.
    assert adas["input"][1:] != bos["input"][1:]


@pytest.mark.parametrize("tier", [AgentTier.EXECUTOR, AgentTier.SPAWN])
async def test_a_tool_loaded_mid_run_extends_the_request_instead_of_changing_it(
    tier: AgentTier,
) -> None:
    """Regression: a loaded tool joined the tools list, so the next call read nothing from the cache."""
    weather, pages = _load("get_weather"), _load("fetch_webpages")

    bodies = await _requests(tier, [weather, pages, weather, DONE])

    assert len(bodies) == 4
    for earlier, later in pairwise(bodies):
        _assert_extends(earlier, later)
    loaded = [
        [tool["name"] for tool in item["tools"]]
        for item in bodies[-1]["input"]
        if item.get("type") == "additional_tools"
    ]
    assert loaded == [["get_weather"], ["fetch_webpages"]]


async def _next_turn(tier: AgentTier, asker: Asker, query: str) -> list[AnyMessage]:
    """Return what the next turn adds to the thread: its own context, words and clock."""
    return await seed_only(
        tier,
        user=asker.user,
        sources=asker.knows,
        query=query,
        now=FIXED_NOW + timedelta(minutes=9),
    )


@pytest.mark.parametrize(
    ("tier", "script"),
    [
        (AgentTier.EXECUTOR, [_load("get_weather"), DONE, DONE]),
        (AgentTier.COMMS, [[("call_executor", HANDOFF)], "On it.", "Done."]),
    ],
    ids=["executor", "comms"],
)
async def test_the_next_turn_on_a_thread_extends_the_last_one(
    tier: AgentTier, script: list[Turn]
) -> None:
    """Comms' relay of a result reads its question back; a loaded tool stays where the checkpoint says."""
    relay = await _next_turn(tier, ADA, "the work is finished: tell Ada")

    bodies = await _requests(tier, script, follow_ups=[relay])

    before, after = bodies[1], bodies[-1]
    assert "the work is finished" in json.dumps(after["input"])
    _assert_extends(before, after)


async def test_a_spawn_is_offered_its_parents_tools_after_the_prefix_every_spawn_shares() -> None:
    (body, *_) = await _requests(AgentTier.SPAWN, [DONE], loaded=["get_weather", "fetch_webpages"])

    assert not {"get_weather", "fetch_webpages"} & {tool["name"] for tool in body["tools"]}
    assert [tool["name"] for tool in body["input"][-1]["tools"]] == [
        "get_weather",
        "fetch_webpages",
    ]


async def test_a_fold_reads_the_run_back_and_the_run_goes_on_from_what_it_kept() -> None:
    """The summary call extends the run's request, and the call after it opens with the run's first one."""
    thread = [
        message
        for page in range(12)
        for message in (
            AIMessage(
                "", id=f"ai{page}", tool_calls=[{"name": "read", "args": {}, "id": f"p{page}"}]
            ),
            ToolMessage("row " * 5_000, tool_call_id=f"p{page}", id=f"page{page}"),
        )
    ]

    fresh, before, fold, after = await _requests(
        AgentTier.EXECUTOR,
        [_load("get_weather"), DONE, "The record.", DONE],
        follow_ups=[thread],
    )

    assert "no longer fits in memory" in json.dumps(fold["input"][-1])
    # Same tools, prompt and history; only the ask is new, and nothing is callable.
    assert fold["input"][: len(before["input"])] == before["input"]
    assert fold["tools"] == before["tools"]
    assert fold["tool_choice"] == "none"
    assert "The record." in json.dumps(after["input"])
    assert after["input"][: len(fresh["input"])] == fresh["input"]
