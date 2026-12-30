"""Override create_agent from langgraph_bigtool for dynamic model config and AgentMiddleware support.

Import create_agent from here instead of langgraph_bigtool in build_graph.py.

Type/lint errors here are expected: adapted from an external library.
"""

from collections.abc import Awaitable, Callable, Mapping, Sequence
import dataclasses
import math
from typing import Any, TypedDict, cast

from langchain.agents.middleware import AgentMiddleware
from langchain.agents.middleware.types import ToolCallRequest
from langchain_core.language_models import LanguageModelLike
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import (
    AIMessage,
    AnyMessage,
    BaseMessage,
    HumanMessage,
    MessageLikeRepresentation,
    ToolCall,
    ToolMessage,
)
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool, StructuredTool

# LangGraph's default limit (env-overridable) has no public export.
from langgraph._internal._config import DEFAULT_RECURSION_LIMIT

# Compat shim marked "to be removed in v1" (we're on 1.2.7); re-exports
# without __all__, so it's invisible to no_implicit_reexport — imported
# from the defining module instead, like langgraph's own prebuilt/ package.
from langgraph._internal._runnable import RunnableCallable
from langgraph.graph import END, StateGraph
from langgraph.prebuilt.tool_node import ToolCallWithContext
from langgraph.store.base import BaseStore
from langgraph.types import RetryPolicy, Send
from langgraph_bigtool.tools import get_default_retrieval_tool, get_store_arg
from pydantic import TypeAdapter

from app.agents.context.slots import PromptSlot, slot_of
from app.agents.core.comms_ledger import has_open_work
from app.agents.core.finish_beside import beside_problem, returned_beside
from app.agents.core.last_action import offer_last_action, settle_last_action
from app.agents.core.outcome_review import finish_gate
from app.agents.core.subagents.call_record import tool_call_failed
from app.agents.llm.client import (
    LLMInvokeOptions,
    ainvoke_llm,
    invoke_llm,
)
from app.agents.llm.lane import ModelLane
from app.agents.llm.multimodal import MessageContent, extract_text_content
from app.agents.llm.wire import ModelRunnable, bind_sticky_session, bind_tool_placements
from app.agents.middleware.completion import (
    playbook_decision_pending,
    playbook_nudges_spent,
)
from app.agents.middleware.executor import MiddlewareExecutor
from app.agents.middleware.loop_guard import LoopGuardMiddleware
from app.agents.middleware.runtime_adapter import BigtoolToolRuntime
from app.agents.tools.invocation import invoke_tool, invoke_tool_sync
from app.constants.agents import (
    MAX_PLAYBOOK_DECISION_NUDGES,
    PLAYBOOK_DECISION_NUDGE_MESSAGE,
    AgentTag,
    wrap_agent_payload,
)
from app.constants.general import CALL_EXECUTOR_NAME, COMMS_AGENT_NAME, FINISH_TASK_NAME
from app.constants.llm import (
    EMPTY_MODEL_REPLY,
    FINISH_BESIDE_OTHER_CALLS,
    FINISH_GATE_REFUSAL,
    LANE_FIELD_ID,
    OPENING_STEP_METADATA_KEY,
    RECURSION_WRAPUP_MIN_STEPS,
    RECURSION_WRAPUP_REMAINING_FRACTION,
    STOP_ANSWER_METADATA_KEY,
)
from app.constants.log_tags import LogTag
from app.models.agent_models import AgentConfigurable, agent_configurable
from app.override.langgraph_bigtool.agent_config import (
    AgentConfig,
    HookConfig,
    RetrieveToolsResponse,
    ToolRetrievalConfig,
    TurnEnding,
)
from app.override.langgraph_bigtool.dynamic_tool_node import DynamicToolNode
from app.override.langgraph_bigtool.hooks import (
    HookType,
    changed_hook_keys,
    execute_hooks,
    sync_execute_hooks,
)
from app.override.langgraph_bigtool.utils import (
    NUDGE_CONTINUE_NODE,
    REMAINING_STEPS_KEY,
    State,
    dedupe_str_list,
    dedupe_tool_bindings,
    format_selected_tools,
    pop_injected_messages,
    pop_pruned_tombstones,
)
from app.services.mcp.mcp_utils import canonical_tool_name_map
from app.utils.message_breaks import normalize_message_breaks, split_message_bubbles
from shared.py.wide_events import log

#: Graph node that answers a tool call the model made without binding the
#: tool. langgraph derives this same name from reject_unbound_tools itself,
#: so the router, both edges, and the registration below must all agree.
REJECT_UNBOUND_TOOLS_NODE = "reject_unbound_tools"
#: Graph node that settles a finish_task called beside the run's last actions, once they ran.
FINISH_AFTER_ACTIONS_NODE = "finish_after_actions"

_RETRIEVE_TOOLS_RESPONSE: TypeAdapter[RetrieveToolsResponse] = TypeAdapter(RetrieveToolsResponse)


class _ModelReplyUpdate(TypedDict):
    """What the sync model node writes: pruning tombstones, injected messages and the reply, and where loaded tools sit."""

    messages: list[BaseMessage]
    tool_placements: dict[str, str]


class _ToolResultsUpdate(TypedDict):
    """The tool results a node answers its calls with."""

    messages: list[ToolMessage]


class _ToolBindingUpdate(_ToolResultsUpdate):
    """What retrieval writes: its results and the tools it binds."""

    selected_tool_ids: list[str]


@dataclasses.dataclass(frozen=True)
class _AgentDeps:
    """Resolved dependencies the node factories build their closures from."""

    llm: LanguageModelLike
    tool_registry: Mapping[str, BaseTool]
    agent_name: str
    middleware_executor: MiddlewareExecutor | None
    middleware_tools: list[BaseTool]
    retrieve_tools: StructuredTool | None
    store_arg: str | None
    retrieve_tools_function: Callable[..., RetrieveToolsResponse] | None
    retrieve_tools_coroutine: Callable[..., Awaitable[RetrieveToolsResponse]] | None
    initial_tool_ids: list[str] | None
    pre_model_hooks: list[HookType] | None
    end_graph_hooks: list[HookType] | None
    require_finish_to_end: bool
    turn_ending: TurnEnding | None


