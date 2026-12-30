"""Infra tests for tool runtime configuration and spawned subagent tool wiring."""

from dataclasses import dataclass
import json
from types import SimpleNamespace
from typing import Any, cast, override
from unittest.mock import AsyncMock, MagicMock, patch

from langchain_core.language_models import LanguageModelLike
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.tools import BaseTool, tool
from langgraph.store.base import SearchOp
import pytest

from app.agents.core.nodes.pre_model_hooks import worker_pre_model_hooks
from app.agents.core.subagents.base_subagent import (
    SubAgentFactory,
    SubAgentToolConfig,
    build_scoped_tool_dict,
)
from app.agents.core.subagents.integration_activation import activate_integration
from app.agents.core.subagents.spawn_agent import _build_spawn_graph, _SpawnTools
from app.agents.middleware.factory import SubagentStackOptions
from app.agents.middleware.subagent import SubagentMiddleware, SubagentMiddlewareConfig
from app.agents.tools.coding.bash_tool import _BashResult
from app.agents.tools.core import retrieval as retrieval_module
from app.agents.tools.core.registry import ToolRegistry
from app.agents.tools.core.retrieval import (
    _RankedHits,
    _render_discovery_response,
    _split_prefixed_entry,
    get_retrieve_tools_function,
)
from app.agents.tools.core.tool_runtime_config import (
    ToolRuntimeConfig,
    build_create_agent_tool_kwargs,
    build_executor_child_tool_runtime_config,
    build_provider_parent_tool_runtime_config,
)
from app.agents.tools.execute.dispatch import ToolExecutionResult
from app.agents.tools.finish_task_tool import finish_task
from app.agents.tools.instructions_tools import (
    get_user_instructions,
    update_integration_instructions,
)
from app.constants import agents as agents_constants
from app.constants.execute import ACTIVATE_INTEGRATION_TOOL_NAME, EXECUTE_TOOL_NAME
from app.constants.general import FINISH_TASK_NAME, SPAWN_AGENT_NAME
from app.models.integration_models import UserToolNamespaces
from app.models.stream_events import ToolRunOutcome
from app.override.langgraph_bigtool.agent_config import AgentConfig, ToolRetrievalConfig
from app.override.langgraph_bigtool.create_agent import create_agent
from app.override.langgraph_bigtool.utils import RetrieveToolsResult
from shared.py.approvals import HilGuardSource
from tests.factories import make_tool_call
from tests.helpers import BindableToolsFakeModel, PassthroughFakeLLM, last_await


@tool
def vfs_read(path: str = "") -> str:
    """Test vfs read tool."""
    return f"read:{path}"


@tool
def normal_tool(value: str = "") -> str:
    """Test normal tool."""
    return f"ok:{value}"


@tool
def handoff(task: str = "") -> str:
    """Test handoff tool."""
    return task


@tool
def spawn_subagent(task: str = "") -> str:
    """Test spawn tool."""
    return task


class _FakeLLM(PassthroughFakeLLM):
    """Simple fake LLM for create_agent flow tests."""

    def __init__(self) -> None:
        self.bind_calls: list[list[str]] = []
        self._invoke_count = 0

    def bind_tools(self, _tools: Any, **_kwargs: Any) -> "_FakeLLM":
        # Overridden only to record what was bound; the assertions read this.
        names = [getattr(t, "name", str(t)) for t in _tools]
        self.bind_calls.append(names)
        return self

    async def ainvoke(self, _messages: list[Any], config: Any = None) -> AIMessage:
        self._invoke_count += 1
        if self._invoke_count == 1:
            return AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "tc1",
                        "name": "_dummy_retrieve_tools",
                        "args": {"exact_tool_names": ["subagent:gmail", "normal_tool"]},
                    }
                ],
            )
        return AIMessage(content="done", tool_calls=[])

    def invoke(self, _messages: list[Any], config: Any = None) -> AIMessage:
        self._invoke_count += 1
        if self._invoke_count == 1:
            return AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "tc1",
                        "name": "_dummy_retrieve_tools",
                        "args": {"exact_tool_names": ["subagent:gmail", "normal_tool"]},
                    }
                ],
            )
        return AIMessage(content="done", tool_calls=[])


def _dummy_retrieve_tools(**_kwargs: Any) -> RetrieveToolsResult:
    """Stand in for retrieve_tools in the create_agent flow test."""
    return {
        "tools_to_bind": ["subagent:gmail", "normal_tool"],
        "response": ["subagent:gmail", "normal_tool"],
    }


async def _dummy_retrieve_tools_async(**_kwargs: Any) -> RetrieveToolsResult:
    """Async dummy retrieve_tools for create_agent flow test."""
    return _dummy_retrieve_tools()


class _DummyCategory:
    def __init__(self, space: str, tools: list[BaseTool]):
        self.space = space
        self.tools = [SimpleNamespace(name=t.name, tool=t) for t in tools]


class _DummyRegistry:
    def __init__(self, category_tools: list[BaseTool], full_tools: dict[str, BaseTool]):
        self._category = _DummyCategory("provider_space", category_tools)
        self._full_tools = full_tools

    def get_category_by_space(self, space: str):
        return self._category if space == "provider_space" else None

    def get_tool_dict(self):
        return dict(self._full_tools)

    def get_category_of_tool(self, tool_name: str):
        # Every tool this double knows is internal: startup partition must
        # keep binding them. An integration double belongs in the test that
        # pins preloading, not here.
        return "general" if tool_name in self._full_tools else "unknown"

    def get_category(self, name: str):
        return SimpleNamespace(require_integration=False)


class _DummyBuilder:
    def __init__(self, kwargs: dict[str, Any]) -> None:
        self.kwargs = kwargs

    def compile(self, **_kwargs: Any) -> object:
        return object()


class _FakeStore:
    """Minimal async store for retrieval query tests."""

    def __init__(self, data: dict[tuple[str, ...], list[Any]]) -> None:
        self._data = data
        self.calls: list[tuple[tuple[str, ...], str, int]] = []

    async def abatch(self, ops: list[SearchOp]) -> list[list[Any]]:
        for op in ops:
            self.calls.append((op.namespace_prefix, op.query or "", op.limit))
        return [self._data.get(op.namespace_prefix, []) for op in ops]


class _RetrieveRegistry:
    """Registry behavior needed by retrieval.py."""

    def __init__(self, tool_names: list[str]) -> None:
        self._tool_names = tool_names

    def get_tool_names(self):
        return self._tool_names

    def get_category_of_tool(self, tool_name: str) -> str:
        if tool_name == "delegated_tool":
            return "delegated_cat"
        return "general_cat"

    def get_category(self, name: str):
        if name == "delegated_cat":
            return SimpleNamespace(is_delegated=True, require_integration=False)
        return SimpleNamespace(is_delegated=False, require_integration=False)

    def get_tool_meta(self, tool_name: str):
        """Read by the JSON-bucketed discovery response for a tool's description.

        None is a real registry answer (an unindexed name), and the entry
        builder has to stay correct for it, so returning it here keeps the fake
        honest rather than inventing metadata the tests never assert on.
        """
        return


