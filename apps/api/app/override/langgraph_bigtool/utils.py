"""Helper functions for LangGraph bigtool tool selection formatting and type definitions."""

from collections.abc import Mapping, Sequence
from typing import Annotated, Final, NotRequired, TypedDict, TypeVar, cast

from langchain_core.messages import (
    AnyMessage,
    BaseMessage,
    MessageLikeRepresentation,
    RemoveMessage,
    ToolCall,
    ToolMessage,
    convert_to_messages,
)
from langchain_core.tools import BaseTool
from langgraph.channels.delta import DeltaChannel
from langgraph.graph.message import (
    REMOVE_ALL_MESSAGES,
    Messages,
    _messages_delta_reducer,
)
from langgraph.managed import RemainingSteps
from langgraph_bigtool.graph import _add_new

from app.agents.tools.todo_tools import Todo
from app.constants.llm import MESSAGES_SNAPSHOT_FREQUENCY

_ItemT = TypeVar("_ItemT")


def _replace_todos(_left: list[_ItemT], right: list[_ItemT]) -> list[_ItemT]:
    """Last-write-wins reducer for the todos and work_log channels."""
    return right


def _replace_placements(_left: dict[str, str], right: dict[str, str]) -> dict[str, str]:
    """Last-write-wins reducer for tool_placements, whose one writer is the model node."""
    return right


def _is_remove_all(message: BaseMessage) -> bool:
    return isinstance(message, RemoveMessage) and message.id == REMOVE_ALL_MESSAGES


def messages_delta_reducer(state: list[AnyMessage], writes: Sequence[Messages]) -> list[AnyMessage]:
    """Wrap LangGraph's messages reducer to also collapse a REMOVE_ALL_MESSAGES tombstone.

    Upstream passes that tombstone through unconsumed, which providers reject.
    Consuming it in stream order (not by scanning for the last one) keeps the
    reducer batching-invariant, as DeltaChannel requires. Writes is Messages,
    not list[AnyMessage], because RemoveMessage isn't in that union.
    """
    flat: list[MessageLikeRepresentation] = []
    for write in writes:
        # A non-list write is one message, tuples included: ("human", "hi") is a
        # single message-like, and extending it would split it into two.
        if isinstance(write, list):
            flat.extend(write)
        else:
            flat.append(write)
    # Coerce first so a sentinel that arrived in raw dict form (HTTP-driven
    # input, a deserialized checkpoint blob) is recognised as one.
    coerced: list[BaseMessage] = convert_to_messages(flat)

    kept: list[BaseMessage] = []
    current = state
    for message in coerced:
        if _is_remove_all(message):
            current = []
            kept = []
            continue
        kept.append(message)
    # The stock reducer is annotated `list[AnyMessage]` but genuinely handles
    # targeted `RemoveMessage` tombstones, which that union excludes.
    return _messages_delta_reducer(current, [cast("list[AnyMessage]", kept)])  # ty: ignore[disjoint-cast]  # its annotation leaves out RemoveMessage, which it handles


class WorkRecord(TypedDict):
    """A successful work call a fold took out of the thread: the review counts it, a repeat reads it."""

    #: The id of the request message the call worked toward.
    request_id: str | None
    call: ToolCall
    #: Its result as the thread held it (a spilled result is its stub and file path).
    result: str
    #: The tool's structured artifact, when it returned one a repeat can reuse.
    artifact: NotRequired[object | None]
    #: Whether the original result carried inline media a text-only replay cannot restore.
    has_media: NotRequired[bool]


class _StateMessages(TypedDict):
    """The one channel every run starts with."""

    # DeltaChannel replaces MessagesState's full-snapshot add_messages channel:
    # a full snapshot re-serializes on every checkpoint (O(N^2) storage — one
    # runaway thread hit 17 GB). messages_delta_reducer adapts to its batch contract.
    messages: Annotated[
        list[AnyMessage],
        DeltaChannel(
            reducer=messages_delta_reducer, snapshot_frequency=MESSAGES_SNAPSHOT_FREQUENCY
        ),
    ]


class State(_StateMessages, total=False):
    """The agent graph's channels; one no node has written yet is absent."""

    selected_tool_ids: Annotated[list[str], _add_new]
    # Name of each tool loaded mid-run -> id of the thread message it was first offered after
    # (create_agent._place_loaded_tools), so every later request offers it at the same place.
    tool_placements: Annotated[dict[str, str], _replace_placements]
    todos: Annotated[list[Todo], _replace_todos]
    # The running request's successful work calls a fold took out of messages
    # (WorkRecord), so the outcome review still counts them.
    work_log: Annotated[list[WorkRecord], _replace_todos]
    # Integrations the run was handed before it began, which its first step activates; the
    # run's input sets it, so a later run on the same thread opens with its own.
    opens_with: list[str]
    intent: str | None
    integration_usernames: dict[str, str]
    # Message ids summarization never folds; comms sets its open requests each run.
    verbatim_message_ids: list[str]
    # LangGraph-managed countdown of supersteps left before the recursion
    # limit. acall_model reads it to warn the model to wrap up before the
    # hard GraphRecursionError.
    remaining_steps: RemainingSteps


