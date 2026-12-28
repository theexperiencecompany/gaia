"""SubagentMiddleware - Provides the spawn_subagent tool, the executor's delegation tool.

A spawned subagent is a real compiled graph (see
app/agents/core/subagents/spawn_agent.py) on a disposable thread of its own,
which gives it the full middleware stack — including the HIL gate. It runs on the
shared delegation runner (core/subagents/delegation.py): in the background by
default, blocking on request.
"""

from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Annotated, Any, Protocol, cast, override

from langchain.agents.middleware.types import (
    AgentMiddleware,
    AgentState,
    OmitFromInput,
    ToolCallRequest,
)
from langchain.tools import InjectedToolCallId
from langchain_core.language_models import LanguageModelLike
from langchain_core.messages import AnyMessage, SystemMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool, tool
from langgraph.errors import GraphBubbleUp
from langgraph.prebuilt import InjectedState
from langgraph.store.base import BaseStore
from langgraph.types import Command

from app.agents.context.tiers import AgentTier
from app.agents.core.graph_manager import CompiledAgentGraph
from app.agents.core.subagents.delegation import (
    Delegation,
    SubagentDisplay,
    delegate,
    runs_in_background,
)
from app.agents.core.subagents.integration_activation import preload_integrations
from app.agents.core.subagents.subagent_runner import (
    SubagentExecutionContext,
    ThreadSeed,
    build_initial_messages,
    subagent_row_id,
)
from app.agents.middleware.compaction import as_tool_message_command
from app.agents.prompts.spawn_subagent_prompts import (
    LARGE_RESULT_SPAWN_HINT,
    SPAWN_SUBAGENT_DESCRIPTION,
    SPAWN_SUBAGENT_SYSTEM_PROMPT,
)
from app.agents.tools.core.tool_runtime_config import ToolRuntimeConfig
from app.agents.tools.run_once import call_key
from app.agents.workspace.offload import read_offload
from app.agents.workspace.skill_loader import integration_subagent_ids
from app.constants.agents import LARGE_TOOL_RESULT_CHARS, SUBAGENT_STEERING_TOOL_NAMES
from app.constants.general import SPAWN_AGENT_NAME
from app.constants.llm import SPAWN_SEGMENT_STEPS
from app.constants.log_tags import LogTag
from app.helpers.agent_helpers import AgentIdentity, AgentThread, AgentTurn, build_agent_config
from app.models.agent_models import (
    AgentConfigurable,
    AnyAgentMiddleware,
    agent_configurable,
)
from app.utils.checkpoint_threads import spawn_thread_id
from shared.py.wide_events import log


def _tool_result(content: str, tool_call_id: str, status: str = "success") -> Command[str]:
    return Command[str](
        update={
            "messages": [ToolMessage(content=content, tool_call_id=tool_call_id, status=status)]
        }
    )


def _started(ack: str, tool_call_id: str) -> Command[str]:
    """Answer a spawn that runs on beside the executor, loading the tools that steer it."""
    return Command[str](
        update={
            "messages": [ToolMessage(content=ack, tool_call_id=tool_call_id)],
            "selected_tool_ids": list(SUBAGENT_STEERING_TOOL_NAMES),
        }
    )


class SpawnGraphProvider(Protocol):
    """Compiles the graph a spawn runs on.

    A Protocol rather than Callable[..., ...] because this is an injection
    seam: every call site passes these six by keyword, and an erased signature
    turns a renamed or dropped argument into a runtime TypeError instead of a
    type error. Satisfied by core.subagents.spawn_agent.get_spawn_graph,
    which is injected rather than imported (see :meth:set_spawn_graph_provider).
    """

    async def __call__(
        self,
        llm: LanguageModelLike,
        registry: Mapping[str, BaseTool],
        excluded_tool_names: set[str],
        tool_space: str,
        runtime: ToolRuntimeConfig,
        middleware_factory: Callable[[], Sequence[AnyAgentMiddleware]],
    ) -> CompiledAgentGraph: ...


