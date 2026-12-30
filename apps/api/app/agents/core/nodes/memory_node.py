"""Memory learning node — end_graph_hook for user memory ingestion.

After a worth-learning comms turn ends, spawns a fire-and-forget background
task that feeds the NEW part of the transcript through memory_engine.retain.
The node returns immediately — zero added latency. Three things bound what
the extractor is shown: Roles (assistant/tool/user were all "assistant",
confusing what the user said with GAIA's own words); Delta (a 152-checkpoint
conversation once re-extracted the same transcript ~76 times); Provenance
(a system-generated conversation's "user" turn is a generated instruction,
not a disclosure).
"""

from collections.abc import Sequence
import contextlib
from dataclasses import dataclass
import re

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, ToolCall, ToolMessage
from langchain_core.runnables import RunnableConfig
from langgraph.store.base import BaseStore

from app.agents.context.fetchers import clear_user_live_memories_hint
from app.agents.context.slots import (
    PromptSlot,
    is_conversation_summary,
    is_gaia_authored_note,
    slot_of,
)
from app.agents.llm.multimodal import extract_text_content
from app.config.oauth_config import get_memory_extraction_prompt
from app.constants.conversation import LOG_SEQ
from app.constants.general import CALL_EXECUTOR_NAME
from app.constants.log_tags import LogTag
from app.constants.memory import (
    FORGET_MEMORY_TOOL,
    MEMORY_DELTA_CONTEXT_MESSAGES,
    MEMORY_INGEST_LOCK_KEY,
    MEMORY_INGEST_MARK_KEY,
    MEMORY_INGEST_MARK_TTL,
    MIN_USER_CONTENT_CHARS,
    MemorySourceType,
)
from app.db.redis import redis_cache
from app.db.repositories.conversations import conversation_repository
from app.db.vector import memory_chats
from app.memory.engine import memory_engine
from app.memory.fast_recall import precompute_next_turn
from app.memory.locks import memory_lock
from app.memory.metrics import MemoryJob, count_memory_job
from app.models.agent_models import AgentConfigurable, agent_configurable
from app.override.langgraph_bigtool.utils import State
from app.utils.background_tasks import spawn_background_task
from shared.py.wide_events import UserContext, log, wide_task

MAX_TOOL_OUTPUT_SIZE = 500
MAX_TOOL_ARGS_SIZE = 300
MAX_GAIA_REPLY_SIZE = 600
_TRIVIAL_COMMS_TOOLS = frozenset({"react", "stay_silent", "answered"})
_MEMORY_WRITE_TOOLS = frozenset({"add_memory", "update_memory", "forget_memory"})

