import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from langchain_core.language_models import LanguageModelLike
from langchain_core.tools import BaseTool
from langgraph.checkpoint.memory import InMemorySaver

from app.agents.core.graph_builder.checkpointer_manager import (
    get_checkpointer_manager,
)
from app.agents.core.graph_manager import CompiledAgentGraph
from app.agents.core.nodes import (
    follow_up_actions_node,
    memory_node,
)
from app.agents.core.nodes.pre_model_hooks import (
    comms_pre_model_hooks,
    worker_pre_model_hooks,
)
from app.agents.core.subagents.integration_activation import activate_integration
from app.agents.core.subagents.spawn_agent import get_spawn_graph
from app.agents.llm.client import init_llm
from app.agents.middleware import (
    SubagentStackOptions,
    create_comms_middleware,
    create_executor_middleware,
)
from app.agents.middleware.comms_continuity import CommsContinuityMiddleware
from app.agents.middleware.comms_narrator import CommsNarratorMiddleware
from app.agents.middleware.subagent import SubagentMiddleware
from app.agents.prompts.openui_prompts import get_openui_spec
from app.agents.prompts.tools_by_name import (
    ARTIFACT_TOOL_NAMES,
    BROWSER_ENTRY_TOOL_NAMES,
    DEVICE_TOOL_NAMES,
    TASK_PLAN_TOOL_NAMES,
    TRACKED_TODO_TOOL_NAMES,
)
from app.agents.tools import memory_tools
from app.agents.tools.ask_user_tool import ask_user, asks_user
from app.agents.tools.comms_turn_tools import answered, react, stay_silent, turn_ending
from app.agents.tools.core.registry import DynamicToolDict, ToolRegistry, get_tool_registry
from app.agents.tools.core.retrieval import get_retrieve_tools_function
from app.agents.tools.core.tool_runtime_config import (
    build_executor_child_tool_runtime_config,
)
from app.agents.tools.discovery_tools import search_public_workflows
from app.agents.tools.execute.execute_tool import build_execute_tool
from app.agents.tools.executor_tool import call_executor, cancel_executor
from app.agents.tools.finish_task_tool import finish_task
from app.agents.tools.integration_tool import find_integrations
from app.agents.tools.open_items_tool import answer_open_item
from app.agents.tools.subagent_control_tool import (
    cancel_subagent,
    list_running_subagents,
    message_subagent,
)
from app.agents.tools.todo_tools import create_todo_tools
from app.agents.tools.weather_tool import get_weather
from app.agents.tools.webpage_tool import fetch_webpages, web_search_tool
from app.constants.agents import (
    EXECUTOR_SPAWN_EXCLUDED_TOOLS,
    PLAYBOOK_TOOL_NAMES,
    SUBAGENT_STEERING_TOOL_NAMES,
)
from app.constants.browser import BROWSER_TOOLS
from app.constants.execute import ACTIVATE_INTEGRATION_TOOL_NAME
from app.constants.general import ASK_USER_TOOL_NAME, COMMS_AGENT_NAME, FINISH_TASK_NAME
from app.constants.graphs import GraphName
from app.constants.log_tags import LogTag
from app.core.lazy_loader import MissingKeyStrategy, lazy_provider
from app.db.vector.catalog_store import get_catalog_store
from app.models.agent_models import AgentMiddlewareStack
from app.override.langgraph_bigtool.agent_config import (
    AgentConfig,
    HookConfig,
    ToolRetrievalConfig,
)
from app.override.langgraph_bigtool.create_agent import create_agent
from shared.py.wide_events import log

#: Core tools bound before step 1; specialist tools (tracked todos, scratch plans, artifacts,
#: browser, paired devices) pre-bind at step 0 on task signals or load by name via TOOLS_LOADED_BY_NAME.
EXECUTOR_INITIAL_TOOL_IDS = [
    "execute",
    "get_tool_schema",
    "read",
    "write",
    "edit",
    "bash",
    "query_json",
    "grep",
    "read_manual",
    "search_memory",
    "web_search_tool",
    "fetch_webpages",
]