@dataclass(frozen=True)
class SubagentMiddlewareConfig:
    """Construction settings for :class:SubagentMiddleware.

    One object rather than ten constructor arguments: these are all build-time
    wiring for the same middleware, and every field keeps the default the
    constructor used to carry.
    """

    llm: LanguageModelLike | None = None
    available_tools: list[BaseTool] | None = None
    tool_registry: Mapping[str, BaseTool] | None = None
    max_turns: int = SPAWN_SEGMENT_STEPS
    system_prompt: str = SPAWN_SUBAGENT_SYSTEM_PROMPT
    excluded_tool_names: set[str] | None = None
    tool_space: str = "general"
    store: BaseStore | None = None
    tool_runtime_config: ToolRuntimeConfig | None = None
    spawn_middleware_factory: Callable[[str], Sequence[AnyAgentMiddleware]] | None = None
    #: Carry the parent's bound tools into each spawn. On under integration
    #: activation, where the parent binds an integration in its own turn and
    #: delegates the work here; off otherwise, keeping the lean spawn start.
    inherit_parent_tools: bool = False


def _spawn_skill_ids(task: str, inherited_tool_names: Sequence[str]) -> list[str]:
    """Integrations this spawn plausibly touches (cap three), for the skills index."""
    task_lower = task.lower()
    inherited_upper = [name.upper() for name in inherited_tool_names]
    return [
        subagent_id
        for subagent_id in integration_subagent_ids()
        if subagent_id in task_lower
        or any(name.startswith(f"{subagent_id.upper()}_") for name in inherited_upper)
    ][:3]


def _preloaded_skill_ids(
    preloaded_messages: Sequence[AnyMessage], integration_ids: Sequence[str]
) -> set[str]:
    """Return the requested integrations whose skills index the preload reply actually rendered."""
    return {
        skill_id
        for skill_id in integration_ids
        if any(
            f"Available skills for {skill_id}" in str(message.content)
            for message in preloaded_messages
        )
    }


def _with_spawn_hint(message: ToolMessage) -> ToolMessage | None:
    """Append LARGE_RESULT_SPAWN_HINT to a large message; None when it is not large.

    Large means saved to a workspace file (the output was too big to keep) or
    at least LARGE_TOOL_RESULT_CHARS of text kept in context.
    """
    if read_offload(message) is None and len(message.text) < LARGE_TOOL_RESULT_CHARS:
        return None
    hint = f"\n\n{LARGE_RESULT_SPAWN_HINT}"
    content = message.content
    hinted = (
        content + hint if isinstance(content, str) else [*content, {"type": "text", "text": hint}]
    )
    return message.model_copy(update={"content": hinted})


class SubagentState(AgentState[Any]):
    """State schema for subagent middleware."""

    active_subagents: Annotated[list[str], OmitFromInput]