def _fallback_config(config: RunnableConfig, lane: "ModelLane") -> RunnableConfig:
    """Config rebound onto lane — the config the fallback attempt runs under."""
    return {**config, "configurable": lane.rebind(config.get("configurable") or {})}


def _configured_model(llm: LanguageModelLike, configurable: dict[str, object]) -> BaseChatModel:
    """Return llm with this run's configurable applied, as the chat model the registry really holds."""
    # cast: the registry holds a tool-binding chat model LanguageModelLike doesn't declare.
    return cast(BaseChatModel, llm.with_config(configurable=configurable))


def _offered(
    deps: _AgentDeps, tools: Sequence[BaseTool | dict[str, Any]]
) -> list[BaseTool | dict[str, Any]]:
    """Return tools as the model is offered them: where a run ends on finish_task, an action can end it too."""
    return offer_last_action(tools) if deps.require_finish_to_end else list(tools)


def _with_tools(
    model: BaseChatModel,
    tools: Sequence[BaseTool | dict[str, Any]],
    placements: Mapping[str, str],
) -> ModelRunnable:
    """Bind tools onto model; with none, the bare model, since providers reject an empty tools array."""
    if not tools:
        return model
    return bind_tool_placements(model.bind_tools(tools), placements)


def _prepare_fallback(
    llm: LanguageModelLike,
    tools_to_bind: Sequence[BaseTool | dict[str, Any]],
    model_configurations: AgentConfigurable,
    placements: Mapping[str, str],
) -> tuple[Callable[[], ModelRunnable], "ModelLane"] | None:
    """Rebind this run onto the next configured provider; None if none exists.

    Zero-arg so the per-turn binding only happens if the primary actually fails.
    Falls back across PROVIDERS, not models on one: get_default_llm() used to
    silently no-op when the run already picked the default model, so one 402/401
    killed the whole turn with no fallback at all.
    """
    lane = ModelLane.from_configurable(model_configurations.get(LANE_FIELD_ID))
    fallback_lane = lane.fallback() if lane else None
    if fallback_lane is None:
        return None
    # Selected before bind_tools, as the primary is: on the bare alternatives
    # bind_tools binds the DEFAULT provider, re-running the one that just failed.
    bindable = _configured_model(llm, fallback_lane.rebind(model_configurations))
    return (lambda: _with_tools(bindable, tools_to_bind, placements), fallback_lane)


def _bind_session_id(
    llm_with_tools: ModelRunnable,
    model_configurations: AgentConfigurable,
    agent_name: str | None = None,
) -> ModelRunnable:
    """Bind the sticky-routing session id onto llm_with_tools, if applicable.

    agent_name gives each agent class its own cache chain (extends the -aux
    suffix used for one-shot calls) — measured end-to-end, sharing one bare
    session id left the executor at 72.2% cache hits and comms at 26.8%; a
    byte-identical resend of comms' own request still hit 99.9% seconds later.
    """
    # Must run AFTER bind_tools, which rebuilds the runnable and drops outer bindings.
    return bind_sticky_session(llm_with_tools, _agent_sticky_key(model_configurations, agent_name))


def _agent_sticky_key(
    model_configurations: AgentConfigurable, agent_name: str | None
) -> str | None:
    """Compute this agent's sticky-routing key, shared by the primary bind and the fallback.

    Deriving it separately used to leave the fallback on the bare session id,
    dropping every agent back into one shared chain. None when no session_id is
    configured; whether a client may receive it is judged by its wire, not here.
    """
    session_id = model_configurations.get("session_id")
    if not session_id:
        return None
    return f"{session_id}-{agent_name}" if agent_name else str(session_id)


def _extract_middleware(
    middleware: Sequence["AgentMiddleware"] | None,
) -> tuple[MiddlewareExecutor | None, list[BaseTool]]:
    executor = MiddlewareExecutor(list(middleware)) if middleware else None

    # Extract tools from middleware (e.g., SubagentMiddleware)
    middleware_tools: list[BaseTool] = []
    for mw in middleware or []:
        mw_tools = getattr(mw, "tools", [])
        for tool in mw_tools:
            if isinstance(tool, BaseTool):
                middleware_tools.append(tool)

    return executor, middleware_tools


def _build_retrieve_tools(
    tools_config: ToolRetrievalConfig,
) -> tuple[StructuredTool | None, str | None]:
    """Build the retrieve_tools tool and the store kwarg name it expects to be invoked with."""
    if tools_config.disable_retrieve_tools:
        return None, None

    func = tools_config.retrieve_tools_function
    coroutine = tools_config.retrieve_tools_coroutine
    if func is None and coroutine is None:
        func, coroutine = get_default_retrieval_tool(
            tools_config.namespace_prefix,
            limit=tools_config.limit,
            filter=tools_config.metadata_filter,
        )
    retrieve_tools = StructuredTool.from_function(func=func, coroutine=coroutine)
    return retrieve_tools, get_store_arg(retrieve_tools)