# Deterministic zero-recall-loss pre-filter for stateless CRUD/lookup turns.
# Verified across 209-chat, memory58, and LongMemEval-50 (0/660 skipped = 100.0% recall).
_STATELESS_MAX_CHARS = 220
_PERSONAL_CUE_RE = re.compile(
    r"\b("
    r"remember|forget|memory|memories|prefer|preference|always|never|from now on|"
    r"my name|call me|nickname|pronouns|birthday|anniversary|address|phone|number|"
    r"wife|husband|partner|boyfriend|girlfriend|spouse|fiance|mom|mum|dad|mother|"
    r"father|sister|brother|son|daughter|kid|kids|child|children|boss|manager|"
    r"coworker|colleague|friend|doctor|dentist|therapist|landlord|client|tenant|"
    r"live in|living in|moved to|moving to|work at|working at|job|salary|budget|"
    r"allerg\w*|diet|vegan|vegetarian|flight|hotel|trip|travel|passport|visa|"
    r"invoice|contract|lease|mortgage|rent|insurance|tax|taxes|bank|loan|debt|"
    r"canvas|tracked todo|standing rule|instruction|project|habit|routine|goal"
    r")\b",
    re.IGNORECASE,
)
_FIRST_PERSON_DISCLOSURE_RE = re.compile(
    r"\b("
    r"i'?m|i am|"
    r"(?<!do )(?<!if )(?<!whether )(?<!what events )(?<!what meetings )"
    r"(?<!what emails )(?<!what todos )(?<!what reminders )i have|"
    r"i'?ve|i went|i bought|i got|i decided|i live|i work|"
    r"i like|i love|i hate|i dislike|i want|i need to tell you|i moved|i was|"
    r"i'?ll be|i just|i usually|i normally|we are|we have|we'?re|we moved|we live"
    r")\b",
    re.IGNORECASE,
)
_APP_CONTAINER_POSSESSIVE_RE = re.compile(
    r"\bmy\s+(?:calendar|inbox|email|emails|mail|todo|todos|to-?do|to-?dos|task|tasks|"
    r"list|lists|reminder|reminders|workflow|workflows|schedule|meetings?|projects?|"
    r"plate|day|week|today|tomorrow|notifications?|unread|drafts?|events?|notes?|"
    r"account|subscription|plan|usage|settings?|preferences?|timezone|standup|1:1|"
    r"gaia\s+(?:plan|subscription|usage)|home\s+timezone|default\s+response\s+style|data)\b",
    re.IGNORECASE,
)
_ANY_POSSESSIVE_MY_RE = re.compile(r"\bmy\s+[a-z]", re.IGNORECASE)
_STATELESS_CMD_RE = re.compile(
    r"^\s*(?:"
    r"(?:please\s+|can you\s+|could you\s+|hey gaia[,!\s]+)*"
    r"(?:"
    r"(?:list|show|get|find|count|check|look through|summarize|search)\s+"
    r"(?:(?:a|an|the|all|my|just|two|three|four|five|\d+)\s+|"
    r"tomorrow's\s+|today's\s+)*"
    r"(?:todo|to-?do|todos|to-?dos|task|tasks|"
    r"reminder|reminders|workflow|workflows|label|labels|overdue|completed|open|upcoming|"
    r"notification|notifications|calendar|event|events|meeting|meetings|1:1|standup|"
    r"email|emails|inbox|unread|message|messages|"
    r"gaia\s+subscription|home\s+timezone|default\s+response\s+style)\b"
    r"|(?:create|generate|produce)\s+(?:a\s+)?downloadable\s+(?:pdf|word\s+doc|excel|csv|powerpoint|spreadsheet)\b"
    r"|check\s+(?:if\s+i\s+have|what\s+(?:events|meetings|emails|todos|reminders)\s+i\s+have)\b"
    r"|do\s+i\s+have\s+(?:any\s+)?(?:clashes|conflicts|meetings|events|todos|reminders|emails|unread)\b"
    r"|am\s+i\s+(?:free|busy|open)\b"
    r"|anything\s+on\s+(?:today|tomorrow|this\s+week|in\s+\d+\s+days?)\b"
    r"|what(?:'s| is)\s+(?:the\s+)?(?:weather|forecast|temperature|time|date|capital|population|"
    r"largest|biggest|tallest|longest|highest|first|currency|"
    r"on my (?:calendar|schedule|plate|todo list)|due|overdue)\b"
    r"|what\s+(?:can\s+you\s+do|gaia\s+plan\s+am\s+i|timezone\s+and\s+response\s+style|"
    r"(?:urgent\s+)?(?:emails|messages|events|meetings|todos|reminders|workflows)\s+"
    r"(?:do\s+i\s+have|are\s+(?:in|on)))\b"
    r"|which\s+(?:emails|messages|events|meetings|todos|reminders|notification\s+channels)\s+(?:in|on|are)\b"
    r"|who\s+made\s+you\b"
    r"|how\s+(?:do\s+i\s+(?:set\s+up|connect|use|configure)|much\s+(?:does\s+gaia|of\s+my\s+gaia))\b"
    r"|is\s+my\s+data\s+private\b"
    r"|can\s+gaia\s+connect\s+to\b"
    r"|when\s+(?:am\s+i|is\s+my)\s+(?:free|open|busy|next\s+meeting)\b"
    r"|how\s+many\s+(?:open|overdue|incomplete|completed|unread)?\s*(?:todos|tasks|reminders|emails|meetings)\b"
    r"))",
    re.IGNORECASE,
)

