"""Agent-specific integration test fixtures."""

import asyncio
import os
from typing import Any
from unittest.mock import patch
from uuid import uuid4

from langchain_core.language_models.fake_chat_models import (
    FakeMessagesListChatModel,
)
from langchain_core.messages import AIMessage
from langchain_core.runnables import Runnable
from langchain_core.tools import tool
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.graph import END, StateGraph
from langgraph.prebuilt import ToolNode
from psycopg_pool import AsyncConnectionPool
import pytest

from app.agents.llm import client as llm_client
from app.agents.llm.client import _build_default_llm, _sim_llm, with_llm_retry
from app.config.settings import settings
from app.db import redis as redis_module
from app.db.mongodb import collections as mongo_collections, mongodb as mongo_module
from tests.helpers import create_fake_llm, create_fake_llm_with_tool_calls, pg_advisory_lock
from tests.integration.conftest import SimpleState

POSTGRES_TEST_URL = os.environ.get(
    "DATABASE_URL", "postgresql://postgres:postgres@localhost:5432/gaia_test"
)


@pytest.fixture
def no_model_fallback():
    """Build the graph with NO default-model fallback available.

    Pins off both provider keys (not just the one the default currently uses,
    since that has moved before), sim mode, and clears the model caches —
    each is a way resolve_model() could otherwise silently hand back a
    working fallback and make the test pass while asserting nothing.
    """
    _build_default_llm.cache_clear()
    _sim_llm.cache_clear()
    with (
        patch.object(settings, "GAIA_SIM_MODE", False),
        patch.object(settings, "OPENROUTER_API_KEY", None),
        patch.object(settings, "GOOGLE_API_KEY", None),
    ):
        yield
    # Leave no half-built model behind for the next test to inherit.
    _build_default_llm.cache_clear()
    _sim_llm.cache_clear()


@pytest.fixture
def single_llm_attempt(monkeypatch: pytest.MonkeyPatch):
    """Make the graph's LLM call fail fast: one attempt, no retry backoff.

    with_llm_retry's tenacity backoff otherwise costs ~4s of sleeps per
    wrapped call even for a fake model. Patched by name (not functools.partial)
    since ainvoke_with_fallback passes max_attempts= explicitly, which would
    override a partial's bound keyword.
    """

    def _single_attempt(runnable: Runnable, **policy: Any) -> Runnable:
        # The caller's attempt budget is what this fixture removes; the rest of its policy stands.
        return with_llm_retry(runnable, **{**policy, "max_attempts": 1})

    monkeypatch.setattr(llm_client, "with_llm_retry", _single_attempt)


@pytest.fixture
def simple_tool():
    """Build a trivial tool for testing tool execution in graphs."""

    @tool
    def greet(name: str) -> str:
        """Greet a person by name."""
        return f"Hello, {name}!"

    return greet


@pytest.fixture
def tool_calling_llm(simple_tool) -> FakeMessagesListChatModel:
    """Fake LLM that first emits a tool call, then a final text response."""
    tool_call = {
        "name": "greet",
        "args": {"name": "World"},
        "id": "call_greet_001",
        "type": "tool_call",
    }
    return create_fake_llm_with_tool_calls([tool_call, "Greeting complete."])


@pytest.fixture
def agent_graph_with_tools(simple_tool, tool_calling_llm, memory_saver):
    """Build a model+tool graph: model node -> conditional -> tool node -> model node.

    Uses the react agent pattern: if the model returns tool calls,
    route to the tool node; otherwise route to END.
    """

    def should_continue(state: SimpleState) -> str:
        last = state.messages[-1] if state.messages else None
        if isinstance(last, AIMessage) and getattr(last, "tool_calls", None):
            return "tools"
        return "end"

    def model_node(state: SimpleState) -> dict[str, Any]:
        response = tool_calling_llm.invoke(state.messages)
        return {"messages": [response]}

    tool_node = ToolNode([simple_tool])

    builder = StateGraph(SimpleState)
    builder.add_node("model", model_node)
    builder.add_node("tools", tool_node)
    builder.set_entry_point("model")
    builder.add_conditional_edges(
        "model",
        should_continue,
        {"tools": "tools", "end": END},
    )
    builder.add_edge("tools", "model")

    return builder.compile(checkpointer=memory_saver)


