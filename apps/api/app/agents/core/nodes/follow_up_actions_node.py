"""Follow-up actions node: suggests contextual follow-up actions.

From conversation context and tool usage.
"""

import re
import time
from typing import TypedDict, cast

from langchain_core.messages import (
    AIMessage,
    AnyMessage,
    HumanMessage,
    SystemMessage,
    ToolCall,
    ToolMessage,
)
from langchain_core.runnables import RunnableConfig
from langgraph.store.base import BaseStore
from langgraph.types import StreamWriter
from pydantic import BaseModel, Field

from app.agents.context.slots import is_gaia_authored_note
from app.agents.core.integration_capabilities import get_user_integration_capabilities
from app.agents.llm.client import StructuredCallOptions, ainvoke_structured
from app.agents.llm.multimodal import extract_text_content
from app.constants.chat import UI_SOURCES, ConversationSource
from app.constants.general import CALL_EXECUTOR_NAME
from app.constants.llm import FOLLOW_UP_ACTIONS_TIMEOUT_SECONDS, ReasoningLevel
from app.constants.log_tags import LogTag
from app.db.repositories.conversations import conversation_repository
from app.models.agent_models import (
    config_agent_name,
    current_stream_writer,
    read_agent_configurable,
)
from app.models.stream_events import MainResponseCompleteFrame
from app.override.langgraph_bigtool.utils import State
from app.services.latency_metrics import observe_graph_node
from app.templates.docstrings.follow_up_actions_tool_docs import (
    SUGGEST_FOLLOW_UP_ACTIONS,
)
from shared.py.wide_events import log


class FollowUpActions(BaseModel):
    """Data structure for follow-up action suggestions."""

    actions: list[str] = Field(
        description="Array of 2-4 follow-up action suggestions for the user. Each action should be clear, actionable, contextually relevant, and short (aim under ~30 characters)."
    )


# How many trailing conversation messages to scan for already-shown suggestions.
_PREVIOUS_ACTIONS_MESSAGE_WINDOW = 10
_CORE_CAPABILITIES = (
    "Todos, Reminders, Workflows, Memory, Web Search, Weather, Workspace Files, Browser"
)


async def generate_follow_up_actions(
    context_text: str,
    user_id: str | None,
    config: RunnableConfig,
    *,
    conversation_id: str | None,
) -> list[str]:
    """Generate 2-4 contextual follow-up suggestions from conversation context.

    Returns an empty list on any failure (never raises), logged at error level:
    suggestions are optional and must never cost the user the turn's answer.
    """
    try:
        if user_id:
            caps = await get_user_integration_capabilities(user_id)
            connected_apps = sorted({cap.name for cap in caps.capabilities.values()})
            apps_line = ", ".join(connected_apps) if connected_apps else "none"
        else:
            apps_line = "none"

        # Suggestions already shown in this conversation's recent messages, so
        # the generator can avoid repeating them and detect suggestion fatigue.
        previous_actions = (
            await conversation_repository.get_recent_follow_up_actions(
                user_id, conversation_id, window=_PREVIOUS_ACTIONS_MESSAGE_WINDOW
            )
            if user_id and conversation_id
            else []
        )

        # STATIC prompt prefix (the system message) + DYNAMIC per-user/per-turn
        # context. Passing compact display names (never raw tool slugs) keeps this
        # call tiny and stops leaking internal slugs into suggestions.
        dynamic_context = (
            f"Connected apps: {apps_line}\n"
            f"Core capabilities: {_CORE_CAPABILITIES}\n"
            f"Previously suggested actions (already shown to the user): {previous_actions}\n"
            f"Context: {context_text}"
        )

        result = await ainvoke_structured(
            FollowUpActions,
            [
                SystemMessage(content=SUGGEST_FOLLOW_UP_ACTIONS),
                # Human role: DeepSeek v4.1 Flash emits empty replies (no tool call)
                # on [System, System] with tool_choice="auto".
                HumanMessage(content=dynamic_context),
            ],
            label="follow_up_actions",
            options=StructuredCallOptions(
                timeout=FOLLOW_UP_ACTIONS_TIMEOUT_SECONDS,
                reasoning=ReasoningLevel.OFF,
            ),
            config=cast(
                RunnableConfig,
                {
                    **config,
                    "silent": True,  # top-level flag
                    # Canonical location messages-stream consumers read
                    # (metadata.get("silent")); without it this call's tokens
                    # leak into the assistant response. See memory/extraction.py.
                    "metadata": {**config.get("metadata", {}), "silent": True},
                },
            ),
        )
        return result.actions or []
    except Exception as e:
        log.error(
            f"{LogTag.AGENT} Follow-up action generation failed",
            user_id=user_id,
            error=str(e),
            error_type=type(e).__name__,
        )
        return []


async def follow_up_actions_node(state: State, config: RunnableConfig, store: BaseStore) -> State:  # noqa: ARG001 -- execute_hooks() passes state/config/store positionally
    """Analyze conversation context and stream relevant follow-up actions (timed)."""
    start = time.perf_counter()
    try:
        return await _follow_up_actions(state, config)
    finally:
        observe_graph_node(
            time.perf_counter() - start,
            node="follow_up_actions",
            agent=config_agent_name(config),
        )


