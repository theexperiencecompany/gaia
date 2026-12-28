"""E2E test fixtures for GAIA agent graph scenarios.

Uses the real GAIA manage_system_prompts_node and the
real create_agent/State from app.override.langgraph_bigtool — only the LLM
(BindableToolsFakeModel) is mocked. USE_REAL_SERVICES=1 (CI) backs the
checkpointer with AsyncPostgresSaver against real Postgres;
USE_REAL_SERVICES=0 falls back to MemorySaver.

If manage_system_prompts_node is deleted or mis-imported, every fixture
here — and every test using them — fails.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator, AsyncIterator, Iterator, Sequence
from contextlib import AsyncExitStack, asynccontextmanager
from datetime import UTC, datetime
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

from arq.connections import ArqRedis
from fastapi import FastAPI
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool
from langgraph.checkpoint.memory import MemorySaver
from langgraph.store.memory import InMemoryStore
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from app.agents.core.graph_builder import build_graph as build_graph_module
from app.agents.core.graph_builder.checkpointer_manager import CheckpointerManager
from app.agents.core.graph_manager import GraphManager
from app.agents.core.nodes.follow_up_actions_node import FollowUpActions
from app.agents.core.nodes.manage_system_prompts import manage_system_prompts_node
from app.api.v1.dependencies.oauth_dependencies import get_current_user
from app.constants.memory import ReconcileOutcome
from app.constants.workflows import WorkflowDelivery
from app.core.websocket_manager import websocket_manager
from app.db.repositories.users import user_repository
from app.db.repositories.workflows import workflow_repository
from app.memory.ingestion import RetainedMemory
from app.models.integration_models import UserIntegrationCapabilities
from app.models.memory_models import MemoryEntry
from app.models.scheduler_models import ScheduledTaskStatus
from app.models.user_models import (
    AuthenticatedUser,
    BioStatus,
    OnboardingPhase,
    OnboardingPreferences,
    UserDocument,
)
from app.models.workflow_models import TriggerConfig, TriggerType, WorkflowDocument, WorkflowStep
from app.override.langgraph_bigtool.agent_config import (
    AgentConfig,
    HookConfig,
    ToolRetrievalConfig,
)
from app.override.langgraph_bigtool.create_agent import create_agent
from app.override.langgraph_bigtool.hooks import HookType
from app.override.langgraph_bigtool.utils import State
from app.services.conversation.composition import build_runtime_ports
from app.services.conversation.runtime import install_runtime_ports
from app.utils.redis_utils import RedisPoolManager
from shared.py.ids import new_object_id
from tests._harness.context_sources import unhurried_context
from tests._harness.timeline import RecordedTimeline
from tests.conftest import FAKE_USER
from tests.e2e._harness.background import drain_background_runs
from tests.e2e._harness.graph_run import StreamingScriptedModel, streaming_model
from tests.e2e._harness.step_stack import (
    CONVERSATIONS_MODULE,
    FOLLOW_UP_NODE,
    RESET_MODULE,
    OpenStack,
    Stack,
)
from tests.helpers import BindableToolsFakeModel
from tests.integration.real.db_fixtures import (
    checkpointer_manager,
    memory_saver,
    pg_checkpointer,
    pg_engine,
    postgres_url,
    real_redis,
    redis_url,
)

# Imported to register the fixtures for this directory; `__all__` marks them as
# a deliberate re-export (same pattern as tests/integration/real/conftest.py).
__all__ = [
    "checkpointer_manager",
    "memory_saver",
    "pg_checkpointer",
    "pg_engine",
    "postgres_url",
    "real_redis",
    "redis_url",
    "unhurried_context",
]


def build_gaia_test_graph(
    fake_llm: BindableToolsFakeModel,
    tool_registry: dict[str, BaseTool],
    initial_tool_ids: list[str] | None = None,
    checkpointer: MemorySaver | None = None,
    store: InMemoryStore | None = None,
):
    """Build a real GAIA agent graph: real create_agent and pre-model hooks, fake LLM/checkpointer/store.

    Deleting manage_system_prompts_node raises ImportError
    here — the intended sentinel for every e2e test.
    """
    pre_model_hooks: list[HookType] = [
        cast(HookType, manage_system_prompts_node),
    ]

    builder = create_agent(
        llm=fake_llm,
        tool_registry=tool_registry,
        tools_config=ToolRetrievalConfig(
            disable_retrieve_tools=True,
            initial_tool_ids=initial_tool_ids or list(tool_registry.keys()),
        ),
        hooks_config=HookConfig(pre_model_hooks=pre_model_hooks),
        agent_config=AgentConfig(agent_name="test_agent"),
    )

    resolved_store = store or InMemoryStore()
    resolved_checkpointer = checkpointer or MemorySaver()
    return builder.compile(checkpointer=resolved_checkpointer, store=resolved_store)


@pytest.fixture
def in_memory_store() -> InMemoryStore:
    """LangGraph store; the app keeps none in Postgres, and its migrations drop those tables."""
    return InMemoryStore()


@pytest.fixture
def thread_config() -> dict[str, Any]:
    """Build a unique thread config per test, including the user_id GAIA nodes require."""
    return {
        "configurable": {
            "thread_id": str(uuid4()),
            "user_id": new_object_id(),
        }
    }


def make_gaia_state(**overrides) -> State:
    """Build a minimal GAIA State dict for direct node testing.

    Uses the real State fields from app.override.langgraph_bigtool.utils
    (which extends langgraph_bigtool State with the todos channel).
    """
    defaults: dict[str, Any] = {
        "messages": [],
        "selected_tool_ids": [],
        "todos": [],
    }
    defaults.update(overrides)
    return cast(State, defaults)


def make_mock_store() -> MagicMock:
    """Lightweight mock store for direct node testing (avoids InMemoryStore overhead)."""
    return MagicMock(spec=["asearch", "aput", "aget", "adelete"])


def make_node_config(user_id: str | None = None, thread_id: str | None = None) -> RunnableConfig:
    """Build a RunnableConfig dict suitable for GAIA node invocation."""
    return {
        "configurable": {
            "user_id": user_id or str(uuid4()),
            "thread_id": thread_id or str(uuid4()),
        }
    }


@pytest.fixture
async def owner(pg_engine: AsyncEngine, test_app: FastAPI) -> AsyncIterator[AuthenticatedUser]:
    """Sign the HTTP client in as a just-signed-up user of this test's own.

    Every xdist worker shares one database, so a fixed id would let another test's teardown delete
    this user, and with it every row it owns, mid-test.
    """
    user = FAKE_USER.model_copy(update={"user_id": new_object_id()})
    await user_repository.create(
        UserDocument(
            id=user.user_id,
            email=f"{user.user_id}@gaia.local",
            name=user.name,
            timezone="UTC",
            # Signup writes it; without it the owner reads as dormant and every fire pauses.
            created_at=datetime.now(UTC),
        )
    )

    overrides = test_app.dependency_overrides
    previous = overrides.get(get_current_user)
    overrides[get_current_user] = lambda: user
    try:
        yield user
    finally:
        if previous is None:
            overrides.pop(get_current_user, None)
        else:
            overrides[get_current_user] = previous
        await user_repository.delete(user.user_id)


@pytest.fixture
def offline_todo_seams() -> Iterator[None]:
    """Double the todo's pgvector embeddings and VFS projection: off this path, never asserted on."""
    with (
        patch("app.services.todos.todo_service.store_todo_embedding", new_callable=AsyncMock),
        patch("app.services.todos.todo_service.schedule_user_todos_sync"),
        patch("app.services.tracked_todo_service.update_canvas_embedding", new_callable=AsyncMock),
        patch("app.services.tracked_todo_service.schedule_gaia_tasks_sync"),
        patch("app.services.todos.tracked_lifecycle.schedule_gaia_tasks_sync"),
    ):
        yield


