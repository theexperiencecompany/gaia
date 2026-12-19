"""E2E test fixtures for GAIA agent graph scenarios.

Uses the real GAIA manage_system_prompts_node and the
real create_agent/State from app.override.langgraph_bigtool — only the LLM
(BindableToolsFakeModel) is mocked. USE_REAL_SERVICES=1 (CI) backs the
checkpointer/store with AsyncPostgresSaver/AsyncPostgresStore against real
Postgres; USE_REAL_SERVICES=0 falls back to MemorySaver/InMemoryStore.

If manage_system_prompts_node is deleted or mis-imported, every fixture
here — and every test using them — fails.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator, Sequence
from contextlib import AsyncExitStack, asynccontextmanager
from datetime import UTC, datetime
import os
from pathlib import Path
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

from arq.connections import ArqRedis
from fastapi import FastAPI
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
from app.core.lazy_loader import providers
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
from app.services.conversation.composition import build_runtime_ports
from app.services.conversation.runtime import install_runtime_ports
from app.utils.redis_utils import RedisPoolManager
from shared.py.ids import new_object_id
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
from tests.helpers import BindableToolsFakeModel, pg_advisory_lock, worker_redis_url
from tests.integration.real.db_fixtures import (
    pg_engine,
    postgres_url,
    real_redis,
    redis_url,
)
from tests.real_services import mark_real_services

# Imported to register the fixtures for this directory; `__all__` marks them as
# a deliberate re-export (same pattern as tests/integration/real/conftest.py).
__all__ = [
    "pg_engine",
    "postgres_url",
    "real_redis",
    "redis_url",
]

_USE_REAL_SERVICES = os.environ.get("USE_REAL_SERVICES", "0") == "1"
_POSTGRES_URL = os.environ.get("DATABASE_URL", "")


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Put the e2e files that need real Postgres/Redis behind the real-services gate.

    These are the only e2e files that request the real-infra fixtures from
    tests/integration/real/db_fixtures (verified by grep): the HIL journeys and
    the trigger-dispatch fan-out. Everything else in this directory runs hermetic
    with MemorySaver + fake LLM.
    """

    real_infra_files = {
        "test_hil_barrier_e2e.py",
        "test_hil_spawn_e2e.py",
        "test_todo_trigger_dispatch_e2e.py",
        "test_tracked_todo_chat_e2e.py",
        "test_workflow_fire_handoff_e2e.py",
    }
    dir_root = Path(__file__).resolve().parent
    mark_real_services(
        item
        for item in items
        if item.path.is_relative_to(dir_root) and item.path.name in real_infra_files
    )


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
async def memory_saver():
    """LangGraph checkpointer.

    Returns AsyncPostgresSaver backed by real Postgres when USE_REAL_SERVICES=1
    (CI), otherwise falls back to in-process MemorySaver.
    Each test gets a fresh pool so thread-scoped state never leaks between tests.
    """
    if _USE_REAL_SERVICES:
        from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
        from psycopg_pool import AsyncConnectionPool

        pool = AsyncConnectionPool(
            conninfo=_POSTGRES_URL,
            min_size=1,
            max_size=3,
            kwargs={"autocommit": True, "prepare_threshold": 0},
            open=False,
        )
        await pool.open(wait=True, timeout=30)
        checkpointer = AsyncPostgresSaver(conn=pool)
        async with pg_advisory_lock(_POSTGRES_URL):
            await checkpointer.setup()
        yield checkpointer
        await pool.close()
    else:
        yield MemorySaver()


@pytest.fixture
async def in_memory_store():
    """LangGraph store.

    Returns AsyncPostgresStore backed by real Postgres when USE_REAL_SERVICES=1
    (CI), otherwise falls back to in-process InMemoryStore.
    """
    if _USE_REAL_SERVICES:
        from langgraph.store.postgres import AsyncPostgresStore

        async with AsyncPostgresStore.from_conn_string(_POSTGRES_URL) as store:
            async with pg_advisory_lock(_POSTGRES_URL):
                await store.setup()
            yield store
    else:
        yield InMemoryStore()


@pytest.fixture
def real_tool_registry():
    """Register the real global ToolRegistry provider (in-process only, no pgvector/network).

    format_tool_call_entry needs get_tool_registry() registered to resolve a
    streamed tool call's category. The provider registry is a process-wide
    singleton with no reset between tests, so registration happens once and is
    reused exactly as in a running app.
    """
    from app.agents.tools.core.registry import init_tool_registry

    if not providers.is_initialized("tool_registry"):
        init_tool_registry()
    return providers


@pytest.fixture
def thread_config() -> dict[str, Any]:
    """Build a unique thread config per test, including the user_id GAIA nodes require."""
    return {
        "configurable": {
            "thread_id": str(uuid4()),
            "user_id": new_object_id(),
        }
    }


def make_gaia_state(**overrides) -> dict[str, Any]:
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
    return defaults


def make_mock_store() -> MagicMock:
    """Lightweight mock store for direct node testing (avoids InMemoryStore overhead)."""
    return MagicMock(spec=["asearch", "aput", "aget", "adelete"])


def make_node_config(user_id: str | None = None, thread_id: str | None = None) -> dict[str, Any]:
    """Build a RunnableConfig dict suitable for GAIA node invocation."""
    return {
        "configurable": {
            "user_id": user_id or str(uuid4()),
            "thread_id": thread_id or str(uuid4()),
        }
    }


@pytest.fixture
async def checkpointer(postgres_url: str) -> AsyncIterator[CheckpointerManager]:
    """Yield the app's own checkpointer manager on the real Postgres, as every graph and the reset reach it."""
    manager = await CheckpointerManager(conninfo=postgres_url, max_pool_size=4).setup()
    try:
        yield manager
    finally:
        await manager.close()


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
    checkpointer: CheckpointerManager,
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
        comms: Sequence[Any] = (),
    ) -> AsyncIterator[Stack]:
        built = Stack(
            checkpointer=checkpointer,
            executor_model=executor
            if isinstance(executor, StreamingScriptedModel)
            else streaming_model(executor),
            comms_model=streaming_model(comms),
        )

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
        the_checkpointer = AsyncMock(return_value=checkpointer)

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

    return opened


@pytest.fixture
async def worker_pool(redis_url: str) -> AsyncIterator[ArqRedis]:
    """Install a real ArqRedis on the test's Redis as the worker pool, as enqueue and the run lock reach it."""
    pool = ArqRedis.from_url(worker_redis_url(redis_url))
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