def _maybe_inject_wrapup(state: State, config: RunnableConfig) -> State:
    """Tell a capped run's model to answer now once its remaining steps reach the wrap-up window.

    A trailing HumanMessage (Gemini drops trailing SystemMessages) on each model
    call in the window, never persisted: the executor thread spans delegations,
    and a stored notice would greet the next one. A segmented run continues past
    its limit, so it is never told.
    """
    if agent_configurable(config).get("segmented"):
        return state
    remaining = state.get(REMAINING_STEPS_KEY)
    # LangGraph strips a limit equal to its default from the node's config.
    recursion_limit = config.get("recursion_limit", DEFAULT_RECURSION_LIMIT)
    threshold = max(
        RECURSION_WRAPUP_MIN_STEPS,
        math.ceil(recursion_limit * RECURSION_WRAPUP_REMAINING_FRACTION),
    )
    if not isinstance(remaining, int) or remaining > threshold:
        return state
    log.info(
        f"{LogTag.AGENT} Recursion wrap-up notice shown",
        remaining_steps=remaining,
        recursion_limit=recursion_limit,
    )
    notice = HumanMessage(
        content=(
            "[System notice: you are almost out of steps for this run "
            f"(~{remaining} left). Stop calling tools and give your final answer now. "
            "Summarize what you did, what you found and what remains to be done.]"
        )
    )
    return {**state, "messages": [*state.get("messages", []), notice]}


def _registered(deps: _AgentDeps, tool_ids: Sequence[str]) -> list[BaseTool]:
    """Return the tools tool_ids name, less any the registry no longer has: a stale id must not end the run."""
    return [deps.tool_registry[tool_id] for tool_id in tool_ids if tool_id in deps.tool_registry]


def _fixed_tools(deps: _AgentDeps) -> list[BaseTool]:
    """Return the tools every request of this graph opens with, the same bytes for every user."""
    return dedupe_tool_bindings(
        [
            *([deps.retrieve_tools] if deps.retrieve_tools is not None else []),
            *_registered(deps, deps.initial_tool_ids or []),
            *deps.middleware_tools,
        ]
    )


def _tools_to_bind(deps: _AgentDeps, state: State) -> list[BaseTool]:
    """Return the fixed tools, then the ones the run loaded, in the order it loaded them."""
    return dedupe_tool_bindings(
        [*_fixed_tools(deps), *_registered(deps, state["selected_tool_ids"])]
    )


def _opening_app_guide_id(messages: Sequence[AnyMessage]) -> str | None:
    """Return the last opening APP_GUIDE id before the thread's first model reply, else None."""
    if any(
        isinstance(m, AIMessage) and not m.response_metadata.get(OPENING_STEP_METADATA_KEY)
        for m in messages
    ):
        return None
    return next(
        (m.id for m in reversed(messages) if m.id and slot_of(m) is PromptSlot.APP_GUIDE),
        None,
    )


def _place_loaded_tools(deps: _AgentDeps, state: State) -> dict[str, str]:
    """Return the message each loaded tool is offered before, by tool name.

    Opening tools sit before APP_GUIDE (ended by a 30m breakpoint) so every user shares both
    the guide and its schemas from cache. Mid-run loads pin to the thread tail so earlier steps stay cached.
    """
    messages = state["messages"]
    ids = [message.id for message in messages if message.id]
    if not ids:
        return {}
    earlier = state.get("tool_placements") or {}
    standing = {name: place for name, place in earlier.items() if place in ids}
    fixed = {tool.name for tool in _fixed_tools(deps)}
    default_place = _opening_app_guide_id(messages) or ids[-1]
    return {
        tool.name: standing.get(tool.name, default_place)
        for tool in _registered(deps, state["selected_tool_ids"])
        if tool.name not in fixed
    }


def _stored_comms_content(content: MessageContent) -> MessageContent:
    """Return comms content as the thread keeps it: canonical breaks, and no text when it is breaks alone."""
    if isinstance(content, str):
        return normalize_message_breaks(content)
    if split_message_bubbles(extract_text_content(content)):
        return content
    return [block for block in content if isinstance(block, dict) and block.get("type") != "text"]


def _finalize_model_response(response: AIMessage, deps: _AgentDeps) -> AIMessage:
    if deps.agent_name == COMMS_AGENT_NAME:
        response.content = _stored_comms_content(response.content)
    if deps.require_finish_to_end:
        response = settle_last_action(response)

    if not response.tool_calls and not response.content:
        response.content = EMPTY_MODEL_REPLY

    return response


def _log_message_preview(state: State) -> None:
    try:
        recent_messages = state.get("messages", [])[-6:]
        preview = []
        for msg in recent_messages:
            role = msg.__class__.__name__
            # The text's length, not the raw content's: inline media is megabytes of base64.
            content = extract_text_content(msg.content)
            preview.append({"role": role, "content_length": len(content)})
        log.info("acall_model message preview", preview=preview)
    except Exception as e:
        log.debug("Failed to log message preview", error_type=type(e).__name__, error=str(e))


def _after_model_result(
    tombstones: list[Any],
    injected: list[Any],
    response: AIMessage,
    updated_state: State,
    middleware_writes: list[MessageLikeRepresentation] | None = None,
) -> dict[str, object]:
    # Append reducer: only the new response is returned. Tombstones prune stale
    # prompt copies; injected messages and before_model rewrites (a summary) are
    # committed AHEAD of the response so the thread reads in order.
    result: dict[str, object] = {
        "messages": [*tombstones, *injected, *(middleware_writes or []), response]
    }
    base_keys = {"messages", "selected_tool_ids", REMAINING_STEPS_KEY}
    result.update({key: value for key, value in updated_state.items() if key not in base_keys})
    return result