@pytest.fixture
def open_stack(
    checkpointer_manager: CheckpointerManager,
    real_redis: Any,
    real_tool_registry: Any,
    owner: AuthenticatedUser,
    offline_todo_seams: None,
) -> OpenStack:
    """Open both real graphs on the real checkpointer, each tier's model scripted by the test."""

    @asynccontextmanager
    async def opened(
        *,
        executor: Sequence[Any] | StreamingScriptedModel,
        comms: Sequence[Any] | StreamingScriptedModel = (),
        replays: bool = True,
    ) -> AsyncGenerator[Stack]:
        built = Stack(
            checkpointer=checkpointer_manager,
            executor_model=executor
            if isinstance(executor, StreamingScriptedModel)
            else streaming_model(executor),
            comms_model=comms
            if isinstance(comms, StreamingScriptedModel)
            else streaming_model(comms),
        )

        built.executor_model.replays = built.comms_model.replays = replays

        async def record_push(_user_id: str, event: dict[str, Any]) -> None:
            built.pushed.append(event)

        memory = MagicMock()
        memory.retain_single = AsyncMock(
            return_value=RetainedMemory(
                entry=MemoryEntry(id="mem-todo-chat", content="m", category_path="general"),
                outcome=ReconcileOutcome.NEW,
            )
        )
        memory.recall = AsyncMock(return_value=MagicMock(entries=[], episodes=[]))
        memory.retain = AsyncMock()
        the_checkpointer = AsyncMock(return_value=checkpointer_manager)

        async with AsyncExitStack() as stack:
            for patcher in (
                patch.object(
                    build_graph_module, "get_catalog_store", AsyncMock(return_value=InMemoryStore())
                ),
                patch.object(build_graph_module, "get_checkpointer_manager", the_checkpointer),
                patch(f"{RESET_MODULE}.get_checkpointer_manager", the_checkpointer),
                patch(f"{CONVERSATIONS_MODULE}.get_checkpointer_manager", the_checkpointer),
                patch(
                    f"{FOLLOW_UP_NODE}.ainvoke_structured",
                    new=AsyncMock(return_value=FollowUpActions(actions=[])),
                ),
                patch(
                    f"{FOLLOW_UP_NODE}.get_user_integration_capabilities",
                    new=AsyncMock(return_value=UserIntegrationCapabilities(tool_names=[])),
                ),
                patch("app.agents.tools.memory_tools.memory_engine", memory),
                patch("app.agents.core.nodes.memory_node.memory_engine", memory),
                patch.object(websocket_manager, "broadcast_to_user", new=record_push),
            ):
                stack.enter_context(patcher)
            graphs = {
                "executor_agent": await stack.enter_async_context(
                    build_graph_module.build_executor_graph(chat_llm=built.executor_model)
                ),
                "comms_agent": await stack.enter_async_context(
                    build_graph_module.build_comms_graph(chat_llm=built.comms_model)
                ),
            }
            stack.enter_context(
                patch.object(
                    GraphManager,
                    "get_graph",
                    new=AsyncMock(side_effect=lambda name="default_graph": graphs[name]),
                )
            )
            # The history fold's model is the one production model the ports build themselves.
            stack.enter_context(
                patch(
                    "app.services.conversation.composition.init_llm",
                    return_value=built.comms_model,
                )
            )
            install_runtime_ports(build_runtime_ports())
            try:
                yield built
            finally:
                # Inside the patches: nothing a run left going may reach the real services.
                await drain_background_runs()
            assert built.executor_model.unscripted == []
            assert built.comms_model.unscripted == []

    return opened