async def _run_provider_subagent_factory(
    *,
    use_direct_tools: bool,
    disable_retrieve_tools: bool,
    auto_bind_tools: list[str] | None = None,
) -> tuple[dict[str, Any], SubagentMiddleware]:
    """Run SubAgentFactory with patched infra and capture wiring kwargs."""
    provider_tool = normal_tool
    full_tools = {
        "normal_tool": normal_tool,
        "vfs_read": vfs_read,
        "search_memory": normal_tool,
        "auto_tool": normal_tool,
    }
    dummy_registry = _DummyRegistry([provider_tool], full_tools)
    captured_kwargs: dict[str, Any] = {}

    def _fake_create_agent(**kwargs: Any):
        captured_kwargs.update(kwargs)
        return _DummyBuilder(kwargs)

    mw = SubagentMiddleware(
        SubagentMiddlewareConfig(
            llm=None,
            tool_registry=full_tools,
            store=MagicMock(),
            tool_runtime_config=ToolRuntimeConfig(initial_tool_names=["vfs_read"]),
        )
    )

    with (
        patch(
            "app.agents.core.subagents.base_subagent.get_catalog_store",
            new=AsyncMock(return_value=MagicMock()),
        ),
        patch(
            "app.agents.core.subagents.base_subagent.get_tool_registry",
            new=AsyncMock(return_value=dummy_registry),
        ),
        patch(
            "app.agents.core.subagents.base_subagent.create_agent",
            new=_fake_create_agent,
        ),
        patch(
            "app.agents.core.subagents.base_subagent.create_subagent_middleware",
            return_value=[mw],
        ),
        patch(
            "app.agents.core.subagents.base_subagent.get_checkpointer_manager",
            new=AsyncMock(return_value=SimpleNamespace(get_checkpointer=object)),
        ),
    ):
        await SubAgentFactory.create_provider_subagent(
            provider="provider",
            name="provider_agent",
            # A real chat LLM always carries a context-window profile
            # (init_*_llm pin it); fractional-token middleware requires it.
            llm=BindableToolsFakeModel(responses=[], profile={"max_input_tokens": 1_000_000}),
            config=SubAgentToolConfig(
                tool_space="provider_space",
                use_direct_tools=use_direct_tools,
                disable_retrieve_tools=disable_retrieve_tools,
                auto_bind_tools=auto_bind_tools,
            ),
        )

    return captured_kwargs, mw


@pytest.mark.asyncio
async def test_the_subagent_stack_is_wired_with_the_parents_llm_and_space():
    """The middleware options carry the parent's llm (summarization/compaction ride it) and tool space — and never request spawn: subagents cannot spawn sub-subagents (see test_subagent_cannot_spawn for the factory-level pin)."""
    llm = BindableToolsFakeModel(responses=[], profile={"max_input_tokens": 1_000_000})
    full_tools = {
        "normal_tool": normal_tool,
        "vfs_read": vfs_read,
        "search_memory": normal_tool,
    }
    dummy_registry = _DummyRegistry([normal_tool], full_tools)
    captured: dict[str, Any] = {}

    mw = SubagentMiddleware(
        SubagentMiddlewareConfig(
            llm=None,
            tool_registry=full_tools,
            store=MagicMock(),
            tool_runtime_config=ToolRuntimeConfig(initial_tool_names=["vfs_read"]),
        )
    )

    def _spy_create_subagent_middleware(
        *,
        chat_llm: Any,
        agent_name: str = "provider_subagent",
        subagent: SubagentStackOptions,
    ) -> list[Any]:
        captured["chat_llm"] = chat_llm
        captured["agent_name"] = agent_name
        captured["subagent"] = subagent
        return [mw]

    with (
        patch(
            "app.agents.core.subagents.base_subagent.get_catalog_store",
            new=AsyncMock(return_value=MagicMock()),
        ),
        patch(
            "app.agents.core.subagents.base_subagent.get_tool_registry",
            new=AsyncMock(return_value=dummy_registry),
        ),
        patch(
            "app.agents.core.subagents.base_subagent.create_agent",
            new=lambda **kwargs: _DummyBuilder(kwargs),
        ),
        patch(
            "app.agents.core.subagents.base_subagent.create_subagent_middleware",
            new=_spy_create_subagent_middleware,
        ),
        patch(
            "app.agents.core.subagents.base_subagent.get_checkpointer_manager",
            new=AsyncMock(return_value=SimpleNamespace(get_checkpointer=object)),
        ),
    ):
        await SubAgentFactory.create_provider_subagent(
            provider="provider",
            name="provider_agent",
            llm=llm,
            config=SubAgentToolConfig(tool_space="provider_space"),
        )

    options = captured["subagent"]
    assert captured["agent_name"] == "provider_agent"
    assert options.enabled is False
    assert captured["chat_llm"] is llm
    assert options.registry is None
    assert options.tool_space == "provider_space"


@pytest.mark.asyncio
async def test_tool_runtime_config_builders_cover_direct_and_dynamic_modes():
    parent_dynamic = build_provider_parent_tool_runtime_config(
        provider_tool_names=["p1", "p2"],
        todo_tool_names=["t1"],
        auto_bind_tool_names=["auto1"],
        use_direct_tools=False,
        disable_retrieve_tools=False,
    )
    assert parent_dynamic.enable_retrieve_tools is True
    assert "read" in parent_dynamic.initial_tool_names
    assert "auto1" in parent_dynamic.initial_tool_names

    parent_direct = build_provider_parent_tool_runtime_config(
        provider_tool_names=["p1", "p2"],
        todo_tool_names=["t1"],
        auto_bind_tool_names=None,
        use_direct_tools=True,
        disable_retrieve_tools=True,
    )
    assert parent_direct.enable_retrieve_tools is False
    assert "p1" in parent_direct.initial_tool_names
    assert "read" in parent_direct.initial_tool_names
    assert parent_direct.initial_tool_names == [
        "p1",
        "p2",
        "t1",
        "finish_task",
        "read",
        "bash",
        "query_json",
        "grep",
    ]

    executor_child = build_executor_child_tool_runtime_config()
    assert executor_child.enable_retrieve_tools is True
    assert executor_child.initial_tool_names == [
        "read",
        "bash",
        "query_json",
        "grep",
        "execute",
        "get_tool_schema",
        "activate_integration",
        "finish_task",
    ]

    kwargs = build_create_agent_tool_kwargs(parent_dynamic, tool_space="provider_space")
    tools_config = kwargs["tools_config"]
    assert tools_config.initial_tool_ids == parent_dynamic.initial_tool_names
    assert tools_config.retrieve_tools_coroutine is not None


def test_a_dynamic_provider_agent_binds_the_execute_proxy_at_startup() -> None:
    """Provider tools are not pre-bound in dynamic mode, so execute + get_tool_schema are its only way to run one."""
    config = build_provider_parent_tool_runtime_config(
        provider_tool_names=["GMAIL_SEND_EMAIL"],
        todo_tool_names=["create_todo"],
        auto_bind_tool_names=["GMAIL_FETCH_EMAILS"],
        use_direct_tools=False,
        disable_retrieve_tools=False,
    )

    assert config.initial_tool_names == [
        "search_memory",
        "read",
        "bash",
        "query_json",
        "grep",
        "execute",
        "get_tool_schema",
        "finish_task",
        "create_todo",
        "GMAIL_FETCH_EMAILS",
    ]


def test_build_create_agent_tool_kwargs_hands_retrieval_scoping_through_verbatim():
    """Nulling or dropping tool_space, the discovery toggle, or the bindable set silently widens what a subagent can discover."""
    sentinel = AsyncMock()
    config = ToolRuntimeConfig(
        initial_tool_names=["read"],
        enable_retrieve_tools=True,
        include_subagents_in_retrieve=True,
    )
    with patch(
        "app.agents.tools.core.tool_runtime_config.get_retrieve_tools_function",
        return_value=sentinel,
    ) as mock_get:
        kwargs = build_create_agent_tool_kwargs(
            config,
            tool_space="provider_space",
            bindable_tool_names={"vfs_read"},
        )

    mock_get.assert_called_once_with(
        tool_space="provider_space",
        include_subagents=True,
        bindable_tool_names={"vfs_read"},
    )
    assert kwargs["tools_config"].retrieve_tools_coroutine is sentinel
    assert kwargs["tools_config"].initial_tool_ids == ["read"]
    assert kwargs["tools_config"].disable_retrieve_tools is False