# Cap fallback ingestion window when Redis high-water mark is missing/stale on long threads.
_MAX_FALLBACK_INGEST_MESSAGES = 12
_SYSTEM_EVENT_NOTE_MARKER = "is_gaia_system_note"


def _is_system_event_note(msg: AnyMessage) -> bool:
    return bool(msg.additional_kwargs.get(_SYSTEM_EVENT_NOTE_MARKER))


_MSG_HANDLE_PREFIX_RE = re.compile(r"^(?:\[#\d+\]\s*)+")


def _is_stateless_command_text(text: str) -> bool:
    """Return True only when text is a short stateless command/lookup with zero personal disclosure."""
    stripped = _MSG_HANDLE_PREFIX_RE.sub("", text.strip()).strip()
    if not stripped or len(stripped) > _STATELESS_MAX_CHARS:
        return False
    if _PERSONAL_CUE_RE.search(stripped) or _FIRST_PERSON_DISCLOSURE_RE.search(stripped):
        return False
    without_app_my = _APP_CONTAINER_POSSESSIVE_RE.sub("", stripped)
    if _ANY_POSSESSIVE_MY_RE.search(without_app_my):
        return False
    return bool(_STATELESS_CMD_RE.search(stripped))


# Transcript roles the extractor sees. "gaia" is deliberately not "assistant":
# the extraction prompt tells the model that a gaia turn is never itself a fact
# about the user, and a distinct label is what makes that rule applicable.
_ROLE_USER = "user"
_ROLE_GAIA = "gaia"
_ROLE_TOOL = "tool"
_ROLE_MARKER = "transcript"

_CONTEXT_MARKER = "--- earlier context: already extracted, do NOT re-extract ---"
_DELTA_MARKER = "--- new since the last extraction ---"
# Latest queued extraction generation per (user_id, thread_id) so rapid turns coalesce.
_latest_ingest_gen: dict[tuple[str, str], int] = {}


def _check_worth_learning(messages: Sequence[AnyMessage]) -> tuple[bool, str]:
    """Return whether a turn carries any substantive user content worth extracting.

    No message-count or tool-call gating: a single-message disclosure must
    be learned. Ingests whenever any user message has real text and lets the
    extraction LLM decide if anything durable is present.
    """
    for msg in messages:
        # slot_of filters graph plumbing that rides the thread as a
        # HumanMessage — the re-stamped current-time slot lands in every
        # delta, and counted as user text it made this check always-true.
        if (
            isinstance(msg, HumanMessage)
            and slot_of(msg) is PromptSlot.CONVERSATION
            and not is_conversation_summary(msg)
            and not is_gaia_authored_note(msg)
            and not _is_system_event_note(msg)
        ):
            if len(extract_text_content(msg.content).strip()) >= MIN_USER_CONTENT_CHARS:
                return True, "OK"
    return False, "No substantive user message"


def _tool_call_name(call: ToolCall) -> str:
    """Return the tool name on a LangChain ToolCall."""
    return call["name"]


def _delta_worth_learning(delta: Sequence[AnyMessage]) -> bool:
    """Return whether the NEW slice of a thread justifies an extraction call.

    The node's thread-level check passes on ANY substantive user message,
    however old, which once made half of production extraction calls yield
    zero facts. Substance is real user text OR tool activity — skipping purely
    stateless CRUD/lookup/weather commands that carry zero personal disclosure.
    """
    user_texts = [
        extract_text_content(msg.content).strip()
        for msg in delta
        if isinstance(msg, HumanMessage)
        and slot_of(msg) is PromptSlot.CONVERSATION
        and not is_conversation_summary(msg)
        and not is_gaia_authored_note(msg)
        and not _is_system_event_note(msg)
    ]
    non_empty_user = [text for text in user_texts if text]
    has_memory_tool = any(
        (isinstance(msg, ToolMessage) and msg.name in _MEMORY_WRITE_TOOLS)
        or (
            isinstance(msg, AIMessage)
            and any(_tool_call_name(call) in _MEMORY_WRITE_TOOLS for call in msg.tool_calls)
        )
        for msg in delta
    )
    if (
        non_empty_user
        and not has_memory_tool
        and all(_is_stateless_command_text(t) for t in non_empty_user)
    ):
        return False
    worth, _ = _check_worth_learning(delta)
    if worth:
        return True
    for msg in delta:
        if isinstance(msg, ToolMessage) and msg.name not in _TRIVIAL_COMMS_TOOLS:
            return True
        if isinstance(msg, AIMessage) and any(
            _tool_call_name(call) not in _TRIVIAL_COMMS_TOOLS for call in msg.tool_calls
        ):
            return True
    return False