@pytest.fixture
async def worker_pool(redis_url: str) -> AsyncIterator[ArqRedis]:
    """Install a real ArqRedis on the test's Redis as the worker pool, as enqueue and the run lock reach it."""
    pool = ArqRedis.from_url(redis_url)
    with patch.object(RedisPoolManager, "get_pool", AsyncMock(return_value=pool)):
        yield pool
    await pool.aclose()


@pytest.fixture
async def workflow(owner: AuthenticatedUser) -> WorkflowDocument:
    """Return a scheduled workflow of an onboarded owner, idle and due; the owner's teardown deletes it."""
    await user_repository.complete_onboarding(
        owner.user_id,
        phase=OnboardingPhase.COMPLETED,
        bio_status=BioStatus.COMPLETED,
        preferences=OnboardingPreferences(),
    )
    created = await workflow_repository.create(
        WorkflowDocument(
            user_id=owner.user_id,
            title="Morning digest",
            description="Summarize overnight mail.",
            prompt="Summarize overnight mail.",
            trigger_config=TriggerConfig(
                type=TriggerType.SCHEDULE, cron_expression="0 9 * * *", timezone="UTC"
            ),
            steps=[WorkflowStep(id="s1", title="Summarize", category="general", description="a")],
            activated=True,
            delivery=WorkflowDelivery.NOW,
            status=ScheduledTaskStatus.SCHEDULED,
        )
    )
    return created


@pytest.fixture(autouse=True)
def _timeline_in_memory(timeline: RecordedTimeline) -> None:
    """Keep what a failed or refused call tells the timeline: most of these runs have no Postgres."""