async def _spawn_graph_agent_kwargs(
    *,
    registry: dict[str, BaseTool],
    excluded: set[str],
    runtime: ToolRuntimeConfig,
    llm: Any = None,
    store: Any = None,
    compile_kwargs: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Capture the kwargs _build_spawn_graph hands to create_agent for this config.

    Store, checkpointer and agent builder are stubbed as the boundaries; the
    scoping under test is the real production code between them.
    """
    llm = llm or _FakeLLM()
    captured: dict[str, Any] = {}

    def _fake_create_agent(**kwargs: Any) -> Any:
        captured.update(kwargs)

        def _compile(**kwargs_for_compile: Any) -> Any:
            if compile_kwargs is not None:
                compile_kwargs.update(kwargs_for_compile)
            return MagicMock()

        return SimpleNamespace(compile=_compile)

    with (
        patch(
            "app.agents.core.subagents.spawn_agent.get_catalog_store",
            new=AsyncMock(return_value=store),
        ),
        patch(
            "app.agents.core.subagents.spawn_agent.get_checkpointer_manager",
            new=AsyncMock(return_value=SimpleNamespace(get_checkpointer=MagicMock)),
        ),
        patch("app.agents.core.subagents.spawn_agent.create_agent", new=_fake_create_agent),
    ):
        await _build_spawn_graph(
            llm=cast("LanguageModelLike", llm),
            registry=registry,
            excluded_tool_names=excluded,
            tool_space="provider_space",
            runtime=runtime,
            middleware_factory=list,
        )
    return captured


@pytest.mark.asyncio
async def test_spawn_graph_scopes_the_registry_to_what_the_parent_allows():
    # A spawn must not be able to spawn again, so the excluded set is applied
    # before create_agent ever sees the registry. finish_task is added back:
    # a one-shot agent with no way to declare itself done never terminates.
    captured = await _spawn_graph_agent_kwargs(
        registry={
            "vfs_read": vfs_read,
            "normal_tool": normal_tool,
            "spawn_subagent": spawn_subagent,
        },
        excluded={"spawn_subagent"},
        runtime=ToolRuntimeConfig(initial_tool_names=["vfs_read"], enable_retrieve_tools=True),
    )

    bindable = set(captured["tool_registry"])
    assert "spawn_subagent" not in bindable
    assert {"vfs_read", "normal_tool", FINISH_TASK_NAME} <= bindable
    assert captured["tools_config"].retrieve_tools_coroutine is not None


@pytest.mark.asyncio
async def test_a_tool_registered_after_the_spawn_graph_was_built_can_still_be_called():
    """An integration activated later registers its tools; the next spawn inherits them on the same graph."""
    registry: dict[str, BaseTool] = {"vfs_read": vfs_read}
    captured = await _spawn_graph_agent_kwargs(
        registry=registry,
        excluded={"spawn_subagent"},
        runtime=ToolRuntimeConfig(initial_tool_names=["vfs_read"], enable_retrieve_tools=True),
    )

    registry["normal_tool"] = normal_tool
    registry["spawn_subagent"] = spawn_subagent

    tools = captured["tool_registry"]
    assert tools["normal_tool"] is normal_tool
    assert set(tools) == {"vfs_read", "normal_tool", FINISH_TASK_NAME}
    assert len(tools) == 3
    assert "spawn_subagent" not in tools
    with pytest.raises(KeyError, match="spawn_subagent"):
        tools["spawn_subagent"]


@pytest.mark.asyncio
async def test_spawn_graph_disables_retrieve_when_the_parent_did():
    captured = await _spawn_graph_agent_kwargs(
        registry={"vfs_read": vfs_read},
        excluded={"spawn_subagent"},
        runtime=ToolRuntimeConfig(initial_tool_names=["vfs_read"], enable_retrieve_tools=False),
    )

    assert captured["tools_config"].disable_retrieve_tools is True
    assert captured["tools_config"].retrieve_tools_coroutine is None


@pytest.mark.asyncio
async def test_spawn_graph_compiles_against_the_catalog_store():
    store = MagicMock()
    compiled: dict[str, Any] = {}

    await _spawn_graph_agent_kwargs(
        registry={"vfs_read": vfs_read},
        excluded=set(),
        runtime=ToolRuntimeConfig(initial_tool_names=["vfs_read"], enable_retrieve_tools=False),
        store=store,
        compile_kwargs=compiled,
    )

    assert compiled["store"] is store


@pytest.mark.asyncio
async def test_spawn_graph_wires_identity_middleware_and_hooks_into_create_agent():
    """The spawn's identity and guardrails ride on these exact kwargs: the agent name keys threads/logs, the middleware list is what gives a spawn the HIL gate, and the pre-model chain drains the spawn's own subagent mailbox (so the executor can steer it) but carries no todo hook."""
    llm = _FakeLLM()
    captured = await _spawn_graph_agent_kwargs(
        registry={"vfs_read": vfs_read},
        excluded=set(),
        runtime=ToolRuntimeConfig(initial_tool_names=["vfs_read"], enable_retrieve_tools=False),
        llm=llm,
    )

    assert captured["llm"] is llm
    assert set(captured) == {"llm", "tool_registry", "agent_config", "hooks_config", "tools_config"}
    assert captured["agent_config"].agent_name == SPAWN_AGENT_NAME
    # middleware_factory=list → the factory call must appear verbatim.
    assert captured["agent_config"].middleware == []
    assert list(captured["hooks_config"].pre_model_hooks) == list(
        worker_pre_model_hooks(drains_subagent_inbox=True)
    )


@pytest.mark.regression
@pytest.mark.asyncio
async def test_an_executor_spawn_can_run_the_integration_tools_retrieve_hands_it():
    """Regression: retrieve_tools told a desk's subagents to run Gmail via execute, which they lacked."""
    captured = await _spawn_graph_agent_kwargs(
        registry={"vfs_read": vfs_read, "normal_tool": normal_tool},
        excluded=set(),
        runtime=build_executor_child_tool_runtime_config(),
    )

    bound = captured["tools_config"].initial_tool_ids
    assert EXECUTE_TOOL_NAME in bound
    assert "get_tool_schema" in bound


@pytest.mark.regression
@pytest.mark.asyncio
async def test_an_executor_spawn_can_activate_the_integration_its_task_needs():
    """Regression: a spawn made before the executor activated Gmail could not activate it."""
    captured = await _spawn_graph_agent_kwargs(
        registry={
            "vfs_read": vfs_read,
            "normal_tool": normal_tool,
            ACTIVATE_INTEGRATION_TOOL_NAME: activate_integration,
        },
        excluded=set(agents_constants.EXECUTOR_SPAWN_EXCLUDED_TOOLS),
        runtime=build_executor_child_tool_runtime_config(),
    )

    # In the spawn's own registry (exclusions are applied there) and bound from its first step.
    assert captured["tool_registry"][ACTIVATE_INTEGRATION_TOOL_NAME] is activate_integration
    assert ACTIVATE_INTEGRATION_TOOL_NAME in captured["tools_config"].initial_tool_ids


@pytest.mark.asyncio
async def test_spawned_retrieve_cannot_bind_back_an_excluded_tool():
    # The scoped registry travels on as retrieve_tools' bindable set, so a tool
    # the parent excluded cannot be pulled back in at retrieval time.
    captured = await _spawn_graph_agent_kwargs(
        registry={"vfs_read": vfs_read, "normal_tool": normal_tool, "handoff": handoff},
        excluded={"handoff"},
        runtime=build_executor_child_tool_runtime_config(),
    )

    with patch(
        "app.agents.tools.core.retrieval.get_tool_registry",
        new=AsyncMock(return_value=_RetrieveRegistry(["normal_tool", "vfs_read", "handoff"])),
    ):
        result = await captured["tools_config"].retrieve_tools_coroutine(
            store=MagicMock(),
            config={"configurable": {"user_id": "u1"}},
            exact_tool_names=["subagent:gmail", "handoff", "normal_tool"],
        )

    assert "subagent:gmail" not in result["tools_to_bind"]
    assert "handoff" not in result["tools_to_bind"]
    assert "normal_tool" in result["tools_to_bind"]
    # Refusing is only half of it: the response has to tell the subagent to STOP
    # asking and hand the work back, or it retries the same bind until it runs
    # out of steps. This sentence is the entire instruction.
    assert (
        "main executor, not this subagent. Do not retry binding them; finish "
        "your task here and let the executor handle them."
    ) in " ".join(
        result["response"] if isinstance(result["response"], list) else [result["response"]]
    )


@pytest.mark.asyncio
async def test_retrieval_exact_mode_excludes_subagents_when_disabled():
    retrieve_tools = get_retrieve_tools_function(
        tool_space="provider_space", include_subagents=False
    )
    registry = _RetrieveRegistry(["normal_tool", "vfs_read", "handoff"])
    with patch(
        "app.agents.tools.core.retrieval.get_tool_registry",
        new=AsyncMock(return_value=registry),
    ):
        result = await retrieve_tools(
            store=MagicMock(),
            config={"configurable": {"user_id": "u1"}},
            exact_tool_names=["subagent:gmail", "normal_tool", "handoff"],
        )

    assert "subagent:gmail" not in result["tools_to_bind"]
    assert "normal_tool" in result["tools_to_bind"]
    assert "handoff" in result["tools_to_bind"]


@pytest.mark.asyncio
async def test_retrieval_query_mode_excludes_subagent_results_inside_spawned_agent():
    retrieve_tools = get_retrieve_tools_function(
        tool_space="provider_space", include_subagents=False
    )
    registry = _RetrieveRegistry(["normal_tool", "vfs_read", "web_search", "fetch_webpages"])
    store = _FakeStore(
        {
            ("provider_space",): [
                SimpleNamespace(
                    key="normal_tool",
                    score=0.9,
                    namespace=("provider_space",),
                    value={},
                ),
                SimpleNamespace(
                    key="subagent:gmail",
                    score=0.8,
                    namespace=("provider_space",),
                    value={},
                ),
            ],
            ("general",): [
                SimpleNamespace(key="fetch_webpages", score=0.7, namespace=("general",), value={}),
                SimpleNamespace(
                    key="random_general_tool",
                    score=0.6,
                    namespace=("general",),
                    value={},
                ),
            ],
            ("subagents",): [
                SimpleNamespace(
                    key="gmail",
                    score=1.0,
                    namespace=("subagents",),
                    value={"name": "Gmail"},
                )
            ],
        }
    )

    with (
        patch(
            "app.agents.tools.core.retrieval.get_tool_registry",
            new=AsyncMock(return_value=registry),
        ),
        patch(
            "app.agents.tools.core.retrieval.get_user_available_tool_namespaces",
            new=AsyncMock(
                return_value=UserToolNamespaces(
                    namespaces={"provider_space", "general", "subagents"}
                )
            ),
        ),
    ):
        result = await retrieve_tools(
            store=store,
            config={"configurable": {"user_id": "u1"}},
            query="find tools",
            exact_tool_names=[],
        )

    # No subagent tools in spawned-agent retrieve flow.
    assert all(not item.startswith("subagent:") for item in result["response"])
    # General namespace is filtered to webpage tools only when tool_space != general.
    assert "fetch_webpages" in result["response"]
    assert "random_general_tool" not in result["response"]
    # subagents namespace should not even be queried in include_subagents=False mode.
    searched_namespaces = {ns for ns, _q, _l in store.calls}
    assert ("subagents",) not in searched_namespaces


@pytest.mark.asyncio
async def test_retrieval_query_mode_hides_non_mcp_subagents_and_filters_non_activated_delegated():
    retrieve_tools = get_retrieve_tools_function(tool_space="general", include_subagents=True)
    registry = _RetrieveRegistry(["normal_tool", "delegated_tool"])
    store = _FakeStore(
        {
            ("general",): [
                SimpleNamespace(key="normal_tool", score=0.8, namespace=("general",), value={}),
                SimpleNamespace(key="delegated_tool", score=0.9, namespace=("general",), value={}),
            ],
            ("subagents",): [
                SimpleNamespace(
                    key="gmail",
                    score=1.0,
                    namespace=("subagents",),
                    value={"name": "Gmail", "source": "provider"},
                )
            ],
        }
    )

    with (
        patch(
            "app.agents.tools.core.retrieval.get_tool_registry",
            new=AsyncMock(return_value=registry),
        ),
        patch(
            "app.agents.tools.core.retrieval._get_user_context",
            # _get_user_context returns (user_namespaces, connected_integrations).
            new=AsyncMock(return_value=({"general"}, {})),
        ),
        patch(
            "app.agents.tools.core.retrieval.search_public_integrations",
            new=AsyncMock(return_value=[]),
        ),
    ):
        result = await retrieve_tools(
            store=store,
            config={"configurable": {"user_id": "u1"}},
            query="anything",
            exact_tool_names=[],
        )

    # delegated direct tools are filtered in include_subagents=True mode
    assert "delegated_tool" not in result["response"]
    assert "normal_tool" in result["response"]
    # the subagents namespace IS searched (MCP pointers live there), but this
    # provider doc's source is neither "custom" nor "mcp", so nothing surfaces
    searched_namespaces = {ns for ns, _q, _l in store.calls}
    assert ("subagents",) in searched_namespaces
    assert all(not item.startswith("subagent:") for item in result["response"])


@pytest.mark.asyncio
@pytest.mark.integration
async def test_create_agent_filters_subagent_from_direct_binding():
    fake_llm = _FakeLLM()
    builder = create_agent(
        llm=cast("LanguageModelLike", fake_llm),
        tool_registry={"normal_tool": normal_tool},
        tools_config=ToolRetrievalConfig(
            retrieve_tools_function=_dummy_retrieve_tools,
            retrieve_tools_coroutine=_dummy_retrieve_tools_async,
        ),
        agent_config=AgentConfig(middleware=[]),
    )
    graph = builder.compile()

    await graph.ainvoke(
        {
            "messages": [HumanMessage(content="run")],
            "selected_tool_ids": [],
        }
    )

    # Binding occurs and only directly-bindable tools are retained.
    assert fake_llm.bind_calls
    assert any("normal_tool" in call for call in fake_llm.bind_calls[1:])
    assert all("subagent:gmail" not in call for call in fake_llm.bind_calls)


@pytest.mark.asyncio
async def test_tool_registry_core_contains_vfs_read():
    registry = ToolRegistry()
    registry.setup()
    names = registry.get_tool_names()
    # VFS tools were replaced by E2B sandbox coding tools (read, bash, write, edit).
    assert "read" in names


@pytest.mark.asyncio
async def test_base_subagent_wiring_uses_shared_tool_runtime_helpers():
    provider_tool = normal_tool
    full_tools = {
        "normal_tool": normal_tool,
        "vfs_read": vfs_read,
        "search_memory": normal_tool,
    }
    dummy_registry = _DummyRegistry([provider_tool], full_tools)

    captured_kwargs: dict[str, Any] = {}

    def _fake_create_agent(**kwargs: Any):
        captured_kwargs.update(kwargs)
        return _DummyBuilder(kwargs)

    with (
        patch(
            "app.agents.core.subagents.base_subagent.get_catalog_store",
            new=AsyncMock(return_value=MagicMock()),
        ),
        patch(
            "app.agents.core.subagents.base_subagent.get_tool_registry",
            new=AsyncMock(return_value=dummy_registry),
        ),
        patch(
            "app.agents.core.subagents.base_subagent.create_agent",
            new=_fake_create_agent,
        ),
        patch(
            "app.agents.core.subagents.base_subagent.get_checkpointer_manager",
            new=AsyncMock(return_value=SimpleNamespace(get_checkpointer=object)),
        ),
    ):
        await SubAgentFactory.create_provider_subagent(
            provider="provider",
            name="provider_agent",
            # A real chat LLM always carries a context-window profile
            # (init_*_llm pin it); fractional-token middleware requires it.
            llm=BindableToolsFakeModel(responses=[], profile={"max_input_tokens": 1_000_000}),
            config=SubAgentToolConfig(
                tool_space="provider_space",
                use_direct_tools=True,
                disable_retrieve_tools=True,
            ),
        )

    assert captured_kwargs["tools_config"].disable_retrieve_tools is True
    assert captured_kwargs["tools_config"].retrieve_tools_coroutine is None
    assert "read" in captured_kwargs["tools_config"].initial_tool_ids
    assert "normal_tool" in captured_kwargs["tools_config"].initial_tool_ids
    # Hooking the memory extractor here would re-extract a thread comms already ingested, billing every pass.
    assert captured_kwargs["hooks_config"].end_graph_hooks == []


@pytest.mark.asyncio
async def test_base_subagent_hands_create_agent_the_exact_agent_config():
    # create_agent receives **common_kwargs, so a renamed key silently drops the wiring instead of erroring.
    captured_kwargs, mw = await _run_provider_subagent_factory(
        use_direct_tools=False,
        disable_retrieve_tools=False,
    )

    assert set(captured_kwargs) == {
        "llm",
        "tool_registry",
        "agent_config",
        "hooks_config",
        "tools_config",
    }
    assert captured_kwargs["tool_registry"]["normal_tool"] is normal_tool
    agent_config = captured_kwargs["agent_config"]
    assert isinstance(agent_config, AgentConfig)
    assert agent_config.agent_name == "provider_agent"
    assert agent_config.middleware == [mw]


@pytest.mark.asyncio
async def test_provider_subagent_defaults_tool_space_to_general():
    """tool_space defaults to "general" (the literal string), and it must actually reach the scoping middleware."""
    provider_tool = normal_tool
    full_tools = {"normal_tool": normal_tool, "vfs_read": vfs_read, "search_memory": normal_tool}
    dummy_registry = _DummyRegistry([provider_tool], full_tools)

    def _fake_create_agent(**kwargs: Any):
        return _DummyBuilder(kwargs)

    captured_middleware_kwargs: dict[str, Any] = {}

    def _fake_create_subagent_middleware(**kwargs: Any):
        captured_middleware_kwargs.update(kwargs)
        return []

    with (
        patch(
            "app.agents.core.subagents.base_subagent.get_catalog_store",
            new=AsyncMock(return_value=MagicMock()),
        ),
        patch(
            "app.agents.core.subagents.base_subagent.get_tool_registry",
            new=AsyncMock(return_value=dummy_registry),
        ),
        patch(
            "app.agents.core.subagents.base_subagent.create_agent",
            new=_fake_create_agent,
        ),
        patch(
            "app.agents.core.subagents.base_subagent.create_subagent_middleware",
            new=_fake_create_subagent_middleware,
        ),
        patch(
            "app.agents.core.subagents.base_subagent.get_checkpointer_manager",
            new=AsyncMock(return_value=SimpleNamespace(get_checkpointer=object)),
        ),
    ):
        await SubAgentFactory.create_provider_subagent(
            provider="provider",
            name="provider_agent",
            llm=BindableToolsFakeModel(responses=[], profile={"max_input_tokens": 1_000_000}),
            # tool_space intentionally omitted — must default to "general".
        )

    assert captured_middleware_kwargs["subagent"].tool_space == "general"


@pytest.mark.asyncio
async def test_base_subagent_dynamic_mode_wires_retrieve_and_auto_bind():
    captured_kwargs, mw = await _run_provider_subagent_factory(
        use_direct_tools=False,
        disable_retrieve_tools=False,
        auto_bind_tools=["normal_tool", "missing_tool"],
    )

    assert captured_kwargs["tools_config"].retrieve_tools_coroutine is not None
    assert captured_kwargs["tools_config"].disable_retrieve_tools is False
    assert "search_memory" in captured_kwargs["tools_config"].initial_tool_ids
    assert "read" in captured_kwargs["tools_config"].initial_tool_ids
    assert "normal_tool" in captured_kwargs["tools_config"].initial_tool_ids
    assert "missing_tool" not in captured_kwargs["tools_config"].initial_tool_ids


@pytest.mark.asyncio
async def test_base_subagent_direct_mode_propagates_child_direct_runtime():
    captured_kwargs, mw = await _run_provider_subagent_factory(
        use_direct_tools=True,
        disable_retrieve_tools=True,
    )

    assert captured_kwargs["tools_config"].disable_retrieve_tools is True
    assert captured_kwargs["tools_config"].retrieve_tools_coroutine is None
    assert "read" in captured_kwargs["tools_config"].initial_tool_ids
    assert "normal_tool" in captured_kwargs["tools_config"].initial_tool_ids


# ---------------------------------------------------------------------------
# create_provider_subagent wiring pins
# ---------------------------------------------------------------------------


async def _run_factory_recording_wiring(*, config: SubAgentToolConfig) -> dict[str, Any]:
    """Run the factory with every collaborator recorded.

    Returns a dict with: create_agent kwargs (agent_kwargs), the middleware
    factory kwargs (middleware_kwargs), the todo-tool factory call
    (todo_calls), and the worker_pre_model_hooks stand-in (worker).
    """
    full_tools = {"normal_tool": normal_tool, "vfs_read": vfs_read}
    dummy_registry = _DummyRegistry([normal_tool], full_tools)

    captured: dict[str, Any] = {
        "agent_kwargs": {},
        "middleware_kwargs": {},
        "todo_calls": {},
    }

    def _fake_create_agent(**kwargs: Any):
        captured["agent_kwargs"].update(kwargs)
        return _DummyBuilder(kwargs)

    def _fake_middleware(**kwargs: Any):
        captured["middleware_kwargs"].update(kwargs)
        return []

    pre_model_hooks_sentinel = object()

    def _fake_todo_tools(**kwargs: Any) -> list[BaseTool]:
        captured["todo_calls"]["tools"] = kwargs
        return []

    worker = MagicMock(return_value=pre_model_hooks_sentinel)

    with (
        patch(
            "app.agents.core.subagents.base_subagent.get_catalog_store",
            new=AsyncMock(return_value=MagicMock()),
        ),
        patch(
            "app.agents.core.subagents.base_subagent.get_tool_registry",
            new=AsyncMock(return_value=dummy_registry),
        ),
        patch("app.agents.core.subagents.base_subagent.create_agent", new=_fake_create_agent),
        patch(
            "app.agents.core.subagents.base_subagent.create_subagent_middleware",
            new=_fake_middleware,
        ),
        patch(
            "app.agents.core.subagents.base_subagent.get_checkpointer_manager",
            new=AsyncMock(return_value=SimpleNamespace(get_checkpointer=object)),
        ),
        patch(
            "app.agents.core.subagents.base_subagent.create_todo_tools",
            new=_fake_todo_tools,
        ),
        patch(
            "app.agents.core.subagents.base_subagent.worker_pre_model_hooks",
            new=worker,
        ),
    ):
        await SubAgentFactory.create_provider_subagent(
            provider="provider",
            name="provider_agent",
            llm=BindableToolsFakeModel(responses=[], profile={"max_input_tokens": 1_000_000}),
            config=config,
        )

    captured["worker"] = worker
    return captured


@pytest.mark.asyncio
async def test_the_todo_factory_receives_the_provider_identity_exactly():
    """source/source_label key the todo tools' progress events; a dropped kwarg falls back to a generic label."""
    captured = await _run_factory_recording_wiring(config=SubAgentToolConfig(source_label="Gmail"))

    assert captured["todo_calls"]["tools"] == {"source": "provider", "source_label": "Gmail"}


@pytest.mark.asyncio
async def test_the_worker_chain_reaches_hooks_config_unaltered():
    """Anything but the shared chain itself would un-hook or reorder the subagent's pre-model pass."""
    captured = await _run_factory_recording_wiring(config=SubAgentToolConfig())

    worker = captured["worker"]
    assert worker.call_count == 1
    assert captured["agent_kwargs"]["hooks_config"].pre_model_hooks is worker.return_value


@pytest.mark.asyncio
async def test_missing_declared_tools_warn_under_their_exact_declaration_kind():
    """The declaration label is how an operator tells an auto_bind gap from an extra_initial gap."""
    with patch("app.agents.core.subagents.base_subagent.log") as log:
        await _run_factory_recording_wiring(
            config=SubAgentToolConfig(
                tool_space="provider_space",
                auto_bind_tools=["normal_tool", "missing_auto"],
                extra_initial_tools=["missing_extra"],
            )
        )

    warnings = log.warning.call_args_list
    auto_bind = [c for c in warnings if c.kwargs.get("declaration") == "auto_bind"]
    extra_initial = [c for c in warnings if c.kwargs.get("declaration") == "extra_initial"]
    assert auto_bind and auto_bind[0].kwargs["missing_tools"] == ["missing_auto"]
    assert auto_bind[0].kwargs["provider"] == "provider"
    assert extra_initial and extra_initial[0].kwargs["missing_tools"] == ["missing_extra"]
    assert extra_initial[0].kwargs["provider"] == "provider"


@pytest.mark.asyncio
async def test_a_provider_subagent_drains_its_own_mailbox_not_the_executors():
    captured = await _run_factory_recording_wiring(config=SubAgentToolConfig())

    assert captured["worker"].call_args.kwargs == {"drains_subagent_inbox": True}


def _scoped_provider_tools() -> tuple[dict[str, BaseTool], list[str]]:
    return build_scoped_tool_dict(
        tool_registry=cast(
            ToolRegistry, _DummyRegistry([normal_tool], {"normal_tool": normal_tool})
        ),
        tool_space="provider_space",
        include_finish_task=True,
    )


def test_a_scoped_subagent_binds_its_space_the_proxy_and_finish_task():
    scoped, initial_ids = _scoped_provider_tools()

    assert initial_ids == ["normal_tool", "execute", "get_tool_schema", FINISH_TASK_NAME]
    assert {name: tool.name for name, tool in scoped.items() if name in initial_ids} == {
        name: name for name in initial_ids
    }


def test_a_scoped_subagent_can_read_and_save_only_its_own_integrations_instructions():
    """The read hands over the revision a save builds on; the global-scope writer stays executor-only."""
    scoped, _ = _scoped_provider_tools()

    assert scoped["get_user_instructions"] is get_user_instructions
    assert scoped["update_integration_instructions"] is update_integration_instructions
    assert "update_user_instructions" not in scoped


@pytest.mark.asyncio
async def test_a_subagents_execute_proxy_is_confined_to_its_own_tool_dict():
    """A Gmail subagent's execute must refuse Slack's tools; the proxy sees exactly this dict."""
    scoped, _ = _scoped_provider_tools()
    dispatch = AsyncMock(
        return_value=ToolExecutionResult(ok=True, resolved_name="GMAIL_FETCH_EMAILS", output="done")
    )

    with patch("app.agents.tools.execute.execute_tool.dispatch_tool", dispatch):
        await scoped["execute"].ainvoke(
            make_tool_call(
                "execute", {"task_description": "Run it", "tool_name": "normal_tool", "data": {}}
            ),
            config={"configurable": {}},
        )

    assert last_await(dispatch).kwargs["space"].tool_names == set(scoped)


@pytest.mark.asyncio
async def test_a_subagents_bash_carries_the_same_confinement_into_code_mode():
    scoped, _ = _scoped_provider_tools()
    run_bash = AsyncMock(return_value=_BashResult("ok"))

    with patch("app.agents.tools.coding.bash_tool._run_bash", run_bash):
        await scoped["bash"].ainvoke({"command": "ls"}, config={"configurable": {}})

    assert last_await(run_bash).kwargs["scoped_tools"] is scoped


@pytest.mark.asyncio
async def test_a_failed_bash_run_hands_its_exit_code_to_the_tool_message() -> None:
    scoped, _ = _scoped_provider_tools()
    run_bash = AsyncMock(return_value=_BashResult("exit_code: 3", exit_code=3, failed=True))

    with patch("app.agents.tools.coding.bash_tool._run_bash", run_bash):
        message = await scoped["bash"].ainvoke(
            {"type": "tool_call", "name": "bash", "args": {"command": "false"}, "id": "c1"},
            config={"configurable": {}},
        )

    assert message.content == "exit_code: 3"
    assert message.artifact == ToolRunOutcome(exit_code=3, failed=True)


# ---------------------------------------------------------------------------
# _render_discovery_response — what a discovery search tells the model it may do
# ---------------------------------------------------------------------------


class _DiscoveryRegistry:
    """Registry double shaped like the two methods the renderer actually calls."""

    def __init__(self, categories: dict[str, str], destructive: set[str] | None = None):
        self._categories = categories
        self._destructive = destructive or set()

    def get_category_of_tool(self, tool_name: str) -> str:
        return self._categories.get(tool_name, "unknown")

    def get_tool_meta(self, tool_name: str):
        if tool_name not in self._categories:
            return None
        return SimpleNamespace(tool=SimpleNamespace(name=tool_name))

    async def guard(self, tool_name: str, tool: object) -> HilGuardSource | None:
        """Read a tool as the gate would: the destructive ones are guarded by their registry flag."""
        meta = self.get_tool_meta(tool_name)
        reads_its_tool = meta is not None and tool == meta.tool
        return (
            HilGuardSource.REGISTRY if reads_its_tool and tool_name in self._destructive else None
        )


@dataclass
class _DiscoveryOptions:
    """Knobs for rendering a discovery response in tests."""

    categories: dict[str, str] | None = None
    destructive: set[str] | None = None
    connected: dict[str, str | None] | None = None
    total_candidates: int = 5
    limit: int = 10


async def _render_text(
    final_tools: list[str],
    *,
    options: _DiscoveryOptions | None = None,
    query: str | None = None,
) -> str:
    """Return the raw string the model receives, formatting and all."""
    opts = options or _DiscoveryOptions()
    registry = _DiscoveryRegistry(opts.categories or {}, opts.destructive)
    with patch("app.agents.tools.core.retrieval.tool_guard", new=registry.guard):
        return await _render_discovery_response(
            _RankedHits(final_tools, opts.total_candidates, opts.limit),
            cast(ToolRegistry, registry),
            opts.connected or {},
            query,
            (),
            False,
        )


async def _render(
    final_tools: list[str],
    *,
    options: _DiscoveryOptions | None = None,
    query: str | None = None,
) -> dict[str, Any]:
    return json.loads(await _render_text(final_tools, options=options, query=query))


class TestSplitSubagentEntry:
    def test_an_id_with_a_display_name(self) -> None:
        assert _split_prefixed_entry("subagent:gmail (Gmail)", "subagent:") == ("gmail", "Gmail")

    def test_a_bare_id_has_no_name(self) -> None:
        assert _split_prefixed_entry("subagent:gmail", "subagent:") == ("gmail", None)

    def test_a_name_containing_a_bracket_keeps_its_tail(self) -> None:
        assert _split_prefixed_entry("subagent:x (A (B))", "subagent:") == ("x", "A (B)")

    def test_an_unclosed_bracket_is_not_treated_as_a_name(self) -> None:
        """An opening bracket alone would otherwise split a malformed id and hand back a truncated name."""
        assert _split_prefixed_entry("subagent:foo (bar", "subagent:") == ("foo (bar", None)

    def test_an_integration_entry_splits_on_its_own_prefix(self) -> None:
        assert _split_prefixed_entry("integration:notion (Notion)", "integration:") == (
            "notion",
            "Notion",
        )


class TestDiscoveryResponseIsIndentedJson:
    """The model receives the raw STRING, so its indentation is part of what discovery delivers."""

    async def test_the_model_receives_indented_json_not_one_compact_line(self) -> None:
        text = await _render_text(
            ["send_email"], options=_DiscoveryOptions(categories={"send_email": "gmail"})
        )
        assert len(text.splitlines()) > 1

    async def test_nesting_is_indented_by_two_spaces(self) -> None:
        text = await _render_text(
            ["send_email"], options=_DiscoveryOptions(categories={"send_email": "gmail"})
        )
        indents = {len(ln) - len(ln.lstrip(" ")) for ln in text.splitlines() if ln.startswith(" ")}
        assert indents, "nothing is indented — the payload came out compact"
        assert min(indents) == 2


class TestDiscoveryHasNoProviderSubagentSurface:
    """Discovery returns real tools plus two pointer kinds for activate_integration: mcp_integration: (per-user MCP integrations) and integration: (not-yet-connected integrations).

    Provider and built-in integrations surface as tools, never as pointers.
    """

    async def test_buckets_exist_for_mcp_and_new_integrations(self) -> None:
        payload = await _render(
            ["web_search_tool"],
            options=_DiscoveryOptions(categories={"web_search_tool": "search"}),
        )

        assert payload["mcp_integrations"] == []
        assert payload["new_integrations"] == []
        assert "mcp_subagents" not in payload
        assert "subagents_builtin" not in payload
        assert "subagents_connected" not in payload
        assert "subagents_needing_connection" not in payload
        assert "handoff" not in payload["next"]

    async def test_mcp_entries_land_in_the_mcp_bucket(self) -> None:
        payload = await _render(["mcp_integration:my-mcp (My MCP)"])

        assert payload["mcp_integrations"] == [{"id": "my-mcp", "name": "My MCP"}]
        assert [t["name"] for t in payload["tools_to_bind"]] == []
        assert "activate_integration" in payload["next"]
        assert "handoff" not in payload["next"]

    async def test_integration_entries_land_in_the_new_bucket(self) -> None:
        payload = await _render(["integration:linear (Linear)"])

        assert payload["new_integrations"] == [{"id": "linear", "name": "Linear"}]
        assert "activate_integration" in payload["next"]


class TestDiscoveryToolEntries:
    async def test_a_connected_integration_tool_is_sourced_by_its_display_name(self) -> None:
        payload = await _render(
            ["GMAIL_SEND"],
            options=_DiscoveryOptions(
                categories={"GMAIL_SEND": "gmail"},
                connected={"gmail": "me@example.com"},
            ),
        )

        assert payload["tools_to_bind"] == [{"name": "GMAIL_SEND", "source": "me@example.com"}]

    async def test_a_connected_integration_with_no_display_name_falls_back_to_the_category(
        self,
    ) -> None:
        payload = await _render(
            ["GMAIL_SEND"],
            options=_DiscoveryOptions(
                categories={"GMAIL_SEND": "gmail"}, connected={"gmail": None}
            ),
        )

        assert payload["tools_to_bind"] == [{"name": "GMAIL_SEND", "source": "gmail"}]

    async def test_a_first_party_tool_is_sourced_to_gaia(self) -> None:
        payload = await _render(
            ["web_search_tool"], options=_DiscoveryOptions(categories={"web_search_tool": "search"})
        )

        assert payload["tools_to_bind"] == [{"name": "web_search_tool", "source": "gaia"}]

    async def test_a_destructive_tool_is_flagged_for_approval(self) -> None:
        payload = await _render(
            ["GMAIL_SEND"],
            options=_DiscoveryOptions(
                categories={"GMAIL_SEND": "gmail"}, destructive={"GMAIL_SEND"}
            ),
        )

        assert payload["tools_to_bind"][0]["needs_approval"] is True

    async def test_a_safe_tool_carries_no_approval_flag(self) -> None:
        """The key's presence is the signal; an explicit False would read as approval being required."""
        payload = await _render(
            ["web_search_tool"], options=_DiscoveryOptions(categories={"web_search_tool": "search"})
        )

        assert "needs_approval" not in payload["tools_to_bind"][0]


class TestDiscoveryZeroMatchSignal:
    """A search that matched nothing must say so: reporting it as a find is what sent the model re-querying the same dead index."""

    async def test_a_zero_match_search_says_so(self) -> None:
        payload = await _render([], options=_DiscoveryOptions(total_candidates=0))

        assert payload["search_matched_nothing"] is True
        assert "matched NOTHING" in payload["next"]
        assert "Never repeat the same query" in payload["next"]

    async def test_a_search_with_hits_carries_no_zero_match_flag(self) -> None:
        payload = await _render(
            ["web_search_tool"],
            options=_DiscoveryOptions(categories={"web_search_tool": "search"}, total_candidates=1),
        )

        assert "search_matched_nothing" not in payload
        assert "handoff" not in payload["next"]

    async def test_the_two_next_instructions_are_different(self) -> None:
        empty = (await _render([], options=_DiscoveryOptions(total_candidates=0)))["next"]
        hits = (await _render(["x"], options=_DiscoveryOptions(total_candidates=1)))["next"]

        assert empty != hits

    async def test_the_zero_match_instruction_survives_verbatim(self) -> None:
        """A contract with the model: each clause closes a loop a dead search sent it into."""
        assert (await _render([], options=_DiscoveryOptions(total_candidates=0)))["next"] == (
            "The search matched NOTHING. Retry ONCE with a broader query "
            "naming the action ('send email', not a product name). If you "
            "already know the exact tool name, skip search and call "
            "retrieve_tools(exact_tool_names=[...]). Otherwise tell the "
            "user the capability is unavailable. Never repeat the same query."
        )

    async def test_the_found_instruction_survives_verbatim(self) -> None:
        """Two of these clauses exist because the model got them wrong: calling an integration tool by name instead of via execute, and treating an integration as something to hand work off to."""
        assert (await _render(["x"], options=_DiscoveryOptions(total_candidates=1)))["next"] == (
            "Load with retrieve_tools(exact_tool_names=[...]): internal tools bind "
            "and are called by name, integration tools (ALLCAPS) return schemas to "
            "run via execute and are never bound. Act on integrations yourself."
        )


class TestDiscoveryTruncationAndQuery:
    async def test_more_candidates_than_the_limit_reports_the_shortfall(self) -> None:
        payload = await _render(
            ["a", "b"],
            options=_DiscoveryOptions(categories={"a": "s", "b": "s"}, total_candidates=9, limit=2),
        )

        assert payload["truncated"] == {"shown": 2, "total": 9}

    async def test_a_full_result_set_is_not_marked_truncated(self) -> None:
        payload = await _render(
            ["a"], options=_DiscoveryOptions(categories={"a": "s"}, total_candidates=2, limit=2)
        )

        assert "truncated" not in payload

    async def test_the_query_is_echoed_back_when_there_was_one(self) -> None:
        assert (
            await _render(
                ["a"], options=_DiscoveryOptions(categories={"a": "s"}), query="send email"
            )
        )["query"] == "send email"

    async def test_an_exact_name_lookup_echoes_no_query(self) -> None:
        assert "query" not in await _render(["a"], options=_DiscoveryOptions(categories={"a": "s"}))


# ---------------------------------------------------------------------------
# The bind response — what exact_tool_names tells the model it just got
# ---------------------------------------------------------------------------


async def _bind(names: list[str], registry_tools: list[str]):
    retrieve_tools = get_retrieve_tools_function(tool_space="general", include_subagents=False)
    with patch(
        "app.agents.tools.core.retrieval.get_tool_registry",
        new=AsyncMock(return_value=_RetrieveRegistry(registry_tools)),
    ):
        return await retrieve_tools(
            store=MagicMock(),
            config={"configurable": {"user_id": "u1"}},
            exact_tool_names=names,
        )


@pytest.mark.asyncio
async def test_binding_announces_what_the_model_may_now_call():
    result = await _bind(["normal_tool"], ["normal_tool"])

    assert result["response_text"] == "Bound 1 tools, call them directly:\n  - normal_tool"


@pytest.mark.asyncio
async def test_a_hyphenated_alias_binds_its_canonical_tool():
    """Models routinely emit a hyphenated spelling; dropping this would report the tool as missing."""
    result = await _bind(["normal-tool"], ["normal_tool"])

    assert result["tools_to_bind"] == ["normal_tool"]


@pytest.mark.asyncio
async def test_a_resolved_alias_is_named_back_so_the_model_stops_using_it():
    """Binding silently would leave the model calling the alias every turn, relying on the same rescue."""
    result = await _bind(["normal-tool"], ["normal_tool"])

    assert (
        "Resolved to their canonical names, use these from now on: normal-tool -> normal_tool"
        in result["response_text"]
    )


@pytest.mark.asyncio
async def test_a_name_that_needed_no_resolving_is_not_reported_as_renamed():
    result = await _bind(["normal_tool"], ["normal_tool"])

    assert "Resolved to their canonical names" not in result["response_text"]


@pytest.mark.asyncio
async def test_an_unknown_name_is_named_back_with_a_do_not_retry():
    """An empty answer reads the same as "found nothing", so the model retypes the name until it runs out of steps."""
    result = await _bind(["no_such_tool_xyz"], ["normal_tool"])

    assert result["tools_to_bind"] == []
    assert result["response_text"] == (
        "Not found, nothing bound: no_such_tool_xyz. Do not retry these names; "
        "run retrieve_tools(query=...) to find what actually exists."
    )


@pytest.mark.asyncio
async def test_one_bad_name_does_not_poison_the_batch():
    result = await _bind(["normal_tool", "no_such_tool_xyz"], ["normal_tool"])

    assert result["tools_to_bind"] == ["normal_tool"]
    assert "Bound 1 tools" in result["response_text"]
    assert "Not found, nothing bound: no_such_tool_xyz" in result["response_text"]


@pytest.mark.asyncio
async def test_several_unknown_names_are_listed_separately():
    result = await _bind(["nope_one", "nope_two"], ["normal_tool"])

    assert "Not found, nothing bound: nope_one, nope_two." in result["response_text"]


@pytest.mark.asyncio
async def test_several_resolved_aliases_are_listed_separately():
    result = await _bind(["normal-tool", "vfs-read"], ["normal_tool", "vfs_read"])

    assert (
        "use these from now on: normal-tool -> normal_tool, vfs-read -> vfs_read"
        in result["response_text"]
    )


@pytest.mark.asyncio
async def test_a_query_that_matches_nothing_says_so_and_echoes_the_query():
    """Built-ins are always injected, so without this signal an empty index looks like a result set."""
    retrieve_tools = get_retrieve_tools_function(tool_space="general", include_subagents=False)
    with (
        patch(
            "app.agents.tools.core.retrieval.get_tool_registry",
            new=AsyncMock(return_value=_RetrieveRegistry(["normal_tool"])),
        ),
        patch(
            "app.agents.tools.core.retrieval.get_user_available_tool_namespaces",
            new=AsyncMock(return_value=UserToolNamespaces(namespaces={"general"})),
        ),
    ):
        result = await retrieve_tools(
            store=_FakeStore({}),
            config={"configurable": {"user_id": "u1"}},
            query="send a carrier pigeon",
            exact_tool_names=[],
        )

    payload = json.loads(result["response_text"])
    assert payload["search_matched_nothing"] is True
    assert payload["query"] == "send a carrier pigeon"


def _zero_hit_warnings(log) -> list[dict[str, Any]]:
    """Kwargs of the 'namespace has no indexed docs' warnings only.

    Retrieval warns about several unrelated things in one call (an MCP lookup
    that failed, for one), so a bare log.warning.called cannot tell them apart.
    """
    return [
        call.kwargs
        for call in log.warning.call_args_list
        if "tool_space" in call.kwargs and "user_id" in call.kwargs
    ]


async def _query(store, *, tool_space: str = "general"):
    """Drive a query-mode retrieval and capture what it logged."""
    retrieve_tools = get_retrieve_tools_function(tool_space=tool_space, include_subagents=False)
    with (
        patch(
            "app.agents.tools.core.retrieval.get_tool_registry",
            new=AsyncMock(return_value=_RetrieveRegistry(["normal_tool"])),
        ),
        patch(
            "app.agents.tools.core.retrieval.get_user_available_tool_namespaces",
            new=AsyncMock(return_value=UserToolNamespaces(namespaces={"general"})),
        ),
        patch.object(retrieval_module, "log") as log,
    ):
        result = await retrieve_tools(
            store=store,
            config={"configurable": {"user_id": "u1"}},
            query="anything",
            exact_tool_names=[],
        )
    return result, log


@pytest.mark.asyncio
async def test_a_dead_index_warns_operators_even_in_the_general_namespace():
    """Regression: the warning used to skip tool_space == "general", the one namespace every executor searches."""
    _result, log = await _query(_FakeStore({}))

    dead_index = _zero_hit_warnings(log)
    assert dead_index, "a namespace with zero indexed docs reported nothing"
    assert dead_index[0]["tool_space"] == "general"
    assert dead_index[0]["user_id"] == "u1"


@pytest.mark.asyncio
async def test_a_namespace_with_hits_is_not_reported_as_dead():
    """Control: warning unconditionally would satisfy the test above."""
    store = _FakeStore(
        {
            ("general",): [
                SimpleNamespace(key="normal_tool", score=0.9, namespace=("general",), value={})
            ]
        }
    )

    _result, log = await _query(store)

    assert _zero_hit_warnings(log) == []


async def test_a_spawn_graph_is_compiled_with_the_durable_checkpointer() -> None:
    compiled_with: dict[str, Any] = {}

    await _spawn_graph_agent_kwargs(
        registry={"normal_tool": normal_tool},
        excluded=set(),
        runtime=ToolRuntimeConfig(initial_tool_names=[]),
        compile_kwargs=compiled_with,
    )

    assert compiled_with["checkpointer"] is not None


def test_a_spawn_reads_the_registry_once_for_all_its_tools() -> None:
    """Regression: each tool call of a spawn rebuilt the registry once per tool, 46 ms at 1,500 tools."""

    class _Registry(dict[str, BaseTool]):
        lookups = 0

        @override
        def __getitem__(self, name: str) -> BaseTool:
            self.lookups += 1
            return super().__getitem__(name)

    registry = _Registry({"read": normal_tool, "write": normal_tool, FINISH_TASK_NAME: normal_tool})
    tools = _SpawnTools(registry, {"write"})

    pairs = dict(tools.items())

    assert registry.lookups == 0
    assert pairs == {"read": normal_tool, FINISH_TASK_NAME: finish_task}
    assert set(pairs) == set(tools)