def _model_node(deps: _AgentDeps) -> RunnableCallable:
    llm = deps.llm
    middleware_executor = deps.middleware_executor
    pre_model_hooks = deps.pre_model_hooks

    def call_model(state: State, config: RunnableConfig, *, store: BaseStore) -> _ModelReplyUpdate:
        state = sync_execute_hooks(pre_model_hooks, state, config, store)
        tombstones = pop_pruned_tombstones(state)
        injected = pop_injected_messages(state)

        if middleware_executor:
            raise RuntimeError(
                "Agent middleware is configured but sync execution was requested. "
                "Use the async graph execution path (ainvoke/astream)."
            )

        # The raw bag goes back to LangChain untouched (it owns the keys it
        # merged in); the typed view is what GAIA reads its own keys through.
        _llm = _configured_model(llm, config.get("configurable", {}))
        model_configurations = agent_configurable(config)
        tools_to_bind = _offered(deps, _tools_to_bind(deps, state))
        placements = _place_loaded_tools(deps, state)
        llm_with_tools = _bind_session_id(
            _with_tools(_llm, tools_to_bind, placements), model_configurations, deps.agent_name
        )
        prepared = _prepare_fallback(llm, tools_to_bind, model_configurations, placements)
        state = _maybe_inject_wrapup(state, config)
        response = invoke_llm(
            llm_with_tools,
            state["messages"],
            fallback=prepared[0] if prepared else None,
            config=config,
            label=deps.agent_name,
            options=LLMInvokeOptions(
                fallback_config=_fallback_config(config, prepared[1]) if prepared else None,
                fallback_model=prepared[1].model if prepared else None,
                sticky_session_id=_agent_sticky_key(model_configurations, deps.agent_name),
            ),
        )

        return {
            "messages": [
                *tombstones,
                *injected,
                _finalize_model_response(cast(AIMessage, response), deps),
            ],
            "tool_placements": placements,
        }

    async def acall_model(
        state: State, config: RunnableConfig, *, store: BaseStore
    ) -> dict[str, object]:
        """Async model invocation with middleware support."""
        state = await execute_hooks(pre_model_hooks, state, config, store)
        tombstones = pop_pruned_tombstones(state)
        injected = pop_injected_messages(state)

        # The raw bag goes back to LangChain untouched (it owns the keys it
        # merged in); the typed view is what GAIA reads its own keys through.
        _llm = _configured_model(llm, config.get("configurable", {}))
        model_configurations = agent_configurable(config)

        if middleware_executor:
            before = await middleware_executor.execute_before_model(state, config, store)
            state = before.state
            middleware_writes = before.message_writes
        else:
            # no mutate: _after_model_result folds None and [] alike (`or []`).
            middleware_writes = []  # pragma: no mutate

        # Placed once the thread is final for this call, a fold included, and before the
        # wrap-up notice, which no later request carries.
        placements = _place_loaded_tools(deps, state)
        state = _maybe_inject_wrapup(state, config)

        tools_to_bind: list[BaseTool | dict[str, Any]] = [*_tools_to_bind(deps, state)]

        async def invoke_fn(
            messages: list[AnyMessage], tools: list[BaseTool | dict[str, Any]]
        ) -> AIMessage:
            tools = _offered(deps, tools)
            llm_with_tools = _bind_session_id(
                _with_tools(_llm, tools, placements), model_configurations, deps.agent_name
            )
            prepared = _prepare_fallback(llm, tools, model_configurations, placements)
            # LLMAccountingMiddleware already charges this call; auxiliary metering
            # here would book it a second time.
            return cast(
                AIMessage,
                await ainvoke_llm(
                    llm_with_tools,
                    messages,
                    fallback=prepared[0] if prepared else None,
                    config=config,
                    label=deps.agent_name,
                    options=LLMInvokeOptions(
                        meter_auxiliary=False,
                        fallback_config=_fallback_config(config, prepared[1]) if prepared else None,
                        fallback_model=prepared[1].model if prepared else None,
                        sticky_session_id=_agent_sticky_key(model_configurations, deps.agent_name),
                    ),
                ),
            )

        _log_message_preview(state)

        if middleware_executor and middleware_executor.has_wrap_model_call():
            wrap_state: State = {**state, "tool_placements": dict(placements)}
            response = await middleware_executor.wrap_model_invocation(
                model=_llm,
                state=wrap_state,
                config=config,
                store=store,
                tools=tools_to_bind,
                invoke_fn=invoke_fn,
            )
        else:
            response = await invoke_fn(state["messages"], tools_to_bind)

        response = _finalize_model_response(response, deps)

        # Skip persisting placements on synthetic opening steps so Step 1 pins newly activated
        # opening tools ahead of APP_GUIDE's cache breakpoint.
        updated_state = state.copy()
        updated_state["messages"] = list(state.get("messages", [])) + [response]
        if not response.response_metadata.get(OPENING_STEP_METADATA_KEY):
            updated_state["tool_placements"] = placements

        # Execute middleware after_model hooks
        if middleware_executor:
            updated_state = await middleware_executor.execute_after_model(
                updated_state, config, store
            )

        return _after_model_result(tombstones, injected, response, updated_state, middleware_writes)

    return RunnableCallable(call_model, acall_model)


def _retrieval_call_kwargs(
    tool_call: Mapping[str, Any],
    store_arg: str | None,
    store: BaseStore,
    config: RunnableConfig,
) -> dict[str, Any]:
    kwargs = {**tool_call["args"]}
    if store_arg:
        kwargs[store_arg] = store
    if config:
        user_id = agent_configurable(config).get("user_id")
        if user_id:
            kwargs["user_id"] = user_id
    return kwargs


def _resolve_retrieval_result(
    output: object,
    tool_call_id: str,
    response_texts: dict[str, str],
) -> tuple[list[str], list[str]]:
    """Split a retrieve_tools output into ids to bind vs ids to echo, recording response text by call id.

    Raises pydantic.ValidationError when the output is not a RetrieveToolsResponse.
    """
    result = _RETRIEVE_TOOLS_RESPONSE.validate_python(output)
    if isinstance(result, list):
        tools_to_bind = response = result
    else:
        tools_to_bind = result["tools_to_bind"]
        response = result["response"]
        rendered = result.get("response_text")
        if rendered:
            response_texts[tool_call_id] = rendered

    # Filter out subagent: prefixed tools from binding
    filtered_bind = [tool_id for tool_id in tools_to_bind if not tool_id.startswith("subagent:")]
    return filtered_bind, response