#: State's managed countdown: LangGraph injects it into node input but it is no
#: channel, so a node update must never write it back.
REMAINING_STEPS_KEY: Final = "remaining_steps"


# In-memory relay from `manage_system_prompts_node` to the model node, which
# tombstones the relayed ids out of the checkpoint. Overwritten each hook pass
# and popped before the node's update — never a state channel.
PRUNED_MESSAGE_IDS_KEY = "_pruned_message_ids"


def pop_pruned_tombstones(state: State) -> list[RemoveMessage]:
    """Pop PRUNED_MESSAGE_IDS_KEY and return its ids as RemoveMessage tombstones."""
    raw = cast("dict[str, object]", state).pop(PRUNED_MESSAGE_IDS_KEY, None)
    if raw is None:
        # Absent is fine: the hook may not have run this call.
        return []
    if not isinstance(raw, list) or not all(isinstance(item, str) for item in raw):
        raise TypeError(f"{PRUNED_MESSAGE_IDS_KEY} must be list[str], got {type(raw).__name__}")
    pruned_ids = cast("list[str]", raw)
    return [RemoveMessage(id=message_id) for message_id in pruned_ids]


# In-memory relay from a pre-model hook to the model node (same reason as
# PRUNED_MESSAGE_IDS_KEY): a hook's return shapes one model call then is discarded,
# so a message pulled in from outside the graph would show once and be lost.
INJECTED_MESSAGES_KEY = "_injected_messages"

#: Graph node that sends a stopped agent back to work; the stop it answers was not the end.
NUDGE_CONTINUE_NODE = "nudge_continue"


def pop_injected_messages(state: State) -> list[AnyMessage]:
    """Pop INJECTED_MESSAGES_KEY so the model node can commit its contents."""
    raw = cast("dict[str, object]", state).pop(INJECTED_MESSAGES_KEY, None)
    if raw is None:
        # Absent is fine: the hook may not have run this call.
        return []
    if not isinstance(raw, list):
        raise TypeError(f"{INJECTED_MESSAGES_KEY} must be a list, got {type(raw).__name__}")
    return cast("list[AnyMessage]", raw)  # pragma: no mutate — cast is identity at runtime


class RetrieveToolsResult(TypedDict):
    """Result from retrieve_tools function."""

    tools_to_bind: list[str]
    response: list[str]
    # Rendered block shown to the model instead of the bare name list.
    response_text: NotRequired[str]


def dedupe_str_list(items: Sequence[str]) -> list[str]:
    """Deduplicate strings while preserving first-seen order."""
    return list(dict.fromkeys(items))


def _tool_binding_key(tool: BaseTool) -> tuple[str, str | int]:
    """Build a stable key for tool binding de-duplication."""
    return ("name", tool.name)


def dedupe_tool_bindings(tools: Sequence[BaseTool]) -> list[BaseTool]:
    """Deduplicate tools for model binding while preserving order."""
    seen: set[tuple[str, str | int]] = set()
    deduped: list[BaseTool] = []
    for tool in tools:
        key = _tool_binding_key(tool)
        if key in seen:
            continue
        seen.add(key)
        deduped.append(tool)
    return deduped


def format_selected_tools(
    selected_tools: Mapping[str, Sequence[str]],
    tool_registry: Mapping[str, BaseTool],
    response_texts: dict[str, str] | None = None,
) -> tuple[list[ToolMessage], list[str]]:
    """Format selected tools into a ToolMessage, tolerating ids not in the registry (e.g. subagent: prefixed).

    Uses response_texts verbatim when present, skipping the rendered tool_names list.
    """
    tool_messages = []
    tool_ids = []

    for tool_call_id, batch in selected_tools.items():
        if response_texts and (rendered := response_texts.get(tool_call_id)):
            tool_messages.append(ToolMessage(rendered, tool_call_id=tool_call_id))
            tool_ids.extend(batch)
            continue
        tool_names = []
        for result in batch:
            # Handle tools that exist in registry
            if result in tool_registry:
                if isinstance(tool_registry[result], BaseTool):
                    tool_names.append(tool_registry[result].name)
                else:
                    tool_names.append(getattr(tool_registry[result], "__name__", result))
            else:
                # Handle tools not in registry (e.g., subagent: prefixed)
                tool_names.append(result)

        tool_messages.append(
            ToolMessage(f"Available tools: {tool_names}", tool_call_id=tool_call_id)
        )
        tool_ids.extend(batch)

    return tool_messages, tool_ids