#: Every tool the executor's model is bound to before any retrieve_tools call.
EXECUTOR_BOUND_TOOL_IDS = [
    ACTIVATE_INTEGRATION_TOOL_NAME,
    FINISH_TASK_NAME,
    ASK_USER_TOOL_NAME,
    *EXECUTOR_INITIAL_TOOL_IDS,
]


def executor_tool_dict(tool_registry: ToolRegistry) -> DynamicToolDict:
    """Return the executor's tools: the shared registry plus its own todo, finishing and steering tools."""
    tool_dict = tool_registry.get_tool_dict()
    tool_dict.update({t.name: t for t in create_todo_tools(source="executor")})
    tool_dict.update({ACTIVATE_INTEGRATION_TOOL_NAME: activate_integration})
    # The executor ends through finish_task too: its outcome is what the run's
    # review checks against the tool calls that actually ran. Or it waits on the user.
    tool_dict.update({FINISH_TASK_NAME: finish_task, ASK_USER_TOOL_NAME: ask_user})
    # Executor-only tools to steer or cancel a specific running subagent by id.
    tool_dict.update(
        {t.name: t for t in (list_running_subagents, message_subagent, cancel_subagent)}
    )
    return tool_dict


def executor_middleware(chat_llm: LanguageModelLike | None) -> AgentMiddlewareStack:
    """Return the executor's middleware stack; its SubagentMiddleware is wired by the graph build."""
    return create_executor_middleware(
        chat_llm=chat_llm,
        subagent=SubagentStackOptions(
            # A copy: SubagentMiddleware adds spawn_subagent to the set it is given.
            excluded_tools=set(EXECUTOR_SPAWN_EXCLUDED_TOOLS),
            tool_runtime_config=build_executor_child_tool_runtime_config(),
            # The executor binds an integration's tools in its own turn, so a
            # spawn it delegates to must inherit them to do the work.
            inherit_parent_tools=True,
        ),
    )


@asynccontextmanager
async def build_executor_graph(
    chat_llm: LanguageModelLike | None = None,
    in_memory_checkpointer: bool = False,
) -> AsyncGenerator[CompiledAgentGraph]:
    """Construct and compile the executor agent graph with the activation tool."""
    if chat_llm is None:
        chat_llm = init_llm()

    tool_registry, store = await asyncio.gather(
        get_tool_registry(),
        get_catalog_store(),
    )

    tool_dict = executor_tool_dict(tool_registry)
    middleware = executor_middleware(chat_llm)

    # Wire SubagentMiddleware with the full tool registry
    subagent_mw = next(
        (mw for mw in middleware if isinstance(mw, SubagentMiddleware)),
        None,
    )
    if subagent_mw is None:
        log.warning(
            f"{LogTag.AGENT} SubagentMiddleware not found in middleware stack; spawn_subagent will be unavailable"
        )
    else:
        subagent_mw.set_tools(registry=tool_dict)
        subagent_mw.set_store(store)
        subagent_mw.set_spawn_graph_provider(get_spawn_graph)

    pre_model_hooks = worker_pre_model_hooks(drains_inbox=True)

    builder = create_agent(
        chat_llm,
        tool_dict,
        tools_config=ToolRetrievalConfig(
            # Its own tools load by name too, which the shared registry does not know.
            retrieve_tools_coroutine=get_retrieve_tools_function(
                bindable_tool_names=tool_dict.keys()
            ),
            initial_tool_ids=EXECUTOR_BOUND_TOOL_IDS,
        ),
        hooks_config=HookConfig(
            pre_model_hooks=pre_model_hooks,
            require_finish_to_end=True,
            turn_ending=asks_user,
        ),
        agent_config=AgentConfig(agent_name="executor_agent", middleware=middleware),
    )

    checkpointer_manager = await get_checkpointer_manager()

    model_name = getattr(chat_llm, "model_name", None) or getattr(chat_llm, "model", None)

    if in_memory_checkpointer or not checkpointer_manager:
        in_memory_checkpointer_instance = InMemorySaver()
        graph = builder.compile(checkpointer=in_memory_checkpointer_instance, store=store)
        # Surface fallback at WARNING — users silently lose conversation memory
        # when Postgres checkpointer is unavailable.
        if not in_memory_checkpointer:
            log.warning(
                "checkpointer_fallback_to_memory",
                graph="comms",
                reason="checkpointer_manager_unavailable",
                model=model_name,
            )
        else:
            log.info("graph_compiled_in_memory", graph="comms", model=model_name)
        log.set(agent={"model": model_name})
        yield graph
    else:
        postgres_checkpointer = checkpointer_manager.get_checkpointer()
        graph = builder.compile(checkpointer=postgres_checkpointer, store=store)
        log.info("graph_compiled_postgres", graph="comms", model=model_name)
        log.set(agent={"model": model_name})
        yield graph