def _retrieval_request(
    tool_call: Mapping[str, Any],
    retrieve_tools: BaseTool,
    config: RunnableConfig,
    store: BaseStore,
) -> ToolCallRequest:
    """Wrap one select_tools call as the request the tool node would hand its middleware."""
    return ToolCallRequest(
        # Every call routed here is a retrieve_tools call (see should_continue).
        tool_call=ToolCall(name=retrieve_tools.name, args=tool_call["args"], id=tool_call["id"]),
        tool=retrieve_tools,
        state={},
        runtime=BigtoolToolRuntime.from_graph_context(
            config=config, store=store, tool_name=retrieve_tools.name
        ),
    )


async def _through_loop_guard(
    loop_guard: LoopGuardMiddleware | None,
    request: ToolCallRequest,
    retrieve: Callable[[ToolCallRequest], Awaitable[ToolMessage]],
) -> ToolMessage:
    """Answer one retrieve_tools call, letting the stack's loop guard warn on or block it."""
    if loop_guard is None:
        return await retrieve(request)
    guarded = await loop_guard.awrap_tool_call(request, retrieve)
    if not isinstance(guarded, ToolMessage):
        raise TypeError(
            f"loop guard returned {type(guarded).__name__} for retrieve_tools call "
            f"{request.tool_call['id']}; select_tools only renders ToolMessages"
        )
    return guarded


def _select_tools_node(deps: _AgentDeps) -> RunnableCallable | Callable[..., Any]:
    def select_tools(
        tool_calls: list[dict[str, Any]], config: RunnableConfig, *, store: BaseStore
    ) -> _ToolBindingUpdate:
        if deps.retrieve_tools is None:
            raise RuntimeError("retrieve_tools is disabled and select_tools should not be called")

        selected_tools = {}
        response_tools = {}
        response_texts: dict[str, str] = {}
        for tool_call in tool_calls:
            kwargs = _retrieval_call_kwargs(tool_call, deps.store_arg, store, config)
            result = invoke_tool_sync(
                deps.retrieve_tools, kwargs, config, call_args=tool_call["args"]
            )
            filtered_bind, response = _resolve_retrieval_result(
                result, tool_call["id"], response_texts
            )
            selected_tools[tool_call["id"]] = dedupe_str_list(filtered_bind)
            response_tools[tool_call["id"]] = dedupe_str_list(response)

        tool_messages, _ = format_selected_tools(response_tools, deps.tool_registry, response_texts)
        _, bind_ids = format_selected_tools(selected_tools, deps.tool_registry)
        return {"messages": tool_messages, "selected_tool_ids": bind_ids}

    async def aselect_tools(
        tool_calls: list[dict[str, Any]], config: RunnableConfig, *, store: BaseStore
    ) -> _ToolBindingUpdate:
        """Async twin of select_tools — resolve retrieve_tools calls into bindings.

        Each call passes through the stack's loop guard: retrieve_tools never
        reaches the tool node, the only other place the guard sits, so without
        this a model re-issuing the same search is never warned or stopped.
        """
        retrieve_tools = deps.retrieve_tools
        if retrieve_tools is None:
            raise RuntimeError("retrieve_tools is disabled and aselect_tools should not be called")
        loop_guard = deps.middleware_executor.loop_guard if deps.middleware_executor else None

        selected_tools: dict[str, list[str]] = {}

        async def retrieve(request: ToolCallRequest) -> ToolMessage:
            """Run one retrieve_tools call; record what it binds, return what the model reads."""
            tool_call_id = request.tool_call["id"]
            if tool_call_id is None:
                raise ValueError("retrieve_tools call carries no id to answer it under")
            kwargs = _retrieval_call_kwargs(request.tool_call, deps.store_arg, store, config)
            result = await invoke_tool(
                retrieve_tools, kwargs, config, call_args=request.tool_call["args"]
            )
            response_texts: dict[str, str] = {}
            filtered_bind, response = _resolve_retrieval_result(
                result, tool_call_id, response_texts
            )
            selected_tools[tool_call_id] = dedupe_str_list(filtered_bind)
            messages, _ = format_selected_tools(
                {tool_call_id: dedupe_str_list(response)},
                deps.tool_registry,
                response_texts,
            )
            return messages[0]

        tool_messages = [
            await _through_loop_guard(
                loop_guard,
                _retrieval_request(tool_call, retrieve_tools, config, store),
                retrieve,
            )
            for tool_call in tool_calls
        ]

        # A call the guard blocked never ran, so it binds nothing.
        _, bind_ids = format_selected_tools(selected_tools, deps.tool_registry)
        return {"messages": tool_messages, "selected_tool_ids": bind_ids}

    select_tools_node: RunnableCallable | Callable[..., Any]
    if deps.retrieve_tools_function is not None and deps.retrieve_tools_coroutine is not None:
        # Custom sync+async retrieval.
        select_tools_node = RunnableCallable(select_tools, aselect_tools)
    elif deps.retrieve_tools_function is not None and deps.retrieve_tools_coroutine is None:
        select_tools_node = select_tools
    elif deps.retrieve_tools_coroutine is not None and deps.retrieve_tools_function is None:
        select_tools_node = aselect_tools
    elif deps.retrieve_tools is not None:
        # Default semantic retrieval: get_default_retrieval_tool supplied BOTH
        # the sync and async functions, so the node needs both paths too.
        select_tools_node = RunnableCallable(select_tools, aselect_tools)
    else:
        raise ValueError(
            "One of retrieve_tools_function or retrieve_tools_coroutine must be provided."
        )
    return select_tools_node


def _end_graph_hooks_node(end_graph_hooks: list[HookType]) -> RunnableCallable:
    def execute_end_graph_hooks_node(
        state: State, config: RunnableConfig, *, store: BaseStore
    ) -> State:
        return changed_hook_keys(state, sync_execute_hooks(end_graph_hooks, state, config, store))

    async def aexecute_end_graph_hooks_node(
        state: State, config: RunnableConfig, *, store: BaseStore
    ) -> State:
        """Run the end-graph hooks; persist only the keys they actually changed."""
        return changed_hook_keys(state, await execute_hooks(end_graph_hooks, state, config, store))

    return RunnableCallable(execute_end_graph_hooks_node, aexecute_end_graph_hooks_node)