async def _follow_up_actions(state: State, config: RunnableConfig) -> State:
    """Analyze conversation context and stream relevant follow-up actions.

    Follow-up actions are streamed, not stored in state.
    """
    # A background turn (a workflow, the day-zero hello) has no one reading its stream.
    if read_agent_configurable(config).execution_mode == "background":
        return state
    # Send completion marker as soon as follow-up actions start
    writer = current_stream_writer()
    try:
        writer(MainResponseCompleteFrame(main_response_complete=True).model_dump(exclude_none=True))
    except Exception as write_error:
        # Stream is closed (user disconnected), no need to continue
        log.debug(
            f"{LogTag.AGENT} Stream already closed when sending completion marker",
            error_type=type(write_error).__name__,
        )
        return state

    # GAIA's own notes are not part of the exchange the user is having.
    messages = [m for m in state.get("messages", []) if not is_gaia_authored_note(m)]

    # When delegated to a background executor, it produces the user-visible
    # answer separately with its own follow-ups; emitting here would attach
    # to the intermediate ack, which flashes then vanishes.
    if _delegated_to_executor(messages):
        log.debug(f"{LogTag.AGENT} Skipping comms follow-ups: turn delegated to executor")
        return state

    configurable = read_agent_configurable(config)
    source = ConversationSource.coerce(configurable.conversation_source)
    # Skip a report no one asked for, a channel with nothing to tap, and a thread too short
    # for meaningful suggestions.
    if (
        configurable.reports_automation
        or (source is not None and source not in UI_SOURCES)
        or len(messages) < 2
        or _skip_for_reply_shape(messages)
    ):
        _safe_write_actions(writer, [])
        return state

    user_id = configurable.user_id
    recent_messages = messages[-4:] if len(messages) > 4 else messages

    log.set(
        follow_up_actions={
            "recent_message_count": len(recent_messages),
            "user_id": user_id,
        }
    )

    actions = await generate_follow_up_actions(
        _pretty_print_messages(recent_messages),
        user_id,
        config,
        conversation_id=configurable.conversation_id,
    )
    _safe_write_actions(writer, actions)
    return state


_ONE_LINE_CONFIRMATION_MAX_CHARS = 120
_ONE_LINE_CONFIRMATION_RE = re.compile(
    r"^(?:added|created|deleted|removed|cleared|completed|marked|checked off|unchecked|reopened|"
    r"updated|renamed|paused|resumed|cancelled|canceled|set|saved|done|reminder|scheduled|"
    r"rescheduled|snoozed|archived|moved|logged|noted|booked|drafted|remembered|forgotten|"
    r"unsubscribed|muted|unmuted|i've (?:added|created|deleted|removed|cleared|completed|"
    r"marked|checked off|updated|renamed|paused|resumed|cancelled|canceled|set|saved|"
    r"scheduled|rescheduled|archived|moved|logged|noted|booked|drafted|remembered|forgotten)|"
    r"you have \d+|there are \d+|no (?:open|incomplete|overdue|matching|unread)|"
    r"all set|got it|sorry|i can't|i cannot|i don't have)\b",
    re.IGNORECASE,
)


class _NarratorResponseMetadata(TypedDict, total=False):
    comms_narrator: object


def _skip_for_reply_shape(messages: list[AnyMessage]) -> bool:
    """Skip follow-up chips on Tier-A fast confirmations and terse 1-line CRUD confirmations."""
    last_ai = next((m for m in reversed(messages) if isinstance(m, AIMessage)), None)
    if last_ai is None:
        return False
    metadata: _NarratorResponseMetadata = cast(_NarratorResponseMetadata, last_ai.response_metadata)
    if metadata.get("comms_narrator") == "fast_path":
        return True
    text = extract_text_content(last_ai.content).strip()
    if not text or text.endswith("?"):
        return False
    return (
        len(text) <= _ONE_LINE_CONFIRMATION_MAX_CHARS
        and "\n" not in text
        and bool(_ONE_LINE_CONFIRMATION_RE.search(text))
    )


def _safe_write_actions(writer: StreamWriter, actions: list[str]) -> None:
    """Stream follow-up actions, swallowing closed-stream errors."""
    try:
        writer({"follow_up_actions": actions})
    except Exception as e:
        log.debug(
            f"{LogTag.AGENT} Stream closed when sending follow-up actions",
            error_type=type(e).__name__,
        )


def _delegated_to_executor(messages: list[AnyMessage]) -> bool:
    """Return whether the current turn invoked the call_executor tool.

    Scoped to messages after the last human turn so a delegation from an
    earlier turn doesn't suppress follow-ups on a later, non-delegating turn.
    """
    last_human = -1
    for i in range(len(messages) - 1, -1, -1):
        if isinstance(messages[i], HumanMessage):
            last_human = i
            break

    call: ToolCall
    for message in messages[last_human + 1 :]:
        if not isinstance(message, AIMessage):
            continue
        for call in message.tool_calls:
            if call["name"] == CALL_EXECUTOR_NAME:
                return True
    return False


# Bounded follow-up context: an uncapped executor result (up to 64k) once
# flowed verbatim into the request (measured: 65k-token follow-up, ~2% cache
# hit). The NEWEST exchange is what follow-ups react to, so the cap keeps the tail.
_FOLLOW_UP_CONTEXT_MAX_CHARS = 1_800


def _pretty_print_messages(messages: list[AnyMessage], ignore_system_messages: bool = True) -> str:
    pretty = ""
    for message in messages:
        if ignore_system_messages and isinstance(message, SystemMessage):
            continue
        if isinstance(message, ToolMessage):
            continue
        if isinstance(message, AIMessage) and not extract_text_content(message.content).strip():
            continue
        pretty += message.pretty_repr()
    # No length guard: slicing the tail of a shorter string already returns it
    # whole, so the branch only added a boundary nothing can observe.
    return pretty[-_FOLLOW_UP_CONTEXT_MAX_CHARS:]