def _format_tool_call(call: ToolCall) -> str:
    """Format one tool call for the extraction transcript, omitting redundant handoff args."""
    if call["name"] == CALL_EXECUTOR_NAME:
        return "[CALLED TOOL: call_executor(...)]"
    args_str = str(call["args"])
    if len(args_str) > MAX_TOOL_ARGS_SIZE:
        args_str = args_str[:MAX_TOOL_ARGS_SIZE] + "... [truncated]"
    return f"[CALLED TOOL: {call['name']}({args_str})]"


def _human_memory_entries(msg: HumanMessage) -> list[tuple[str, str]]:
    """Extract (role, content) from one HumanMessage, demoting summaries/system notes to gaia."""
    if slot_of(msg) is not PromptSlot.CONVERSATION or is_gaia_authored_note(msg):
        return []
    content = extract_text_content(msg.content)
    if not content:
        return []
    if is_conversation_summary(msg) or _is_system_event_note(msg):
        if len(content) > MAX_GAIA_REPLY_SIZE:
            content = content[:MAX_GAIA_REPLY_SIZE] + "... [truncated]"
        return [(_ROLE_GAIA, content)]
    return [(_ROLE_USER, content)]


def _memory_entries(msg: AnyMessage) -> list[tuple[str, str]]:
    """Return the (role, content) rows one message contributes to the extraction transcript."""
    if isinstance(msg, HumanMessage):
        return _human_memory_entries(msg)

    if isinstance(msg, AIMessage):
        if msg.tool_calls:
            tool_calls: list[ToolCall] = msg.tool_calls
            return [(_ROLE_GAIA, _format_tool_call(call)) for call in tool_calls]
        if msg.content:
            content = extract_text_content(msg.content)
            if len(content) > MAX_GAIA_REPLY_SIZE:
                content = content[:MAX_GAIA_REPLY_SIZE] + "... [truncated]"
            return [(_ROLE_GAIA, content)]
        return []

    if isinstance(msg, ToolMessage):
        content = extract_text_content(msg.content)
        if len(content) > MAX_TOOL_OUTPUT_SIZE:
            content = content[:MAX_TOOL_OUTPUT_SIZE] + "... [truncated]"
        return [(_ROLE_TOOL, content)]

    return []


def _format_messages_for_user_memory(
    messages: Sequence[AnyMessage],
    context_count: int = 0,
) -> list[dict[str, str]]:
    """Convert messages to a role/content transcript for the extraction LLM.

    Three roles: user, gaia (its own words aren't evidence about the user),
    tool. Tool INPUTS are kept intact (ids, names, emails); tool OUTPUTS are
    truncated. context_count leading messages are prior context, fenced off
    so the extractor reads them without re-extracting.
    """
    formatted: list[dict[str, str]] = []
    if context_count:
        formatted.append({"role": _ROLE_MARKER, "content": _CONTEXT_MARKER})

    for index, msg in enumerate(messages):
        if context_count and index == context_count:
            formatted.append({"role": _ROLE_MARKER, "content": _DELTA_MARKER})
        formatted.extend(
            {"role": role, "content": content} for role, content in _memory_entries(msg)
        )

    return formatted


def _since_forgetting(messages: Sequence[AnyMessage]) -> Sequence[AnyMessage]:
    """Return what the thread holds after the last thing the user had GAIA forget.

    The request repeats the fact, and what came before it may state it: learned from again,
    "forget my allergy" was saved as a new note about the allergy.
    """
    for index in reversed(range(len(messages))):
        message = messages[index]
        if isinstance(message, ToolMessage) and message.name == FORGET_MEMORY_TOOL:
            return messages[index + 1 :]
    return messages