def reject_unbound_tools(
    tool_calls: list[dict[str, Any]],
    *,
    store: BaseStore,  # noqa: ARG001 -- langgraph injects store positionally at graph-execution time
) -> _ToolResultsUpdate:
    """Return error ToolMessages for tool calls that were not bound."""
    messages = [
        ToolMessage(
            content=(
                f"Tool '{call['name']}' is not bound. "
                "You must call retrieve_tools(exact_tool_names=['{name}']) "
                "to bind it before calling it.".format(name=call["name"])
            ),
            tool_call_id=call["id"],
            name=call["name"],
        )
        for call in tool_calls
    ]
    return {"messages": messages}


async def areject_unbound_tools(  # NOSONAR python:S7503
    tool_calls: list[dict[str, Any]], *, store: BaseStore
) -> _ToolResultsUpdate:
    """Async twin of reject_unbound_tools for the async graph path."""
    return reject_unbound_tools(tool_calls, store=store)


class FinishTaskInput(TypedDict):
    """The finish_task calls of one turn, and why the finish gate refuses them, if it does."""

    calls: list[ToolCall]
    refusal: str | None


def finish_task_node(finish: FinishTaskInput) -> _ToolResultsUpdate:
    """Answer each finish_task call with its result, or with the gate's refusal as an error."""
    refusal = finish["refusal"]
    messages = []
    for call in finish["calls"]:
        result = call["args"].get("result")
        # No result is no answer: the run reports it as unconfirmed, never as done.
        content = str(result) if result is not None else ""
        messages.append(
            ToolMessage(
                content=FINISH_GATE_REFUSAL.format(problem=refusal) if refusal else content,
                tool_call_id=call["id"] or "",
                name=FINISH_TASK_NAME,
                status="error" if refusal else "success",
            )
        )
    return {"messages": messages}


async def afinish_task_node(finish: FinishTaskInput) -> _ToolResultsUpdate:  # NOSONAR python:S7503
    """Async twin of finish_task_node for the async graph path."""
    return finish_task_node(finish)


def _finish_after_actions_node(deps: _AgentDeps) -> RunnableCallable:
    """Answer a finish_task called beside actions: with its result once they all succeeded, else a refusal."""

    async def afinish_after_actions(state: State, config: RunnableConfig) -> _ToolResultsUpdate:
        step = _last_tool_calling_message(state)
        if step is None:
            raise ValueError("finish_after_actions ran with no step to finish")
        configurable = agent_configurable(config)
        problem = await beside_problem(step, state["messages"], configurable.get("user_id"))
        if problem is None and deps.require_finish_to_end and not configurable.get("winding_down"):
            problem = finish_gate(state)
        finishes = [call for call in step.tool_calls if call["name"] == FINISH_TASK_NAME]
        answered = finish_task_node(FinishTaskInput(calls=finishes, refusal=problem))
        if problem is None:
            log.set_ns("finish", beside_actions=True)
            for message in answered["messages"]:
                message.content = f"{message.content}{returned_beside(step, state['messages'])}"
        return answered

    # Async only: whether a call reads is looked up, and every run of a graph is async.
    return RunnableCallable(None, afinish_after_actions)


def _ends_after_its_actions(
    deps: _AgentDeps, state: State, step: AIMessage, config: RunnableConfig
) -> bool:
    """Return whether step calls finish_task beside tools that all run, so its ending waits for them."""
    finishes = sum(call["name"] == FINISH_TASK_NAME for call in step.tool_calls)
    beside = len(step.tool_calls) - finishes
    if not finishes or not beside or len(_executable_calls(deps, state)) < beside:
        return False
    # A question ends the turn itself, waiting on its answer.
    return deps.turn_ending is None or deps.turn_ending(step, config) is None


def _owes_playbook_decision(state: State) -> bool:
    # A briefed workflow run that stops without deciding about its playbook.
    # Checked before the finish gate: it is the more specific ask.
    return playbook_nudges_spent(
        state
    ) < MAX_PLAYBOOK_DECISION_NUDGES and playbook_decision_pending(state)


def _after_finish_task(
    exit_node: str, *, nudges: bool, turn_ending: TurnEnding | None
) -> Callable[[State, RunnableConfig], str]:
    """Route out of the finish node: back to work when it was refused, else a playbook nudge or the exit.

    One refused beside a question leaves the ending to the question, or the run would report done
    over what it still asks. Only a graph that gates its end nudges, MAX_PLAYBOOK_DECISION_NUDGES times.
    """

    def route(state: State, config: RunnableConfig) -> str:
        last = state["messages"][-1]
        if isinstance(last, ToolMessage) and last.status == "error":
            log.info(f"{LogTag.AGENT} finish_task refused")
            step = _last_tool_calling_message(state)
            asks = turn_ending is not None and step is not None and turn_ending(step, config)
            return exit_node if asks else "agent"
        if nudges and _owes_playbook_decision(state):
            log.info(f"{LogTag.AGENT} finish_task without a playbook decision; nudging once")
            return NUDGE_CONTINUE_NODE
        return exit_node

    return route


def nudge_continue_node(state: State) -> State:
    """Append what sends the agent back before it may stop: the playbook nudge, else the gate's refusal."""
    # The playbook nudge IS its tally: playbook_nudges_spent counts these back out
    # of the current delegation, so there is no counter to keep in sync.
    if _owes_playbook_decision(state):
        return State(messages=[HumanMessage(content=PLAYBOOK_DECISION_NUDGE_MESSAGE)])
    refusal = FINISH_GATE_REFUSAL.format(problem=finish_gate(state))
    return State(messages=[HumanMessage(content=wrap_agent_payload(AgentTag.FINISH_GATE, refusal))])


def _last_tool_calling_message(state: State) -> AIMessage | None:
    """Find the AI message whose calls this turn is executing: the last one that made calls."""
    for message in reversed(state["messages"]):
        if isinstance(message, AIMessage) and message.tool_calls:
            return message
    return None