@lazy_provider(
    name=GraphName.EXECUTOR,
    required_keys=[],
    strategy=MissingKeyStrategy.WARN,
    auto_initialize=False,
)
async def build_executor_agent() -> CompiledAgentGraph:
    """Build and return the executor agent with full tool access."""
    log.debug(f"{LogTag.AGENT} Building executor agent with lazy providers")

    async with build_executor_graph() as graph:
        log.info(f"{LogTag.AGENT} Executor agent built successfully")
    return graph


#: The outside-world lookups comms runs itself; they close once the user interrupts the run.
COMMS_LOOKUPS: tuple[BaseTool, ...] = (web_search_tool, fetch_webpages, get_weather)

#: Heavy/long-horizon/worker-only tools kept strictly on the steerable background executor.
COMMS_EXCLUDED_TOOL_NAMES: frozenset[str] = frozenset(
    {
        *BROWSER_TOOLS,
        *BROWSER_ENTRY_TOOL_NAMES,
        "deep_research",
        "bash",
        "spawn_subagent",
        *SUBAGENT_STEERING_TOOL_NAMES,
        *TASK_PLAN_TOOL_NAMES,
        *TRACKED_TODO_TOOL_NAMES,
        *ARTIFACT_TOOL_NAMES,
        *DEVICE_TOOL_NAMES,
        *PLAYBOOK_TOOL_NAMES,
        "add_device",
        "approve_device_pairing",
        "list_trigger_fields",
        "subscribe_todo_to_trigger",
        "unsubscribe_todo_from_trigger",
        "gather_context",
        "check_access",
        # Keep standing-instruction writes on the executor so untrusted external data
        # read directly by Comms can never mutate global user instructions.
        "update_user_instructions",
        FINISH_TASK_NAME,
        ASK_USER_TOOL_NAME,
        "handoff",
    }
)


def comms_tool_dict(tool_registry: ToolRegistry) -> DynamicToolDict:
    """Return comms's direct-work tool space: everyday registry tools minus worker-only tools."""
    tool_dict = DynamicToolDict(tool_registry, excluded=COMMS_EXCLUDED_TOOL_NAMES)
    tool_dict.update(comms_tools())
    tool_dict.update(
        {
            ACTIVATE_INTEGRATION_TOOL_NAME: activate_integration,
            "execute": build_execute_tool(excluded_tools=COMMS_EXCLUDED_TOOL_NAMES),
        }
    )
    return tool_dict