def _unforgotten(
    messages: Sequence[AnyMessage], context_count: int, forgotten: set[int]
) -> tuple[Sequence[AnyMessage], int]:
    """Leave out each exchange the user had forgotten; return the rest, and how much is context.

    Learning can start after the user asked: under load a turn's began 27 s late.
    """
    if not forgotten:
        return messages, context_count
    kept: list[AnyMessage] = []
    kept_context, dropping = 0, False
    for index, message in enumerate(messages):
        opened = message.additional_kwargs.get(LOG_SEQ)
        if isinstance(message, HumanMessage) and opened is not None:
            dropping = opened in forgotten
        if dropping:
            continue
        kept.append(message)
        kept_context += index < context_count
    return kept, kept_context


def _fallback_ingest_slice(messages: Sequence[AnyMessage]) -> Sequence[AnyMessage]:
    """Return a bounded tail that still reaches at least the latest real user message."""
    if len(messages) <= _MAX_FALLBACK_INGEST_MESSAGES:
        return messages
    cut = len(messages) - _MAX_FALLBACK_INGEST_MESSAGES
    for idx in range(len(messages) - 1, -1, -1):
        msg = messages[idx]
        if (
            isinstance(msg, HumanMessage)
            and slot_of(msg) is PromptSlot.CONVERSATION
            and not is_conversation_summary(msg)
            and not is_gaia_authored_note(msg)
            and not _is_system_event_note(msg)
        ):
            cut = min(cut, idx)
            break
    return messages[cut:]


async def _messages_to_ingest(
    user_id: str, thread_id: str | None, messages: Sequence[AnyMessage]
) -> tuple[Sequence[AnyMessage], int]:
    """Return the slice of the thread to extract from, and how much of it is context.

    Returns (messages, context_count): the first context_count entries were
    already ingested. Falls back to the recent tail (always including the latest
    user message) when the high-water mark is missing or stale.
    """
    fallback = _fallback_ingest_slice(messages)
    if not thread_id:
        return fallback, 0
    if not redis_cache.client:
        return fallback, 0
    raw_mark = await redis_cache.client.get(
        MEMORY_INGEST_MARK_KEY.format(user_id=user_id, thread_id=thread_id)
    )
    if raw_mark is None:
        return fallback, 0
    mark = str(raw_mark)
    for index in range(len(messages) - 1, -1, -1):
        if messages[index].id == mark:
            cut = index + 1
            if cut >= len(messages):
                return list[AnyMessage](), 0
            context_start = max(0, cut - MEMORY_DELTA_CONTEXT_MESSAGES)
            return messages[context_start:], cut - context_start
    return fallback, 0


@dataclass(frozen=True)
class IngestTurn:
    """Whose turn is being ingested, and how to extract from it."""

    user_id: str
    session_id: str | None
    extraction_prompt: str | None
    subagent_id: str | None
    user_name: str | None
    conversation_id: str | None = None
    generation: int | None = None


async def _mark_ingested(
    user_id: str, thread_id: str | None, messages: Sequence[AnyMessage]
) -> None:
    """Record the last message this thread has extracted from.

    Written only after retain returns, so a failed ingestion is retried on
    the next turn instead of being silently skipped.
    """
    if not thread_id or not messages or not messages[-1].id or not redis_cache.client:
        return
    await redis_cache.client.set(
        MEMORY_INGEST_MARK_KEY.format(user_id=user_id, thread_id=thread_id),
        messages[-1].id,
        ex=MEMORY_INGEST_MARK_TTL,
    )


