"""Integration test fixtures shared across all integration test modules."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Annotated, Any
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

from langchain_core.messages import AIMessage
from langgraph.graph import END, StateGraph
from langgraph.graph.message import add_messages
from pydantic import BaseModel, Field
import pytest
from redis.asyncio import Redis
from redis.asyncio.client import PubSub

from app.constants.websocket import WEBSOCKET_BROADCAST_CHANNEL
from tests._harness.context_sources import unhurried_context
from tests.factories import make_config, make_user
from tests.integration.real.db_fixtures import (
    checkpointer_manager,
    lease_renewals,
    lock_refused,
    memory_saver,
    pg_checkpointer,
    pg_engine,
    postgres_url,
    real_redis,
    redis_url,
)

# Imported to register the fixtures for this directory; `__all__` marks the re-export.
__all__ = [
    "checkpointer_manager",
    "lease_renewals",
    "lock_refused",
    "memory_saver",
    "pg_checkpointer",
    "pg_engine",
    "postgres_url",
    "real_redis",
    "redis_url",
    "unhurried_context",
]


class SimpleState(BaseModel):
    """Minimal graph state for integration tests."""

    messages: Annotated[list, add_messages] = Field(default_factory=list)
    route: str = ""


@pytest.fixture
def thread_config() -> dict:
    """Provide a unique thread_id config per test."""
    return {"configurable": {"thread_id": str(uuid4())}}


@pytest.fixture
def compiled_graph(memory_saver):
    """Build a simple two-node graph (echo node) compiled with a checkpointer.

    The graph accepts messages in state, echoes the last human message
    content prefixed with 'Echo: ', and terminates.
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
def mock_providers():
    """Mock the global lazy provider registry to avoid real service init."""
    with patch("app.core.lazy_loader.providers") as mock_registry:
        mock_registry.get = MagicMock(return_value=None)
        mock_registry.aget = AsyncMock(return_value=None)
        mock_registry.register = MagicMock()
        mock_registry.is_available = MagicMock(return_value=False)
        mock_registry.is_initialized = MagicMock(return_value=False)
        yield mock_registry


@pytest.fixture
def sample_user() -> dict:
    return make_user()


@pytest.fixture
def sample_config() -> dict:
    return make_config()


@pytest.fixture
async def broadcast_channel(real_redis: Redis) -> AsyncIterator[PubSub]:
    """Subscribe to the real WebSocket broadcast channel, to see every push the app publishes."""
    pubsub = real_redis.pubsub()
    await pubsub.subscribe(WEBSOCKET_BROADCAST_CHANNEL)
    yield pubsub
    await pubsub.unsubscribe(WEBSOCKET_BROADCAST_CHANNEL)
    await pubsub.aclose()