@asynccontextmanager
async def build_comms_graph(
    chat_llm: LanguageModelLike | None = None,
    in_memory_checkpointer: bool = False,
) -> AsyncGenerator[CompiledAgentGraph]:
    """Build the unified comms graph: direct everyday tools + steerable background executor."""
    if chat_llm is None:
        chat_llm = init_llm()

    tool_registry, store = await asyncio.gather(
        get_tool_registry(),
        get_catalog_store(),
    )
    tool_dict = comms_tool_dict(tool_registry)
    initial_tool_ids = [
        *comms_tools(),
        ACTIVATE_INTEGRATION_TOOL_NAME,
    ]

    middleware = create_comms_middleware(
        lookup_tools=frozenset(lookup.name for lookup in COMMS_LOOKUPS), chat_llm=chat_llm
    )
    # Innermost in the comms wrap_model_call chain: sits inside LLMAccountingMiddleware
    # (budget wall still applies) and EmptyCompletionRetryMiddleware (empty/broken retry
    # appends EMPTY_COMPLETION_RETRY_NOTICE and falls back to full gpt-5.6-luna Comms).
    middleware.append(CommsNarratorMiddleware(chat_llm=chat_llm))
    middleware.append(CommsContinuityMiddleware(chat_llm=chat_llm))

    pre_model_hooks = comms_pre_model_hooks()

    builder = create_agent(
        chat_llm,
        tool_dict,
        tools_config=ToolRetrievalConfig(
            retrieve_tools_coroutine=get_retrieve_tools_function(
                bindable_tool_names=tool_dict.keys()
            ),
            initial_tool_ids=initial_tool_ids,
        ),
        hooks_config=HookConfig(
            pre_model_hooks=pre_model_hooks,
            turn_ending=turn_ending,
            end_graph_hooks=[
                # Learn durable user memories from every comms turn (passive
                # ingestion). Without this, only facts the agent explicitly saves
                # via add_memory persist — conversational disclosures are lost.
                memory_node,
                # Last: the step ends the run here when a newer message waits.
                follow_up_actions_node,
            ],
        ),
        agent_config=AgentConfig(agent_name=COMMS_AGENT_NAME, middleware=middleware),
    )

    checkpointer_manager = await get_checkpointer_manager()

    model_name = getattr(chat_llm, "model_name", None) or getattr(chat_llm, "model", None)

    if in_memory_checkpointer or not checkpointer_manager:
        in_memory_checkpointer_instance = InMemorySaver()
        graph = builder.compile(checkpointer=in_memory_checkpointer_instance, store=store)
        log.debug(f"{LogTag.AGENT} Comms graph compiled with in-memory checkpointer")
        log.set(agent={"model": model_name})
        yield graph
    else:
        postgres_checkpointer = checkpointer_manager.get_checkpointer()
        graph = builder.compile(checkpointer=postgres_checkpointer, store=store)
        log.debug(f"{LogTag.AGENT} Comms graph compiled with PostgreSQL checkpointer")
        log.set(agent={"model": model_name})
        yield graph


def comms_tools() -> dict[str, BaseTool]:
    """Return the comms agent's whole tool set, by name; all bound from the start.

    The discovery pair (find_integrations, search_public_workflows) are read-only catalogue lookups, so they do not breach
    "delegate every real ask". Connecting an integration is a real ask and
    goes to the executor. answer_open_item records the user's own answer to what waits on them.
    """
    return {
        "call_executor": call_executor,
        "cancel_executor": cancel_executor,
        answer_open_item.name: answer_open_item,
        "find_integrations": find_integrations,
        "search_public_workflows": search_public_workflows,
        **{lookup.name: lookup for lookup in COMMS_LOOKUPS},
        answered.name: answered,
        react.name: react,
        stay_silent.name: stay_silent,
        get_openui_spec.name: get_openui_spec,
        **{memory_tool.name: memory_tool for memory_tool in memory_tools.comms_tools_list},
    }


@lazy_provider(
    name=GraphName.COMMS,
    required_keys=[],
    strategy=MissingKeyStrategy.WARN,
    auto_initialize=False,
)
async def build_comms_agent() -> CompiledAgentGraph:
    """Build and return the comms agent using lazy providers."""
    log.debug(f"{LogTag.AGENT} Building comms agent with lazy providers")

    async with build_comms_graph() as graph:
        log.info(f"{LogTag.AGENT} Comms agent built successfully")
    return graph


def build_graphs() -> None:
    """Build the comms and executor agents."""
    log.info(f"{LogTag.AGENT} Building core agent graphs...")

    build_executor_agent()
    build_comms_agent()

    log.info(f"{LogTag.AGENT} Core agent graphs built and registered successfully")