async def _store_user_memory_background(messages: Sequence[AnyMessage], turn: IngestTurn) -> None:
    """Background task — ingests the new part of the conversation.

    Integration-specific extraction hints (Slack, GitHub, ...) let the
    engine pull out entity IDs and preferences relevant to that integration.
    Runs in its own wide_task scope since fire-and-forget work sits outside
    any request middleware.
    """
    # wide_task already records any failure; suppress the re-raise so this
    # fire-and-forget task doesn't surface an un-retrieved-exception warning.
    with contextlib.suppress(Exception):
        async with wide_task("memory_retain", user=UserContext(id=turn.user_id)):
            log.set(subagent_id=turn.subagent_id or "agent", session_id=turn.session_id)
            # A workflow/email/reminder run is GAIA driving itself. Checked
            # here, not in the node, so it never sits on the turn's critical path.
            if turn.conversation_id and await conversation_repository.is_system_generated(
                turn.conversation_id
            ):
                log.set(memory_ingest={"skipped": "system_generated_conversation"})
                return
            # A quick second message starts this again while the first is still extracting;
            # waiting its turn, it reads the first one's mark and learns only what is new.
            lock = memory_lock(
                MEMORY_INGEST_LOCK_KEY.format(user_id=turn.user_id, thread_id=turn.session_id)
            )
            key = (turn.user_id, turn.session_id) if turn.session_id else None
            async with lock.hold():
                if (
                    key is not None
                    and turn.generation is not None
                    and _latest_ingest_gen.get(key) != turn.generation
                ):
                    log.set(memory_ingest={"skipped": "coalesced_by_newer_turn"})
                    return
                try:
                    await _ingest_new_messages(messages, turn)
                finally:
                    if (
                        key is not None
                        and turn.generation is not None
                        and _latest_ingest_gen.get(key) == turn.generation
                    ):
                        _latest_ingest_gen.pop(key, None)


async def _ingest_new_messages(messages: Sequence[AnyMessage], turn: IngestTurn) -> None:
    """Learn from what the thread gained since its mark, then move the mark."""
    messages = _since_forgetting(messages)
    forgotten = (
        await memory_chats.forgotten_exchanges(turn.conversation_id, turn.user_id)
        if turn.conversation_id
        else set[int]()
    )
    to_ingest, context_count = _unforgotten(
        *await _messages_to_ingest(turn.user_id, turn.session_id, messages), forgotten
    )
    delta = to_ingest[context_count:]
    if delta and not _delta_worth_learning(delta):
        # Not advancing the mark keeps the trivial turn in the next
        # delta, so its content is still extracted alongside the next
        # substantive turn instead of being silently dropped.
        log.set(
            memory_ingest={
                "skipped": "trivial_delta",
                "thread_messages": len(messages),
                "delta_messages": len(delta),
            }
        )
        return
    formatted = _format_messages_for_user_memory(to_ingest, context_count)
    if not formatted:
        return
    log.set(
        memory_ingest={
            "thread_messages": len(messages),
            "ingested_messages": len(to_ingest) - context_count,
            "context_messages": context_count,
        }
    )
    with count_memory_job(MemoryJob.RETAIN):
        await memory_engine.retain(
            turn.user_id,
            formatted,
            source_type=MemorySourceType.CONVERSATION,
            conversation_id=turn.conversation_id,
            forgotten=forgotten,
            extraction_hints=turn.extraction_prompt,
            user_name=turn.user_name,
        )
    clear_user_live_memories_hint(turn.user_id)
    await _mark_ingested(turn.user_id, turn.session_id, messages)


async def _precompute_next_turn_background(
    user_id: str, conversation_id: str, messages: Sequence[AnyMessage]
) -> None:
    """Background task — pins the deep recall of this exchange for the conversation's next turn."""
    # wide_task records any failure; suppressed only so the fire-and-forget task
    # raises no un-retrieved-exception warning, as in the retain task above.
    with contextlib.suppress(Exception):
        async with wide_task("memory_precompute", user=UserContext(id=user_id)):
            await precompute_next_turn(user_id, conversation_id, messages)


def _latest_user_message_text(messages: Sequence[AnyMessage]) -> str:
    """Return the text of the latest real user message in messages, or empty string."""
    for msg in reversed(messages):
        if (
            isinstance(msg, HumanMessage)
            and slot_of(msg) is PromptSlot.CONVERSATION
            and not is_conversation_summary(msg)
            and not is_gaia_authored_note(msg)
            and not _is_system_event_note(msg)
        ):
            return extract_text_content(msg.content).strip()
    return ""