def _get_bound_tool_names(deps: _AgentDeps, state: State) -> set[str]:
    """Return the set of tool names currently bound to the model."""
    bound: set[str] = set()
    # retrieve_tools itself is always bound when enabled
    if deps.retrieve_tools is not None:
        bound.add(deps.retrieve_tools.name)
    # Tools selected via retrieve_tools
    for tool_id in state.get("selected_tool_ids", []):
        if tool_id in deps.tool_registry:
            bound.add(deps.tool_registry[tool_id].name)
    # Always-bound initial tools
    for tool_id in deps.initial_tool_ids or []:
        if tool_id in deps.tool_registry:
            bound.add(deps.tool_registry[tool_id].name)
    # Middleware tools (e.g. spawn_subagent, plan_tasks)
    bound.update(tool.name for tool in deps.middleware_tools)
    return bound


def _executable_calls(deps: _AgentDeps, state: State) -> list[ToolCall]:
    """Return the message's tool calls that the tools node will run, names canonicalized.

    Mutates each call's name in place when it maps to a bound tool, so the
    tools node's registry lookup hits the actual BaseTool. Separate from
    routing because the router and the approvals node's outgoing edge both
    need this same list.
    """
    last_message = _last_tool_calling_message(state)
    if last_message is None:
        return []
    bound_names = _get_bound_tool_names(deps, state)
    canonical_to_bound = canonical_tool_name_map(bound_names)
    runnable: list[ToolCall] = []
    for call in last_message.tool_calls:
        # Each has a node of its own.
        if call["name"] == FINISH_TASK_NAME:
            continue
        if deps.retrieve_tools is not None and call["name"] == deps.retrieve_tools.name:
            continue
        if call["name"] not in bound_names:
            canonical = canonical_to_bound.get(call["name"].replace("-", "_"))
            if canonical is None:
                continue
            call["name"] = canonical
        runnable.append(call)
    return runnable


def _dispatch_tools(deps: _AgentDeps, state: State) -> list[Send]:
    """Fan the message's calls out to the tools node, one task each.

    ToolCallWithContext carries the full state dict so ToolNode can do InjectedState
    injection. Each call becomes its own task, and a task that pauses for approval
    leaves its completed siblings alone — LangGraph persists their writes.
    """
    return [
        Send(
            "tools",
            ToolCallWithContext(__type="tool_call_with_context", tool_call=call, state=state),
        )
        for call in _executable_calls(deps, state)
    ]


def _should_continue(deps: _AgentDeps) -> Callable[..., str | Send | list[Send]]:
    def should_continue(
        state: State,
        config: RunnableConfig,
        *,
        store: BaseStore,  # noqa: ARG001 -- langgraph injects store positionally at graph-execution time
    ) -> str | Send | list[Send]:
        messages = state["messages"]
        last_message = messages[-1]
        # The executor (require_finish_to_end) ends only past the finish gate; comms, and a
        # winding-down run's report, end where they stop.
        gated = deps.require_finish_to_end and not agent_configurable(config).get("winding_down")
        if not isinstance(last_message, AIMessage) or not last_message.tool_calls:
            # A stop code answered in place of the model ends here: nothing is left to finish.
            if (
                gated
                and not _answered_by_a_stop(last_message)
                and (_owes_playbook_decision(state) or finish_gate(state) is not None)
            ):
                return NUDGE_CONTINUE_NODE
            return "end_graph_hooks" if deps.end_graph_hooks else END
        bound_names = _get_bound_tool_names(deps, state)
        canonical_to_bound = canonical_tool_name_map(bound_names)
        destinations: list[Send] = []
        unbound_calls: list[ToolCall] = []

        finish_calls: list[ToolCall] = [
            call for call in last_message.tool_calls if call.get("name") == FINISH_TASK_NAME
        ]
        if finish_calls:
            beside = len(finish_calls) < len(last_message.tool_calls)
            problem = finish_gate(state) if gated else None
            finish = Send(
                FINISH_TASK_NAME,
                FinishTaskInput(
                    calls=finish_calls, refusal=FINISH_BESIDE_OTHER_CALLS if beside else problem
                ),
            )
            if not beside:
                return finish
            if not _ends_after_its_actions(deps, state, last_message, config):
                destinations.append(finish)

        for call in last_message.tool_calls:
            if call["name"] == FINISH_TASK_NAME:
                continue
            if deps.retrieve_tools is not None and call["name"] == deps.retrieve_tools.name:
                destinations.append(Send("select_tools", [call]))
                continue
            if call["name"] not in bound_names and not canonical_to_bound.get(
                call["name"].replace("-", "_")
            ):
                unbound_calls.append(call)

        # One task for the whole message, before any tool: the approvals node
        # settles every HIL decision in its own superstep. Sending straight to
        # "tools" used to let an ungated call run beside one that paused.
        destinations.extend(_dispatch_tools(deps, state))

        if unbound_calls:
            destinations.append(Send(REJECT_UNBOUND_TOOLS_NODE, unbound_calls))

        return destinations

    return should_continue


def _answered_by_a_stop(message: AnyMessage) -> bool:
    return isinstance(message, AIMessage) and bool(
        message.response_metadata.get(STOP_ANSWER_METADATA_KEY)
    )


def _after_tools(deps: _AgentDeps, exit_node: str) -> Callable[[State, RunnableConfig], str]:
    """Route out of the tools node: to an ending called beside them, or one they are, else back to the model.

    Each call's task takes this route on its own, so an ending beside them is chosen by the
    step alone and judged in a node of its own, which sees every result. A turn-ending call
    that failed, or a hand-off leaving open work, goes back to the model to handle it.
    """

    def route(state: State, config: RunnableConfig) -> str:
        message = _last_tool_calling_message(state)
        if message is None:
            return "agent"
        if _ends_after_its_actions(deps, state, message, config):
            return FINISH_AFTER_ACTIONS_NODE
        if deps.turn_ending is None or deps.turn_ending(message, config) is None:
            return "agent"
        call_ids = {call["id"] for call in message.tool_calls}
        handed_off = any(call["name"] == CALL_EXECUTOR_NAME for call in message.tool_calls)
        failed = any(
            isinstance(result, ToolMessage)
            and result.tool_call_id in call_ids
            and tool_call_failed(result)
            for result in state["messages"]
        )
        still_owing = handed_off and has_open_work(config)
        return "agent" if failed or still_owing else exit_node

    return route