class SubagentMiddleware(AgentMiddleware[SubagentState, Any]):
    """Middleware that exposes a spawn_subagent tool for focused subtask execution."""

    state_schema = SubagentState

    def __init__(self, config: SubagentMiddlewareConfig | None = None) -> None:
        super().__init__()
        settings = config or SubagentMiddlewareConfig()
        self._llm = settings.llm
        self._spawn_middleware_factory = settings.spawn_middleware_factory
        # Injected by whoever builds the parent graph (see set_spawn_graph_provider):
        # the builder imports create_agent, which imports this package, so this
        # module cannot reach the graph builder itself.
        self._spawn_graph_provider: SpawnGraphProvider | None = None
        self._available_tools = settings.available_tools or []
        self._tool_registry = settings.tool_registry
        self._max_turns = settings.max_turns
        self._system_prompt = settings.system_prompt
        self._excluded_tools = settings.excluded_tool_names or set()
        self._excluded_tools.add("spawn_subagent")
        self._inherit_parent_tools = settings.inherit_parent_tools
        self._tool_space = settings.tool_space
        self._store: BaseStore | None = settings.store
        self._tool_runtime_config = settings.tool_runtime_config or ToolRuntimeConfig(
            initial_tool_names=["read", "bash"],
            enable_retrieve_tools=True,
            include_subagents_in_retrieve=False,
        )

        self.tools = [self._create_spawn_subagent_tool()]

    def _create_spawn_subagent_tool(self) -> BaseTool:
        middleware = self

        @tool(description=SPAWN_SUBAGENT_DESCRIPTION)
        async def spawn_subagent(
            task: str,
            tool_call_id: Annotated[str, InjectedToolCallId],
            selected_tool_ids: Annotated[list[str], InjectedState("selected_tool_ids")],
            messages: Annotated[list[AnyMessage], InjectedState("messages")],
            config: RunnableConfig,
            context: str = "",
            background: bool = True,
            integration_ids: list[str] | None = None,
            apps_read_only: bool = False,
        ) -> Command[str]:
            """Spawn a subagent to handle a subtask with focused execution."""
            if middleware._llm is None:
                return _tool_result("Error: Subagent LLM not configured", tool_call_id, "error")

            configurable: AgentConfigurable = agent_configurable(config)
            try:
                delegation = await middleware.build_delegation(
                    task=task,
                    context=context,
                    parent_configurable=configurable,
                    call_key=call_key(messages, tool_call_id),
                    inherited_tool_names=selected_tool_ids,
                    integration_ids=integration_ids or [],
                    apps_read_only=apps_read_only,
                )
                result = await delegate(delegation, background=background)
                if runs_in_background(background, delegation.ctx.configurable):
                    return _started(result, tool_call_id)
                return _tool_result(result, tool_call_id)
            except GraphBubbleUp:
                # LangGraph control flow from a blocking spawn, not a failure.
                raise
            except Exception as e:
                log.error(f"{LogTag.AGENT} Subagent execution failed", error_type=type(e).__name__)
                return _tool_result(f"Subagent error: {e!s}", tool_call_id, "error")

        return spawn_subagent

    async def build_delegation(
        self,
        *,
        task: str,
        context: str,
        parent_configurable: AgentConfigurable,
        call_key: str,
        inherited_tool_names: list[str] | None,
        integration_ids: Sequence[str] = (),
        apps_read_only: bool = False,
    ) -> Delegation:
        """Build the delegation one spawn_subagent call runs; a parked spawn is rebuilt the same way.

        call_key names the call (see run_once.call_key): its thread, its row and its dispatch.
        integration_ids are activated here, once: the tools they bind join the
        inherited ones in the recipe, so a parked spawn rebuilds with them and
        without activating again (its thread already holds the activations).
        """
        preloaded = await preload_integrations(integration_ids, parent_configurable)
        inherited = list(inherited_tool_names or [])
        inherited += [name for name in preloaded.bind if name not in inherited]
        ctx = await self._build_context(
            task,
            context,
            parent_configurable,
            call_key,
            inherited,
            preloaded.messages,
            integration_ids,
            apps_read_only=apps_read_only,
        )
        # The task names the row, so the UI shows what is running rather than
        # three identical "Subagent" rows.
        name = (task[:40].rstrip() + "…") if len(task) > 40 else (task or "Subagent")
        return Delegation(
            ctx=ctx,
            # Stable across replays, so an approval pause reuses its UI row.
            subagent_id=subagent_row_id(call_key),
            call_key=call_key,
            task=task,
            context=context,
            inherited_tool_names=tuple(inherited),
            parent_configurable=parent_configurable,
            display=SubagentDisplay(
                name=name,
                agent_type="spawned",
                tool_category="spawn_subagent",
                parent_subagent_id=parent_configurable.get("subagent_id"),
            ),
        )

    async def _build_context(
        self,
        task: str,
        context: str,
        configurable: AgentConfigurable,
        call_key: str,
        inherited_tool_names: list[str] | None,
        preloaded_messages: Sequence[AnyMessage] = (),
        integration_ids: Sequence[str] = (),
        apps_read_only: bool = False,
    ) -> SubagentExecutionContext:
        inherited = (
            [name for name in (inherited_tool_names or []) if name not in self._excluded_tools]
            if self._inherit_parent_tools
            else []
        )
        if self._llm is None:
            raise ValueError("LLM not configured for subagent execution")
        if self._spawn_middleware_factory is None or self._spawn_graph_provider is None:
            raise ValueError("Spawn graph not configured for subagent execution")

        user_id = configurable.get("user_id")
        conversation_id = str(configurable.get("conversation_id") or "")

        middleware_factory = self._spawn_middleware_factory
        tool_space = self._tool_space
        graph = await self._spawn_graph_provider(
            llm=self._llm,
            registry=self._tool_registry or {t.name: t for t in self._available_tools},
            excluded_tool_names=self._excluded_tools,
            tool_space=tool_space,
            runtime=self._tool_runtime_config,
            middleware_factory=lambda: middleware_factory(tool_space),
        )

        # One thread per spawn call, never reused: the key is unique
        # and stable across replays. ``spawn_`` prefix lets
        # checkpoint_retention_tasks.py reclaim these once stale.
        thread_id = spawn_thread_id(conversation_id, call_key)

        spawn_config = await build_agent_config(
            identity=AgentIdentity(
                conversation_id=conversation_id,
                user={
                    "user_id": user_id,
                    "email": configurable.get("email"),
                    "name": configurable.get("user_name"),
                },
                agent_name=SPAWN_AGENT_NAME,
            ),
            thread=AgentThread(
                thread_id=thread_id,
                base_configurable=configurable,
                subagent_id=SPAWN_AGENT_NAME,
                recursion_limit=self._max_turns,
            ),
            turn=AgentTurn(apps_read_only=apps_read_only),
        )
        new_configurable = agent_configurable(spawn_config)

        user_content = f"Context:\n{context}\n\nTask:\n{task}" if context else f"Task:\n{task}"
        messages = await build_initial_messages(
            system_message=SystemMessage(content=self._system_prompt),
            agent_name=SPAWN_AGENT_NAME,
            task=user_content,
            seed=ThreadSeed(
                tier=AgentTier.SPAWN,
                configurable=new_configurable,
                user_id=user_id,
                retrieval_query=task,
                skill_integration_ids=tuple(
                    skill_id
                    for skill_id in _spawn_skill_ids(task, inherited)
                    if skill_id not in _preloaded_skill_ids(preloaded_messages, integration_ids)
                ),
            ),
        )

        return SubagentExecutionContext(
            subagent_graph=graph,
            agent_name=SPAWN_AGENT_NAME,
            config=spawn_config,
            configurable=new_configurable,
            integration_id="spawn",
            initial_state={
                # The integrations it was spawned with read as its own first activations.
                "messages": [*messages, *preloaded_messages],
                "todos": [],
                # Empty unless inheriting: every spawn binds the same minimal set, so all
                # of them share one cached prefix, and loads the parent's activated tools.
                "selected_tool_ids": inherited,
            },
            user_id=user_id,
            stream_id=configurable.get("stream_id"),
        )

    @override
    async def awrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], Awaitable[ToolMessage | Command[str]]],
    ) -> ToolMessage | Command[str]:
        """Point a large tool result at spawns, so further reading of that size leaves this context.

        Only the agent that can spawn carries this middleware: a spawned
        subagent never sees the hint.
        """
        result = await handler(request)
        if isinstance(result, ToolMessage):
            return _with_spawn_hint(result) or result
        matched = as_tool_message_command(result)
        if matched is None:
            return result
        command, message = matched
        hinted = _with_spawn_hint(message)
        if hinted is None:
            return result
        update = cast(dict[str, object], command.update)
        return replace(command, update={**update, "messages": [hinted]})

    def set_spawn_graph_provider(self, provider: SpawnGraphProvider) -> None:
        """Wire the builder that compiles the graph a spawn runs on.

        Injected rather than imported: the graph builder pulls in create_agent,
        which imports this package, so importing it from here would close a cycle.
        """
        self._spawn_graph_provider = provider

    def set_store(self, store: BaseStore) -> None:
        self._store = store

    def set_tools(
        self,
        tools: list[BaseTool] | None = None,
        registry: Mapping[str, BaseTool] | None = None,
        excluded_tool_names: set[str] | None = None,
        tool_space: str | None = None,
        tool_runtime_config: ToolRuntimeConfig | None = None,
    ) -> None:
        if tools is not None:
            self._available_tools = tools
        if registry is not None:
            self._tool_registry = registry
        if excluded_tool_names is not None:
            self._excluded_tools.update(excluded_tool_names)
            self._excluded_tools.add("spawn_subagent")
        if tool_space is not None:
            self._tool_space = tool_space
        if tool_runtime_config is not None:
            self._tool_runtime_config = tool_runtime_config