def _is_pure_handoff_turn(messages: Sequence[AnyMessage]) -> bool:
    """Whether the latest turn only delegated via call_executor without replying in words."""
    last_human = -1
    for index in range(len(messages) - 1, -1, -1):
        msg = messages[index]
        if (
            isinstance(msg, HumanMessage)
            and slot_of(msg) is PromptSlot.CONVERSATION
            and not is_gaia_authored_note(msg)
        ):
            last_human = index
            break
    if last_human < 0:
        return False
    handoff_idx = -1
    for index in range(last_human + 1, len(messages)):
        msg = messages[index]
        if isinstance(msg, AIMessage) and any(
            _tool_call_name(call) == CALL_EXECUTOR_NAME for call in msg.tool_calls
        ):
            handoff_idx = index
    if handoff_idx < 0:
        return False
    return not any(
        isinstance(msg, AIMessage) and extract_text_content(msg.content).strip()
        for msg in messages[handoff_idx + 1 :]
    )


async def memory_node(
    state: State,
    config: RunnableConfig,
    store: BaseStore,  # noqa: ARG001 -- framework contract
) -> State:
    """End-graph hook that stores user memory from comms turns.

    Spawns a background task (non-blocking) that runs memory_engine.retain
    over the new part of the transcript with the integration-specific
    extraction prompt.
    """
    messages = state.get("messages", [])

    configurable: AgentConfigurable = agent_configurable(config)
    user_id = configurable.get("user_id")
    subagent_id = configurable.get("subagent_id")
    session_id = configurable.get("thread_id")
    conversation_id = configurable.get("conversation_id")
    user_name = configurable.get("user_name")

    extraction_prompt = get_memory_extraction_prompt(subagent_id) if subagent_id else None

    pure_handoff = _is_pure_handoff_turn(messages)
    latest_user_text = _latest_user_message_text(messages)
    stateless_command = bool(latest_user_text and _is_stateless_command_text(latest_user_text))

    # Ahead of the learning gate: the next turn needs its memories whether or
    # not this one taught anything new, except a pure hand-off whose report arrives right after
    # or a stateless CRUD/lookup command whose next turn is independent.
    if user_id and conversation_id and not pure_handoff and not stateless_command:
        spawn_background_task(_precompute_next_turn_background(user_id, conversation_id, messages))

    should_learn, reason = _check_worth_learning(messages)
    if not should_learn:
        log.debug(f"{LogTag.AGENT} Memory learning skipped", reason=reason)
        return state

    if not user_id:
        return state

    # An app's ask_gaia text is the app's, not the user disclosing anything about themselves.
    if configurable.get("connected_app_grant_id"):
        log.debug(f"{LogTag.AGENT} Memory learning skipped", reason="connected_app_conversation")
        return state

    if pure_handoff:
        log.debug(f"{LogTag.AGENT} Memory learning deferred: pure handoff turn")
        return state

    # GAIA's own report of a background run: the user said nothing in it to learn from. The mark
    # stays put, so once they answer, the report is read together with what they said.
    if configurable.get("reports_automation"):
        log.debug(f"{LogTag.AGENT} Memory learning skipped", reason="reports_automation")
        return state

    generation: int | None = None
    if session_id:
        key = (user_id, session_id)
        generation = _latest_ingest_gen.get(key, 0) + 1
        _latest_ingest_gen[key] = generation

    task = spawn_background_task(
        _store_user_memory_background(
            messages=messages,
            turn=IngestTurn(
                user_id=user_id,
                session_id=session_id,
                extraction_prompt=extraction_prompt,
                subagent_id=subagent_id,
                user_name=user_name,
                conversation_id=conversation_id,
                generation=generation,
            ),
        ),
        name="user_memory",
    )
    log.debug(
        f"{LogTag.AGENT} Memory learning spawned",
        subagent_id=subagent_id,
        task_name=task.get_name(),
    )

    return state