def _tool_node(deps: _AgentDeps) -> DynamicToolNode:
    return DynamicToolNode(
        deps.tool_registry,
        middleware_executor=deps.middleware_executor,
        middleware_tools=deps.middleware_tools,
    )


def _wire_edges(builder: StateGraph[State], deps: _AgentDeps) -> None:  # ty: ignore[invalid-type-arguments]  # langgraph's state bound names dunder keys ty does not see on a TypedDict
    retrieve_enabled = deps.retrieve_tools is not None

    path_map = ["tools", FINISH_TASK_NAME, REJECT_UNBOUND_TOOLS_NODE, END]
    if retrieve_enabled:
        path_map.insert(0, "select_tools")
    if deps.require_finish_to_end:
        builder.add_node(
            NUDGE_CONTINUE_NODE,
            # Sync-only: the node ignores state and just emits the nudge, and
            # RunnableCallable runs a sync func on ainvoke when no async twin
            # is given — the twin was a pass-through with nothing to add.
            RunnableCallable(nudge_continue_node),
        )
        builder.add_edge(NUDGE_CONTINUE_NODE, "agent")
        path_map.append(NUDGE_CONTINUE_NODE)
    if deps.end_graph_hooks:
        builder.add_node("end_graph_hooks", _end_graph_hooks_node(deps.end_graph_hooks))
        builder.add_edge("end_graph_hooks", END)
        path_map.append("end_graph_hooks")

    builder.add_conditional_edges(
        "agent",
        _should_continue(deps),
        path_map=path_map,
    )

    exit_node = "end_graph_hooks" if deps.end_graph_hooks else END
    builder.add_conditional_edges(
        "tools",
        _after_tools(deps, exit_node),
        path_map=["agent", FINISH_AFTER_ACTIONS_NODE, exit_node],
    )
    nudges = [NUDGE_CONTINUE_NODE] if deps.require_finish_to_end else []
    for node in (FINISH_TASK_NAME, FINISH_AFTER_ACTIONS_NODE):
        builder.add_conditional_edges(
            node,
            _after_finish_task(
                exit_node, nudges=deps.require_finish_to_end, turn_ending=deps.turn_ending
            ),
            path_map=["agent", *nudges, exit_node],
        )
    builder.add_edge(REJECT_UNBOUND_TOOLS_NODE, "agent")
    if retrieve_enabled:
        builder.add_edge("select_tools", "agent")


def create_agent(
    llm: LanguageModelLike,
    tool_registry: Mapping[str, BaseTool],
    *,
    tools_config: ToolRetrievalConfig | None = None,
    hooks_config: HookConfig | None = None,
    agent_config: AgentConfig | None = None,
) -> StateGraph[State]:  # ty: ignore[invalid-type-arguments]  # langgraph's state bound names dunder keys ty does not see on a TypedDict
    """Create a ReAct agent that starts with only a tool-retrieval tool and binds retrieved tools as it runs.

    hooks_config.require_finish_to_end nudges-and-loops instead of ending early
    on an unfinished plain-text reply; comms_agent string replies are stored
    with their message breaks normalized.
    """
    tools = tools_config or ToolRetrievalConfig()
    hooks = hooks_config or HookConfig()
    agent_cfg = agent_config or AgentConfig()

    middleware_executor, middleware_tools = _extract_middleware(agent_cfg.middleware)
    retrieve_tools, store_arg = _build_retrieve_tools(tools)

    deps = _AgentDeps(
        llm=llm,
        tool_registry=tool_registry,
        agent_name=agent_cfg.agent_name,
        middleware_executor=middleware_executor,
        middleware_tools=middleware_tools,
        retrieve_tools=retrieve_tools,
        store_arg=store_arg,
        retrieve_tools_function=tools.retrieve_tools_function,
        retrieve_tools_coroutine=tools.retrieve_tools_coroutine,
        initial_tool_ids=tools.initial_tool_ids,
        pre_model_hooks=hooks.pre_model_hooks,
        end_graph_hooks=hooks.end_graph_hooks,
        require_finish_to_end=hooks.require_finish_to_end,
        turn_ending=hooks.turn_ending,
    )

    builder = StateGraph(State, context_schema=agent_cfg.context_schema)  # ty: ignore[invalid-argument-type]  # langgraph's state bound names dunder keys ty does not see on a TypedDict

    builder.set_entry_point("agent")
    builder.add_node("agent", _model_node(deps))
    if retrieve_tools is not None:
        # Tool retrieval is a pure read, so the default retry predicate is
        # safe. The tools node has NO retry policy: an exception it raises comes
        # from a tool that may have run, and retrying could double-execute a side effect.
        builder.add_node(
            "select_tools",
            _select_tools_node(deps),
            retry_policy=RetryPolicy(),
        )
    builder.add_node("tools", _tool_node(deps))
    builder.add_node(
        FINISH_TASK_NAME,
        RunnableCallable(finish_task_node, afinish_task_node),
    )
    builder.add_node(FINISH_AFTER_ACTIONS_NODE, _finish_after_actions_node(deps))
    # No explicit name: langgraph takes it from the callable, which is already
    # REJECT_UNBOUND_TOOLS_NODE. Passing it again would be the same string in a
    # fifth place with nothing keeping the copies in step.
    builder.add_node(RunnableCallable(reject_unbound_tools, areject_unbound_tools))

    _wire_edges(builder, deps)

    return builder
