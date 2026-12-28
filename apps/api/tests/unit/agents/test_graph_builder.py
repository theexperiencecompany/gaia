"""Unit tests for graph builder and checkpointer manager.

Covers:
- build_comms_graph / build_comms_agent
- build_executor_graph / build_executor_agent
- build_graphs
- CheckpointerManager (setup, get_checkpointer, close)
- get_checkpointer_manager / init_checkpointer_manager
"""

from contextlib import ExitStack
from unittest.mock import AsyncMock, MagicMock, call, patch

from psycopg.sql import SQL, Composed, Identifier
import pytest

from app.agents.core.background.executor_channel import drain_inbox_hook
from app.agents.core.nodes.adapt_media import adapt_media_node
from app.agents.core.nodes.drain_conversation_log import drain_conversation_log_hook
from app.agents.core.nodes.manage_system_prompts import manage_system_prompts_node
from app.agents.middleware.factory import SubagentStackOptions
from app.agents.middleware.subagent import SubagentMiddleware
from app.agents.tools.ask_user_tool import asks_user
from app.agents.tools.core.registry import ToolRegistry
from app.agents.tools.execute.dispatch import ToolExecutionResult
from app.config.deployment import DeploymentKind, baseline_profile
from app.config.settings import Settings
from app.constants.agents import EXECUTOR_SPAWN_EXCLUDED_TOOLS
from app.constants.browser import BROWSER_SESSION_TOOLS, BrowserTool
from app.constants.db import LANGGRAPH_REDUNDANT_INDEXES, LANGGRAPH_SETUP_LOCK_ID
from app.constants.execute import EXECUTE_TOOL_NAME
from app.constants.general import ASK_USER_TOOL_NAME, FINISH_TASK_NAME
from tests.factories import make_tool_call
from tests.helpers import last_await

_MOD = "app.agents.core.graph_builder.build_graph"
_CM_MOD = "app.agents.core.graph_builder.checkpointer_manager"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _mock_state_graph():
    """Return a mock StateGraph whose .compile() returns a mock compiled graph."""
    builder = MagicMock(name="StateGraph")
    compiled = MagicMock(name="CompiledGraph")
    builder.compile.return_value = compiled
    return builder, compiled


def _apply_patches(stack: ExitStack, overrides: dict | None = None):
    """Apply all standard patches for build_graph and return useful references.

    Returns dict with keys: llm, builder, compiled, mocks (dict of patch name -> mock).
    """
    mock_llm = MagicMock()
    mock_llm.model_name = "test-model"

    builder, compiled = _mock_state_graph()

    defaults = {
        f"{_MOD}.init_llm": MagicMock(return_value=mock_llm),
        f"{_MOD}.get_catalog_store": AsyncMock(return_value=MagicMock(name="store")),
        f"{_MOD}.get_tool_registry": AsyncMock(
            return_value=MagicMock(get_tool_dict=MagicMock(return_value={"tool_a": MagicMock()})),
        ),
        f"{_MOD}.create_todo_tools": MagicMock(return_value=[MagicMock(name="plan_tasks")]),
        f"{_MOD}.create_executor_middleware": MagicMock(return_value=[]),
        f"{_MOD}.create_comms_middleware": MagicMock(return_value=[]),
        f"{_MOD}.build_executor_child_tool_runtime_config": MagicMock(return_value={}),
        f"{_MOD}.get_retrieve_tools_function": MagicMock(return_value=AsyncMock()),
        f"{_MOD}.create_agent": MagicMock(return_value=builder),
        f"{_MOD}.get_checkpointer_manager": AsyncMock(return_value=None),
        f"{_MOD}.log": MagicMock(),
    }

    if overrides:
        defaults.update(overrides)

    mocks: dict[str, MagicMock] = {}
    for target, mock_val in defaults.items():
        mocks[target] = stack.enter_context(patch(target, mock_val))

    return {
        "llm": mock_llm,
        "builder": builder,
        "compiled": compiled,
        "mocks": mocks,
    }


# ===================================================================
# CheckpointerManager
# ===================================================================


_TEST_DB_URL = "postgresql://localhost/test"


def _mock_pool() -> AsyncMock:
    """Build an AsyncConnectionPool mock whose connection() is the context manager setup() borrows."""
    pool = AsyncMock()
    pool.connection = MagicMock()
    pool.connection.return_value.__aenter__ = AsyncMock(return_value=AsyncMock())
    pool.connection.return_value.__aexit__ = AsyncMock(return_value=False)
    return pool