@pytest.fixture
def echo_graph(memory_saver):
    """Fake echo graph that replies with 'Echo: <last message content>'.

    Kept for backward compatibility with any tests that depend on this fixture.
    The graph simply echoes the last human message content back as an AI message.
    Uses real Postgres checkpointer when USE_REAL_SERVICES=1, otherwise MemorySaver.
    """

    def echo_node(state: SimpleState) -> dict[str, Any]:
        last_msg = state.messages[-1] if state.messages else None
        content = last_msg.content if last_msg else "empty"
        return {"messages": [AIMessage(content=f"Echo: {content}")]}

    builder = StateGraph(SimpleState)
    builder.add_node("echo", echo_node)
    builder.set_entry_point("echo")
    builder.add_edge("echo", END)

    return builder.compile(checkpointer=memory_saver)


@pytest.fixture
def real_agent_config() -> dict:
    """Minimal config dict compatible with production LangGraph agent invocations.

    Provides a unique thread_id per test so checkpointer state does not leak
    between test runs, and a user_id that matches the format used in production.
    """
    return {
        "configurable": {
            "thread_id": str(uuid4()),
            "user_id": str(uuid4()),
        }
    }


@pytest.fixture
def fake_llm() -> FakeMessagesListChatModel:
    """Build a FakeMessagesListChatModel pre-loaded with a single plain-text response."""
    return create_fake_llm(["Fake response"])


#: Loop the cached Mongo client was built on.
_mongo_client_loop: asyncio.AbstractEventLoop | None = None


@pytest.fixture(autouse=True)
async def _mongo_client_follows_the_test_loop() -> None:
    """Rebuild the process-wide Mongo and Redis clients when the loop changes.

    Only this tier: tests that boot a stack in-process keep theirs for the module.
    """
    # Hermetic runs are fenced, not loop-bound: the Mongo accessor is a MagicMock and
    # Redis is an in-process fake, so there is nothing stale to replace and nothing to
    # pull out from under the fence.
    if os.environ.get("USE_REAL_SERVICES", "0") != "1":
        return
    global _mongo_client_loop
    loop = asyncio.get_running_loop()
    if _mongo_client_loop is loop:
        return
    # init_mongodb is lru_cached: without clearing it the "new" instance is the old client.
    mongo_module.init_mongodb.cache_clear()
    mongo_collections._mongodb_instance = None
    mongo_collections._collections_cache.clear()
    redis_module.redis_cache.redis = None
    _mongo_client_loop = loop


@pytest.fixture
async def pg_checkpointer():
    """Create a real AsyncPostgresSaver backed by test PostgreSQL.

    Sets up the checkpoint tables and yields the checkpointer.
    Cleans up the connection pool on teardown.
    Real-infra tier: skips at setup without dialing when USE_REAL_SERVICES is
    not explicitly "1"; when opted in, a missing Postgres is a loud failure.
    """
    connection_kwargs = {
        "autocommit": True,
        "prepare_threshold": 0,
    }
    pool = AsyncConnectionPool(
        conninfo=POSTGRES_TEST_URL,
        max_size=5,
        kwargs=connection_kwargs,
        open=False,
        timeout=10,
    )
    if os.environ.get("USE_REAL_SERVICES") != "1":
        # Not opted in: skip without ever dialing localhost (hermetic run).
        pytest.skip("PostgreSQL not available at " + POSTGRES_TEST_URL)
    # Opted in (e.g., CI): a missing Postgres propagates
    # as a loud failure instead of a skip.
    await pool.open(wait=True, timeout=10)

    checkpointer = AsyncPostgresSaver(conn=pool)
    async with pg_advisory_lock(POSTGRES_TEST_URL):
        await checkpointer.setup()

    yield checkpointer

    await pool.close()