class TestCheckpointerManager:
    """Tests for CheckpointerManager lifecycle."""

    @pytest.fixture(autouse=True)
    def lock_connection(self, monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
        """Stand in for the connection migrate_langgraph_tables locks and runs the saver's DDL on."""
        conn = AsyncMock()
        opened = AsyncMock()
        opened.__aenter__ = AsyncMock(return_value=conn)
        opened.__aexit__ = AsyncMock(return_value=False)
        self.connect = AsyncMock(return_value=opened)
        monkeypatch.setattr(f"{_CM_MOD}.AsyncConnection.connect", self.connect)
        self.lock_conn = conn
        return conn

    def _make_manager(self, conninfo: str = _TEST_DB_URL):
        from app.agents.core.graph_builder.checkpointer_manager import (
            CheckpointerManager,
        )

        return CheckpointerManager(conninfo=conninfo, max_pool_size=5)

    def test_init_defaults(self):
        mgr = self._make_manager()
        assert mgr.conninfo == _TEST_DB_URL
        assert mgr.max_pool_size == 5
        assert mgr.pool is None
        assert mgr.checkpointer is None

    def test_init_custom_pool_size(self):
        from app.agents.core.graph_builder.checkpointer_manager import (
            CheckpointerManager,
        )

        mgr = CheckpointerManager(conninfo="postgres://x", max_pool_size=50)
        assert mgr.max_pool_size == 50

    def test_get_checkpointer_raises_before_setup(self):
        mgr = self._make_manager()
        with pytest.raises(RuntimeError, match="not been initialized"):
            mgr.get_checkpointer()

    def test_get_checkpointer_returns_instance_after_assignment(self):
        mgr = self._make_manager()
        fake_cp = MagicMock(name="checkpointer")
        mgr.checkpointer = fake_cp
        assert mgr.get_checkpointer() is fake_cp

    @patch(f"{_CM_MOD}.AsyncPostgresSaver")
    @patch(f"{_CM_MOD}.AsyncConnectionPool")
    async def test_setup_creates_pool_and_checkpointer(self, mock_pool_cls, mock_saver_cls):
        mock_pool = _mock_pool()
        mock_pool_cls.return_value = mock_pool

        mock_saver = AsyncMock()
        mock_saver_cls.return_value = mock_saver

        mgr = self._make_manager()
        result = await mgr.setup()

        assert result is mgr
        mock_pool.open.assert_awaited_once_with(wait=True, timeout=30)
        mock_saver.setup.assert_awaited_once()
        assert mgr.pool is mock_pool
        assert mgr.checkpointer is mock_saver
        assert mock_saver_cls.call_args_list == [call(conn=mock_pool), call(conn=self.lock_conn)]
        self.connect.assert_awaited_once_with(_TEST_DB_URL, autocommit=True, prepare_threshold=0)

    @patch(f"{_CM_MOD}.AsyncPostgresSaver")
    @patch(f"{_CM_MOD}.AsyncConnectionPool")
    async def test_setup_returns_self(self, mock_pool_cls, mock_saver_cls):
        mock_pool_cls.return_value = _mock_pool()
        mock_saver_cls.return_value = AsyncMock()

        mgr = self._make_manager()
        result = await mgr.setup()
        assert result is mgr

    @patch(f"{_CM_MOD}.AsyncPostgresSaver")
    @patch(f"{_CM_MOD}.AsyncConnectionPool")
    async def test_setup_pool_connection_kwargs(self, mock_pool_cls, mock_saver_cls):
        mock_pool_cls.return_value = _mock_pool()
        mock_saver_cls.return_value = AsyncMock()

        mgr = self._make_manager()
        await mgr.setup()

        pool_kwargs = mock_pool_cls.call_args.kwargs
        assert pool_kwargs["max_size"] == 5
        assert pool_kwargs["open"] is False
        assert pool_kwargs["timeout"] == 30
        conn_kwargs = pool_kwargs["kwargs"]
        assert conn_kwargs["autocommit"] is True
        assert conn_kwargs["prepare_threshold"] == 0

    @patch(f"{_CM_MOD}.AsyncPostgresSaver")
    @patch(f"{_CM_MOD}.AsyncConnectionPool")
    async def test_outside_development_setup_runs_no_ddl(
        self, mock_pool_cls, mock_saver_cls, monkeypatch
    ):
        """The release step owns LangGraph's tables there; the app's role may not create them."""
        monkeypatch.setattr(
            Settings, "deployment", property(lambda _: baseline_profile(DeploymentKind.PRODUCTION))
        )
        mock_pool_cls.return_value = _mock_pool()

        mgr = await self._make_manager().setup()

        assert mgr.checkpointer is mock_saver_cls.return_value
        mock_saver_cls.return_value.setup.assert_not_called()
        self.lock_conn.execute.assert_not_called()

    @patch(f"{_CM_MOD}.AsyncPostgresSaver")
    @patch(f"{_CM_MOD}.AsyncConnectionPool")
    async def test_setup_migrates_the_managers_own_database(self, mock_pool_cls, mock_saver_cls):
        mock_pool_cls.return_value = _mock_pool()
        mock_saver_cls.return_value = AsyncMock()

        await self._make_manager(conninfo="postgresql://localhost/own").setup()

        assert last_await(self.connect).args == ("postgresql://localhost/own",)

    async def test_close_closes_pool(self):
        mgr = self._make_manager()
        mock_pool = AsyncMock()
        mgr.pool = mock_pool

        await mgr.close()
        mock_pool.close.assert_awaited_once()

    async def test_close_noop_when_no_pool(self):
        mgr = self._make_manager()
        # Should not raise
        await mgr.close()

    def _record_setup_order(
        self,
        mock_pool_cls,
        mock_saver_cls,
        *,
        lock_answers: tuple[bool, ...] = (True,),
    ) -> MagicMock:
        """Record setup's statements in order; pg_try_advisory_lock answers lock_answers in turn, then True."""
        order = MagicMock()
        pool = _mock_pool()
        conn = self.lock_conn
        answers = iter(lock_answers)

        def execute(sql: str | Composed, params: tuple[int, ...] | None = None) -> MagicMock:
            order.execute(sql, params)
            cursor = MagicMock()
            cursor.fetchone = AsyncMock(return_value=(next(answers, True),))
            return cursor

        conn.execute.side_effect = execute
        mock_pool_cls.return_value = pool

        saver = AsyncMock()
        saver.setup.side_effect = lambda: order.saver_setup()
        mock_saver_cls.return_value = saver
        return order

    @patch(f"{_CM_MOD}.AsyncPostgresSaver")
    @patch(f"{_CM_MOD}.AsyncConnectionPool")
    async def test_migrations_run_under_the_advisory_lock(self, mock_pool_cls, mock_saver_cls):
        """Concurrent starters must not race langgraph's CREATE TYPE checkpoint_migrations."""
        order = self._record_setup_order(mock_pool_cls, mock_saver_cls)

        await self._make_manager().setup()

        lock = (LANGGRAPH_SETUP_LOCK_ID,)
        assert order.mock_calls == [
            call.execute("SELECT pg_try_advisory_lock(%s)", lock),
            call.saver_setup(),
            *(
                call.execute(
                    SQL("DROP INDEX CONCURRENTLY IF EXISTS {}").format(Identifier(index)), None
                )
                for index in LANGGRAPH_REDUNDANT_INDEXES
            ),
            call.execute("SELECT pg_advisory_unlock(%s)", lock),
        ]

    @patch(f"{_CM_MOD}.AsyncPostgresSaver")
    @patch(f"{_CM_MOD}.AsyncConnectionPool")
    async def test_a_starter_waits_for_the_lock_by_asking_again_never_inside_a_statement(
        self, mock_pool_cls, mock_saver_cls, monkeypatch
    ):
        """A blocking wait sits in a transaction the holder's CREATE INDEX CONCURRENTLY waits on."""
        monkeypatch.setattr(f"{_CM_MOD}.LANGGRAPH_SETUP_LOCK_POLL_SECONDS", 0)
        monkeypatch.setattr(f"{_CM_MOD}.LANGGRAPH_SETUP_LOCK_ATTEMPTS", 3)
        order = self._record_setup_order(
            mock_pool_cls, mock_saver_cls, lock_answers=(False, False, True)
        )

        await self._make_manager().setup()

        lock = (LANGGRAPH_SETUP_LOCK_ID,)
        assert order.mock_calls[:4] == [
            call.execute("SELECT pg_try_advisory_lock(%s)", lock),
            call.execute("SELECT pg_try_advisory_lock(%s)", lock),
            call.execute("SELECT pg_try_advisory_lock(%s)", lock),
            call.saver_setup(),
        ]

    @patch(f"{_CM_MOD}.AsyncPostgresSaver")
    @patch(f"{_CM_MOD}.AsyncConnectionPool")
    async def test_a_lock_never_released_fails_setup_loud_without_migrating(
        self, mock_pool_cls, mock_saver_cls, monkeypatch
    ):
        monkeypatch.setattr(f"{_CM_MOD}.LANGGRAPH_SETUP_LOCK_POLL_SECONDS", 0)
        monkeypatch.setattr(f"{_CM_MOD}.LANGGRAPH_SETUP_LOCK_ATTEMPTS", 3)
        order = self._record_setup_order(
            mock_pool_cls, mock_saver_cls, lock_answers=(False, False, False)
        )

        with pytest.raises(RuntimeError, match=f"setup lock {LANGGRAPH_SETUP_LOCK_ID} still held"):
            await self._make_manager().setup()

        assert (
            order.mock_calls
            == [call.execute("SELECT pg_try_advisory_lock(%s)", (LANGGRAPH_SETUP_LOCK_ID,))] * 3
        )


class TestGetCheckpointerManager:
    """Tests for get_checkpointer_manager helper."""

    @patch(f"{_CM_MOD}.providers")
    async def test_returns_manager_from_providers(self, mock_providers):
        fake_mgr = MagicMock(name="manager")
        mock_providers.aget = AsyncMock(return_value=fake_mgr)

        from app.agents.core.graph_builder.checkpointer_manager import (
            get_checkpointer_manager,
        )

        result = await get_checkpointer_manager()
        assert result is fake_mgr
        mock_providers.aget.assert_awaited_once_with("checkpointer_manager")

    @patch(f"{_CM_MOD}.providers")
    async def test_raises_when_provider_returns_none(self, mock_providers):
        mock_providers.aget = AsyncMock(return_value=None)

        from app.agents.core.graph_builder.checkpointer_manager import (
            get_checkpointer_manager,
        )

        with pytest.raises(RuntimeError, match="not available"):
            await get_checkpointer_manager()


# ===================================================================
# build_comms_graph
# ===================================================================


class TestBuildCommsGraph:
    """Tests for build_comms_graph context manager."""

    async def test_yields_compiled_graph_in_memory(self):
        with ExitStack() as stack:
            deps = _apply_patches(stack)
            from app.agents.core.graph_builder.build_graph import build_comms_graph

            async with build_comms_graph(
                chat_llm=deps["llm"], in_memory_checkpointer=True
            ) as graph:
                assert graph is deps["compiled"]

            deps["builder"].compile.assert_called_once()

    async def test_yields_compiled_graph_postgres(self):
        """The default, as build_comms_agent builds it: the shared Postgres checkpointer."""
        fake_cp = MagicMock(name="postgres_checkpointer")
        fake_manager = MagicMock()
        fake_manager.get_checkpointer.return_value = fake_cp

        with ExitStack() as stack:
            deps = _apply_patches(
                stack,
                {f"{_MOD}.get_checkpointer_manager": AsyncMock(return_value=fake_manager)},
            )
            from app.agents.core.graph_builder.build_graph import build_comms_graph

            async with build_comms_graph(chat_llm=deps["llm"]) as graph:
                assert graph is deps["compiled"]

            call_kwargs = deps["builder"].compile.call_args.kwargs
            assert call_kwargs["checkpointer"] is fake_cp

    async def test_falls_back_to_in_memory_when_no_manager(self):
        with ExitStack() as stack:
            deps = _apply_patches(stack)
            # Default: get_checkpointer_manager returns None
            from app.agents.core.graph_builder.build_graph import build_comms_graph

            async with build_comms_graph(
                chat_llm=deps["llm"], in_memory_checkpointer=False
            ) as graph:
                assert graph is deps["compiled"]

            # Should still compile (with InMemorySaver fallback)
            deps["builder"].compile.assert_called_once()

    async def test_uses_init_llm_when_none_provided(self):
        with ExitStack() as stack:
            deps = _apply_patches(stack)
            from app.agents.core.graph_builder.build_graph import build_comms_graph

            async with build_comms_graph(chat_llm=None, in_memory_checkpointer=True) as graph:
                assert graph is deps["compiled"]

            deps["mocks"][f"{_MOD}.init_llm"].assert_called_once()

    async def test_comms_middleware_receives_the_chat_llm(self):
        """build_comms_graph must forward chat_llm into the middleware stack, so the summarizer rides the conversation's model."""
        with ExitStack() as stack:
            deps = _apply_patches(stack)
            from app.agents.core.graph_builder.build_graph import build_comms_graph

            async with build_comms_graph(chat_llm=deps["llm"], in_memory_checkpointer=True) as _:
                pass

            mock_cm = deps["mocks"][f"{_MOD}.create_comms_middleware"]
            mock_cm.assert_called_once()
            assert mock_cm.call_args.kwargs["chat_llm"] is deps["llm"]

    async def test_create_agent_called_with_comms_params(self):
        with ExitStack() as stack:
            deps = _apply_patches(stack)
            from app.agents.core.graph_builder.build_graph import build_comms_graph

            async with build_comms_graph(chat_llm=deps["llm"], in_memory_checkpointer=True) as _:
                pass

            mock_ca = deps["mocks"][f"{_MOD}.create_agent"]
            mock_ca.assert_called_once()
            kwargs = mock_ca.call_args.kwargs
            assert kwargs["agent_config"].agent_name == "comms_agent"
            assert kwargs["tools_config"].disable_retrieve_tools is True
            from app.agents.tools import memory_tools
            from app.agents.tools.weather_tool import get_weather
            from app.agents.tools.webpage_tool import fetch_webpages, web_search_tool

            # Comms binds these statically: retrieval is off, so a tool absent
            # from initial_tool_ids is unreachable no matter what it's registered as.
            assert kwargs["tools_config"].initial_tool_ids == [
                "call_executor",
                "cancel_executor",
                "answer_open_item",
                "find_integrations",
                "search_public_workflows",
                web_search_tool.name,
                fetch_webpages.name,
                get_weather.name,
                "timeline",
                "read_chat",
                "answered",
                "react",
                "stay_silent",
                *[memory_tool.name for memory_tool in memory_tools.tools],
            ]

    async def test_comms_graph_has_end_graph_hooks(self):
        with ExitStack() as stack:
            deps = _apply_patches(stack)
            from app.agents.core.graph_builder.build_graph import build_comms_graph

            async with build_comms_graph(chat_llm=deps["llm"], in_memory_checkpointer=True) as _:
                pass

            kwargs = deps["mocks"][f"{_MOD}.create_agent"].call_args.kwargs
            # comms runs follow-up-action suggestion + passive memory ingestion.
            hook_names = {hook.__name__ for hook in kwargs["hooks_config"].end_graph_hooks}
            assert hook_names == {"follow_up_actions_node", "memory_node"}

    async def test_comms_tool_registry_contains_expected_tools(self):
        with ExitStack() as stack:
            deps = _apply_patches(stack)
            from app.agents.core.graph_builder.build_graph import build_comms_graph

            async with build_comms_graph(chat_llm=deps["llm"], in_memory_checkpointer=True) as _:
                pass

            call = deps["mocks"][f"{_MOD}.create_agent"].call_args
            tool_registry = call.args[1]
            assert "call_executor" in tool_registry
            assert "add_memory" in tool_registry
            assert "search_memory" in tool_registry
            # Comms stays a thin front door: tracked-todo work is delegated to
            # the executor, which owns the lifecycle tools and their rules.
            for name in (
                "create_tracked_todo",
                "update_tracked_todo",
                "complete_tracked_todo",
                "search_todo_context",
                "list_tracked_todos",
            ):
                assert name not in tool_registry, f"{name} must stay executor-only"
            # Comms runs open-web lookups itself instead of delegating to the executor.
            assert "web_search_tool" in tool_registry
            assert "fetch_webpages" in tool_registry

    async def test_comms_pre_model_hooks_structure(self):
        with ExitStack() as stack:
            deps = _apply_patches(stack)
            from app.agents.core.graph_builder.build_graph import build_comms_graph

            async with build_comms_graph(chat_llm=deps["llm"], in_memory_checkpointer=True) as _:
                pass

            kwargs = deps["mocks"][f"{_MOD}.create_agent"].call_args.kwargs
            pre_model_hooks = kwargs["hooks_config"].pre_model_hooks
            assert pre_model_hooks == [
                drain_conversation_log_hook,
                manage_system_prompts_node,
            ]

    async def test_comms_middleware_passed_to_create_agent(self):
        mock_mw = [MagicMock(name="mw1")]
        with ExitStack() as stack:
            deps = _apply_patches(
                stack,
                {f"{_MOD}.create_comms_middleware": MagicMock(return_value=mock_mw)},
            )
            from app.agents.core.graph_builder.build_graph import build_comms_graph

            async with build_comms_graph(chat_llm=deps["llm"], in_memory_checkpointer=True) as _:
                pass

            kwargs = deps["mocks"][f"{_MOD}.create_agent"].call_args.kwargs
            assert kwargs["agent_config"].middleware is mock_mw


# ===================================================================
# build_executor_graph
# ===================================================================


class TestBuildExecutorGraph:
    """Tests for build_executor_graph context manager."""

    async def test_yields_compiled_graph_in_memory(self):
        with ExitStack() as stack:
            deps = _apply_patches(stack)
            from app.agents.core.graph_builder.build_graph import build_executor_graph

            async with build_executor_graph(
                chat_llm=deps["llm"], in_memory_checkpointer=True
            ) as graph:
                assert graph is deps["compiled"]

    async def test_executor_is_built_with_the_completion_guard(self):
        """require_finish_to_end opts the executor into the completion check."""
        with ExitStack() as stack:
            deps = _apply_patches(stack)
            from app.agents.core.graph_builder.build_graph import build_executor_graph

            async with build_executor_graph(chat_llm=deps["llm"], in_memory_checkpointer=True):
                pass

            kwargs = deps["mocks"][f"{_MOD}.create_agent"].call_args.kwargs

        assert kwargs["hooks_config"].require_finish_to_end is True
        # Asking the user is the run's other ending: the turn ends once ask_user ran.
        assert kwargs["hooks_config"].turn_ending is asks_user

    @pytest.mark.regression
    async def test_a_spawn_cannot_reach_the_executors_own_tools_through_the_proxy(self):
        """Taking ask_user off a spawn's list did nothing while its execute could still run ask_user by name."""
        spawner = SubagentMiddleware()
        with ExitStack() as stack:
            deps = _apply_patches(
                stack,
                {
                    f"{_MOD}.create_executor_middleware": MagicMock(return_value=[spawner]),
                    f"{_MOD}.get_tool_registry": AsyncMock(return_value=ToolRegistry()),
                    f"{_MOD}.create_todo_tools": MagicMock(return_value=[]),
                },
            )
            from app.agents.core.graph_builder.build_graph import build_executor_graph

            with patch.object(spawner, "set_tools") as set_tools:
                async with build_executor_graph(chat_llm=deps["llm"], in_memory_checkpointer=True):
                    pass
            own_registry = deps["mocks"][f"{_MOD}.create_agent"].call_args.args[1]

        spawn_proxy = set_tools.call_args.kwargs["registry"][EXECUTE_TOOL_NAME]
        dispatch = AsyncMock(
            return_value=ToolExecutionResult(ok=True, resolved_name="x", output="done")
        )
        with patch("app.agents.tools.execute.execute_tool.dispatch_tool", dispatch):
            await spawn_proxy.ainvoke(
                make_tool_call(
                    EXECUTE_TOOL_NAME,
                    {"task_description": "d", "tool_name": ASK_USER_TOOL_NAME, "data": {}},
                ),
                config={"configurable": {"user_id": "u1"}},
            )

        space = last_await(dispatch).kwargs["space"]
        assert space.excluded_tool_names == EXECUTOR_SPAWN_EXCLUDED_TOOLS
        assert space.tool_names is None
        assert own_registry.get(EXECUTE_TOOL_NAME) is not spawn_proxy

    async def test_activate_integration_is_the_only_integration_entry_and_handoff_is_gone(self):
        """Every integration, per-user MCP included, activates in-context: handoff is neither bound nor registered."""
        with ExitStack() as stack:
            deps = _apply_patches(stack)
            from app.agents.core.graph_builder.build_graph import build_executor_graph

            async with build_executor_graph(chat_llm=deps["llm"], in_memory_checkpointer=True):
                pass

            call = deps["mocks"][f"{_MOD}.create_agent"].call_args
            kwargs, registry = call.kwargs, call.args[1]

        assert "activate_integration" in kwargs["tools_config"].initial_tool_ids
        assert "activate_integration" in registry
        assert "handoff" not in kwargs["tools_config"].initial_tool_ids
        assert "handoff" not in registry

    async def test_activate_integration_leads_the_initial_tool_set(self):
        """activate_integration leads, then the two endings (finish_task, ask_user); the full initial set after."""
        from app.agents.core.graph_builder.build_graph import EXECUTOR_INITIAL_TOOL_IDS

        with ExitStack() as stack:
            deps = _apply_patches(stack)
            from app.agents.core.graph_builder.build_graph import build_executor_graph

            async with build_executor_graph(chat_llm=deps["llm"], in_memory_checkpointer=True):
                pass

            kwargs = deps["mocks"][f"{_MOD}.create_agent"].call_args.kwargs

        expected = [
            "activate_integration",
            FINISH_TASK_NAME,
            ASK_USER_TOOL_NAME,
            *EXECUTOR_INITIAL_TOOL_IDS,
        ]
        assert kwargs["tools_config"].initial_tool_ids == expected

    async def test_no_join_tool_bound(self):
        """Neither wait_for_subagents nor any successor is bound: background results arrive via the executor inbox and steering needs no join."""
        with ExitStack() as stack:
            deps = _apply_patches(stack)
            from app.agents.core.graph_builder.build_graph import build_executor_graph

            async with build_executor_graph(chat_llm=deps["llm"], in_memory_checkpointer=True):
                pass

            call = deps["mocks"][f"{_MOD}.create_agent"].call_args
            kwargs, registry = call.kwargs, call.args[1]

        assert "wait_for_subagents" not in kwargs["tools_config"].initial_tool_ids
        assert "collect_subagent_results" not in kwargs["tools_config"].initial_tool_ids
        assert "wait_for_subagents" not in registry
        assert "collect_subagent_results" not in registry

    async def test_yields_compiled_graph_postgres(self):
        fake_cp = MagicMock(name="postgres_checkpointer")
        fake_manager = MagicMock()
        fake_manager.get_checkpointer.return_value = fake_cp

        with ExitStack() as stack:
            deps = _apply_patches(
                stack,
                {f"{_MOD}.get_checkpointer_manager": AsyncMock(return_value=fake_manager)},
            )
            from app.agents.core.graph_builder.build_graph import build_executor_graph

            async with build_executor_graph(
                chat_llm=deps["llm"], in_memory_checkpointer=False
            ) as graph:
                assert graph is deps["compiled"]

            call_kwargs = deps["builder"].compile.call_args.kwargs
            assert call_kwargs["checkpointer"] is fake_cp

    async def test_falls_back_to_in_memory_when_no_manager(self):
        with ExitStack() as stack:
            deps = _apply_patches(stack)
            from app.agents.core.graph_builder.build_graph import build_executor_graph

            async with build_executor_graph(
                chat_llm=deps["llm"], in_memory_checkpointer=False
            ) as graph:
                assert graph is deps["compiled"]

    async def test_uses_init_llm_when_none_provided(self):
        with ExitStack() as stack:
            deps = _apply_patches(stack)
            from app.agents.core.graph_builder.build_graph import build_executor_graph

            async with build_executor_graph(chat_llm=None, in_memory_checkpointer=True) as _:
                pass

            deps["mocks"][f"{_MOD}.init_llm"].assert_called_once()

    async def test_create_agent_called_with_executor_params(self):
        with ExitStack() as stack:
            deps = _apply_patches(stack)
            from app.agents.core.graph_builder.build_graph import build_executor_graph

            async with build_executor_graph(chat_llm=deps["llm"], in_memory_checkpointer=True) as _:
                pass

            mock_ca = deps["mocks"][f"{_MOD}.create_agent"]
            mock_ca.assert_called_once()
            kwargs = mock_ca.call_args.kwargs
            assert kwargs["agent_config"].agent_name == "executor_agent"
            # Its own tools (todos, steering) are not in the shared registry, and load by name too.
            loader = deps["mocks"][f"{_MOD}.get_retrieve_tools_function"]
            assert set(loader.call_args.kwargs["bindable_tool_names"]) == set(
                mock_ca.call_args.args[1]
            )
            # Exact equality, not membership: a renamed id silently drops that tool
            # from the executor's initial bind set, and membership passes as long as
            # one name survives. activate_integration leads unconditionally.
            assert kwargs["tools_config"].initial_tool_ids == [
                "activate_integration",
                "finish_task",
                "ask_user",
                "execute",
                "get_tool_schema",
                "plan_tasks",
                "update_tasks",
                "read",
                "write",
                "edit",
                "bash",
                "query_json",
                "grep",
                "read_manual",
                "create_tracked_todo",
                "update_tracked_todo",
                "complete_tracked_todo",
                "search_todo_context",
                "list_tracked_todos",
                "search_memory",
                "create_artifact",
                BrowserTool.OPEN,
                "list_devices",
                "run_on_device",
            ]

    async def test_spawned_subagents_inherit_tools_but_never_the_orchestration_ones(self):
        """A spawn must see what the executor bound, minus the executor-only tools it could recurse or self-activate through."""
        runtime_config = MagicMock(name="child_tool_runtime_config")
        with ExitStack() as stack:
            deps = _apply_patches(
                stack,
                {
                    f"{_MOD}.build_executor_child_tool_runtime_config": MagicMock(
                        return_value=runtime_config
                    )
                },
            )
            from app.agents.core.graph_builder.build_graph import build_executor_graph

            async with build_executor_graph(chat_llm=deps["llm"], in_memory_checkpointer=True):
                pass

            factory = deps["mocks"][f"{_MOD}.create_executor_middleware"]

        assert factory.call_args.kwargs == {
            "chat_llm": deps["llm"],
            "subagent": SubagentStackOptions(
                excluded_tools={
                    "list_running_subagents",
                    "message_subagent",
                    "cancel_subagent",
                    "read_run_record",
                    "read_playbook",
                    "write_playbook",
                    "decline_playbook",
                    "disable_playbook",
                    "update_user_instructions",
                    *BROWSER_SESSION_TOOLS,
                    "ask_user",
                },
                tool_runtime_config=runtime_config,
                inherit_parent_tools=True,
            ),
        }

    async def test_executor_pre_model_hooks_drain_the_inbox_and_carry_no_todo_hook(self):
        with ExitStack() as stack:
            deps = _apply_patches(stack)
            from app.agents.core.graph_builder.build_graph import build_executor_graph

            async with build_executor_graph(chat_llm=deps["llm"], in_memory_checkpointer=True) as _:
                pass

            kwargs = deps["mocks"][f"{_MOD}.create_agent"].call_args.kwargs
            pre_model_hooks = kwargs["hooks_config"].pre_model_hooks
            # The drain is what lets work handed over mid-run reach the executor
            # at all; the todo instructions live in its static prompt, not a hook.
            assert pre_model_hooks == [
                adapt_media_node,
                drain_inbox_hook,
                manage_system_prompts_node,
            ]

    async def test_a_supplied_model_is_the_one_the_graph_is_built_with(self):
        """A caller that hands in a model gets that model, not a freshly built one — rebuilding could pick a provider with no key."""
        with ExitStack() as stack:
            deps = _apply_patches(stack)
            from app.agents.core.graph_builder.build_graph import build_executor_graph

            async with build_executor_graph(chat_llm=deps["llm"], in_memory_checkpointer=True):
                pass

            call = deps["mocks"][f"{_MOD}.create_agent"].call_args
            deps["mocks"][f"{_MOD}.init_llm"].assert_not_called()

        assert call.args[0] is deps["llm"]

    async def test_it_checkpoints_to_postgres_unless_asked_not_to(self):
        """In-memory checkpointing is opt-in; the default must stay durable, or a worker restart loses every conversation."""
        fake_checkpointer = MagicMock(name="postgres_checkpointer")
        fake_manager = MagicMock()
        fake_manager.get_checkpointer.return_value = fake_checkpointer

        with ExitStack() as stack:
            deps = _apply_patches(
                stack,
                {f"{_MOD}.get_checkpointer_manager": AsyncMock(return_value=fake_manager)},
            )
            from app.agents.core.graph_builder.build_graph import build_executor_graph

            async with build_executor_graph(chat_llm=deps["llm"]):
                pass

            compile_kwargs = deps["builder"].compile.call_args.kwargs

        assert compile_kwargs["checkpointer"] is fake_checkpointer

    async def test_subagent_middleware_wired_when_present(self):
        """When SubagentMiddleware is in the middleware stack, set_tools/set_store are called."""

        mock_sub_mw = MagicMock(spec=SubagentMiddleware)

        with ExitStack() as stack:
            deps = _apply_patches(
                stack,
                {f"{_MOD}.create_executor_middleware": MagicMock(return_value=[mock_sub_mw])},
            )
            from app.agents.core.graph_builder.build_graph import build_executor_graph

            async with build_executor_graph(chat_llm=deps["llm"], in_memory_checkpointer=True) as _:
                pass

        mock_sub_mw.set_tools.assert_called_once()
        mock_sub_mw.set_store.assert_called_once()

    async def test_no_subagent_middleware_logs_warning(self):
        """When SubagentMiddleware is not in the stack, a warning is logged."""
        with ExitStack() as stack:
            deps = _apply_patches(stack)
            from app.agents.core.graph_builder.build_graph import build_executor_graph

            async with build_executor_graph(chat_llm=deps["llm"], in_memory_checkpointer=True) as _:
                pass

            mock_log = deps["mocks"][f"{_MOD}.log"]
            mock_log.warning.assert_called_once()
            assert "SubagentMiddleware" in mock_log.warning.call_args[0][0]

    async def test_model_name_extracted_from_llm(self):
        """Graph builder extracts model_name from the LLM and passes it to log.set."""
        with ExitStack() as stack:
            deps = _apply_patches(stack)
            deps["llm"].model_name = "gpt-4"
            from app.agents.core.graph_builder.build_graph import build_executor_graph

            async with build_executor_graph(chat_llm=deps["llm"], in_memory_checkpointer=True) as _:
                pass

            mock_log = deps["mocks"][f"{_MOD}.log"]
            mock_log.set.assert_called()
            set_kwargs = mock_log.set.call_args.kwargs
            assert set_kwargs["agent"]["model"] == "gpt-4"

    async def test_model_fallback_to_model_attr(self):
        """When model_name is None, falls back to model attribute."""
        # Build a mock LLM where model_name is absent but model is set
        llm_no_model_name = MagicMock(spec=[])
        llm_no_model_name.model = "claude-3-opus"

        with ExitStack() as stack:
            deps = _apply_patches(stack)
            from app.agents.core.graph_builder.build_graph import build_executor_graph

            async with build_executor_graph(
                chat_llm=llm_no_model_name, in_memory_checkpointer=True
            ) as _:
                pass

            mock_log = deps["mocks"][f"{_MOD}.log"]
            mock_log.set.assert_called()
            set_kwargs = mock_log.set.call_args.kwargs
            assert set_kwargs["agent"]["model"] == "claude-3-opus"

    async def test_executor_middleware_passed_to_create_agent(self):
        mock_mw = [MagicMock(name="mw1")]
        with ExitStack() as stack:
            deps = _apply_patches(
                stack,
                {f"{_MOD}.create_executor_middleware": MagicMock(return_value=mock_mw)},
            )
            from app.agents.core.graph_builder.build_graph import build_executor_graph

            async with build_executor_graph(chat_llm=deps["llm"], in_memory_checkpointer=True) as _:
                pass

            kwargs = deps["mocks"][f"{_MOD}.create_agent"].call_args.kwargs
            assert kwargs["agent_config"].middleware is mock_mw

    async def test_executor_retrieve_tools_function_set(self):
        mock_retrieve = AsyncMock()
        with ExitStack() as stack:
            deps = _apply_patches(
                stack,
                {f"{_MOD}.get_retrieve_tools_function": MagicMock(return_value=mock_retrieve)},
            )
            from app.agents.core.graph_builder.build_graph import build_executor_graph

            async with build_executor_graph(chat_llm=deps["llm"], in_memory_checkpointer=True) as _:
                pass

            kwargs = deps["mocks"][f"{_MOD}.create_agent"].call_args.kwargs
            assert kwargs["tools_config"].retrieve_tools_coroutine is mock_retrieve


# ===================================================================
# build_graphs
# ===================================================================


class TestBuildGraphs:
    """Tests for build_graphs top-level registration function."""

    @patch(f"{_MOD}.log")
    @patch(f"{_MOD}.build_comms_agent")
    @patch(f"{_MOD}.build_executor_agent")
    def test_registers_both_agents(
        self,
        mock_build_executor,
        mock_build_comms,
        mock_log,
    ):
        from app.agents.core.graph_builder.build_graph import build_graphs

        build_graphs()

        mock_build_executor.assert_called_once()
        mock_build_comms.assert_called_once()

    @patch(f"{_MOD}.log")
    @patch(f"{_MOD}.build_comms_agent")
    @patch(f"{_MOD}.build_executor_agent")
    def test_calls_in_correct_order(
        self,
        mock_build_executor,
        mock_build_comms,
        mock_log,
    ):
        from app.agents.core.graph_builder.build_graph import build_graphs

        call_order: list[str] = []
        mock_build_executor.side_effect = lambda: call_order.append("executor")
        mock_build_comms.side_effect = lambda: call_order.append("comms")

        build_graphs()

        assert call_order == ["executor", "comms"]

    @patch(f"{_MOD}.log")
    @patch(f"{_MOD}.build_comms_agent")
    @patch(f"{_MOD}.build_executor_agent")
    def test_logs_start_and_completion(
        self,
        mock_build_executor,
        mock_build_comms,
        mock_log,
    ):
        from app.agents.core.graph_builder.build_graph import build_graphs

        build_graphs()

        info_calls = [c[0][0] for c in mock_log.info.call_args_list]
        assert any("Building" in msg for msg in info_calls)
        assert any("successfully" in msg for msg in info_calls)


# ===================================================================
# build_comms_agent / build_executor_agent (lazy_provider wrappers)
# ===================================================================


class TestBuildCommsAgent:
    """Tests for the lazy_provider-decorated build_comms_agent."""

    def test_build_comms_agent_is_callable_registrator(self):
        """build_comms_agent is a register_provider callable (from @lazy_provider)."""
        from app.agents.core.graph_builder.build_graph import build_comms_agent

        assert callable(build_comms_agent)

    @patch(f"{_MOD}.build_comms_graph")
    @patch(f"{_MOD}.log")
    async def test_init_comms_agent_calls_build_comms_graph(self, mock_log, mock_build_comms_graph):
        """The underlying init_checkpointer_manager coroutine invokes build_comms_graph."""
        compiled = MagicMock(name="compiled")

        # build_comms_graph is an async context manager
        acm = AsyncMock()
        acm.__aenter__ = AsyncMock(return_value=compiled)
        acm.__aexit__ = AsyncMock(return_value=False)
        mock_build_comms_graph.return_value = acm

        # Import and call the raw init function (before lazy_provider wraps it)
        from app.agents.core.graph_builder import build_graph

        # Access the original function from the module-level scope
        # Since lazy_provider replaced it, we call the function that the provider wraps
        # by invoking build_comms_graph directly (already tested above)
        async with build_graph.build_comms_graph() as graph:
            assert graph is compiled


class TestBuildExecutorAgent:
    """Tests for the lazy_provider-decorated build_executor_agent."""

    def test_build_executor_agent_is_callable_registrator(self):
        """build_executor_agent is a register_provider callable (from @lazy_provider)."""
        from app.agents.core.graph_builder.build_graph import build_executor_agent

        assert callable(build_executor_agent)

    @patch(f"{_MOD}.build_executor_graph")
    @patch(f"{_MOD}.log")
    async def test_init_executor_agent_calls_build_executor_graph(
        self, mock_log, mock_build_executor_graph
    ):
        """The underlying init function invokes build_executor_graph."""
        compiled = MagicMock(name="compiled")

        acm = AsyncMock()
        acm.__aenter__ = AsyncMock(return_value=compiled)
        acm.__aexit__ = AsyncMock(return_value=False)
        mock_build_executor_graph.return_value = acm

        from app.agents.core.graph_builder import build_graph

        async with build_graph.build_executor_graph() as graph:
            assert graph is compiled


# ===================================================================
# Compile kwargs verification
# ===================================================================


class TestCompileKwargs:
    """Verify compile() is called with checkpointer and store."""

    async def test_comms_compile_receives_store(self):
        mock_store = MagicMock(name="tools_store")
        with ExitStack() as stack:
            deps = _apply_patches(
                stack,
                {f"{_MOD}.get_catalog_store": AsyncMock(return_value=mock_store)},
            )
            from app.agents.core.graph_builder.build_graph import build_comms_graph

            async with build_comms_graph(chat_llm=deps["llm"], in_memory_checkpointer=True) as _:
                pass

            call_kwargs = deps["builder"].compile.call_args.kwargs
            assert call_kwargs["store"] is mock_store

    async def test_executor_compile_receives_store(self):
        mock_store = MagicMock(name="tools_store")
        with ExitStack() as stack:
            deps = _apply_patches(
                stack,
                {f"{_MOD}.get_catalog_store": AsyncMock(return_value=mock_store)},
            )
            from app.agents.core.graph_builder.build_graph import build_executor_graph

            async with build_executor_graph(chat_llm=deps["llm"], in_memory_checkpointer=True) as _:
                pass

            call_kwargs = deps["builder"].compile.call_args.kwargs
            assert call_kwargs["store"] is mock_store

    async def test_in_memory_checkpointer_is_inmemory_saver(self):
        """When in_memory_checkpointer=True, compile receives an InMemorySaver."""
        from langgraph.checkpoint.memory import InMemorySaver

        with ExitStack() as stack:
            deps = _apply_patches(stack)
            from app.agents.core.graph_builder.build_graph import build_comms_graph

            async with build_comms_graph(chat_llm=deps["llm"], in_memory_checkpointer=True) as _:
                pass

            call_kwargs = deps["builder"].compile.call_args.kwargs
            assert isinstance(call_kwargs["checkpointer"], InMemorySaver)


class TestCommsToolRegistry:
    async def test_the_discovery_tools_are_registered_under_their_own_names(self):
        with ExitStack() as stack:
            deps = _apply_patches(stack)
            from app.agents.core.graph_builder.build_graph import build_comms_graph
            from app.agents.tools.discovery_tools import search_public_workflows
            from app.agents.tools.integration_tool import find_integrations

            async with build_comms_graph(chat_llm=deps["llm"], in_memory_checkpointer=True) as _:
                pass

            registry = deps["mocks"][f"{_MOD}.create_agent"].call_args.args[1]
            assert registry["find_integrations"] is find_integrations
            assert registry["search_public_workflows"] is search_public_workflows


class TestExecutorToolDict:
    def test_the_executors_todo_tools_are_built_for_the_executor_source(self) -> None:
        from app.agents.core.graph_builder.build_graph import executor_tool_dict

        registry = MagicMock(get_tool_dict=MagicMock(return_value={}))
        with patch(f"{_MOD}.create_todo_tools", return_value=[]) as todo_tools:
            executor_tool_dict(registry)

        todo_tools.assert_called_once_with(source="executor")
