"""LangChain memory tools backed by the GAIA memory engine (plan F4).

Every tool streams one memory_data card (app.models.memory_card_models), discriminated on
action. Entry content is capped at MEMORY_TOOL_CONTENT_MAX_CHARS and document content at
MEMORY_TOOL_DOCUMENT_MAX_CHARS.
"""

from collections.abc import Sequence
from dataclasses import asdict, replace
from datetime import date as date_type
from typing import Annotated

from langchain_core.messages import AnyMessage, HumanMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool
from langgraph.prebuilt import InjectedState

from app.agents.llm.multimodal import extract_text_content
from app.agents.tools.temporary_chat import MemoryUse, temporary_chat_refusal
from app.constants.memory import (
    CHAT_MORE_RESULTS_NOTE,
    CHAT_NOTHING_NEW_NOTE,
    CHAT_OTHER_DAYS_NOTE,
    CHAT_RESULTS_NOTE,
    CHAT_SEARCHED_ENOUGH_NOTE,
    CHAT_SEARCHES_PER_REPLY,
    DEFAULT_RECALL_LIMIT,
    FREE_MEMORY_FACT_LIMIT,
    MEMORY_DOC_FILENAMES,
    MEMORY_TOOL_CONTENT_MAX_CHARS,
    MEMORY_TOOL_DOCUMENT_MAX_CHARS,
    MemoryDocType,
    MemorySourceType,
    ReconcileOutcome,
)
from app.db.memory_scope import RecallScope, TimeWindow
from app.decorators import with_doc
from app.decorators.rate_limiting import build_rate_limit_card
from app.memory.engine import memory_engine
from app.memory.ingestion import MemoryLimitReachedError
from app.memory.mappers import entry_to_note
from app.memory.retrieval import EpisodeHit, RecalledChat
from app.memory.user_time import local_today
from app.models.agent_models import current_stream_writer, get_user_id
from app.models.memory_card_models import (
    MemoryAddCard,
    MemoryAddOutcome,
    MemoryCardData,
    MemoryCardDocument,
    MemoryDocumentCard,
    MemoryForgetCard,
    MemoryJournalCard,
    MemoryJournalDay,
    MemoryJournalLine,
    MemorySearchCard,
    MemoryUpdateCard,
)
from app.models.memory_models import MemoryDocument, MemoryEntry, MemoryEpisode
from app.models.payment_models import PlanType
from app.models.rate_limit_card_models import RateLimitCardData
from app.models.tool_card_registry import tool_card
from app.templates.docstrings.memory_tool_docs import (
    ADD_MEMORY,
    FORGET_MEMORY,
    GET_JOURNAL,
    READ_MEMORY_DOCUMENT,
    SEARCH_JOURNAL,
    SEARCH_MEMORY,
    UPDATE_MEMORY,
    UPDATE_MEMORY_DOCUMENT,
)
from app.utils.log_identifiers import user_text_shape
from shared.py.wide_events import MemoryContext, UserContext, log

# How reconciliation resolved an explicit add, as the frontend payload says it.
_ADD_OUTCOMES: dict[ReconcileOutcome, MemoryAddOutcome] = {
    ReconcileOutcome.NEW: MemoryAddOutcome.NEW,
    ReconcileOutcome.UPDATES: MemoryAddOutcome.UPDATED,
    ReconcileOutcome.EXTENDS: MemoryAddOutcome.EXTENDED,
    ReconcileOutcome.DUPLICATE: MemoryAddOutcome.DUPLICATE,
}

# Friendly doc names ('user', 'agenda', ...) plus the canonical enum values.
_DOC_TYPE_ALIASES: dict[str, MemoryDocType] = {
    **{doc_type.value: doc_type for doc_type in MemoryDocType},
    **{
        filename.removesuffix(".md"): doc_type
        for doc_type, filename in MEMORY_DOC_FILENAMES.items()
    },
}
_DOC_TYPE_CHOICES = ", ".join(
    f"'{filename.removesuffix('.md')}'" for filename in MEMORY_DOC_FILENAMES.values()
)
_DOC_TYPE_ARG_DESCRIPTION = f"Which document: one of {_DOC_TYPE_CHOICES}"


def _stream_memory_data(card: MemoryCardData) -> None:
    """Emit one memory_data card to the frontend (no-op outside a run)."""
    current_stream_writer()(tool_card("memory_data", card))


def _stream_memory_limit_card() -> None:
    """Emit the in-chat rate-limit card for the free memory cap.

    Same ``rate_limit_data`` payload :func:`build_rate_limit_card` builds for
    ``@with_rate_limiting`` (see app/decorators/rate_limiting.py), so the frontend
    RateLimitCard with its upgrade CTA renders with zero new frontend work. The
    explicit ``message`` matters: memory is NOT plan-gated (free includes a capped
    amount), so the card must say the cap is full rather than the generic
    "not included in your plan" copy.
    """
    current_stream_writer()(
        build_rate_limit_card(
            RateLimitCardData(
                feature="memory",
                plan_required=PlanType.PRO.value,
                reset_time=None,
                current_plan=PlanType.FREE.value,
                message=(
                    f"Without Pro, GAIA keeps up to {FREE_MEMORY_FACT_LIMIT} "
                    "memories, and they are all used. Everything already "
                    "saved keeps working. Upgrade to Pro for unlimited "
                    "memories."
                ),
            )
        )
    )


def _cap(text: str, limit: int) -> str:
    """Truncate text to a payload-friendly length."""
    return text if len(text) <= limit else f"{text[: limit - 3]}..."


def _entry_payload(entry: MemoryEntry) -> MemoryEntry:
    """The entry as the card shows it, with capped content."""
    return entry.model_copy(update={"content": _cap(entry.content, MEMORY_TOOL_CONTENT_MAX_CHARS)})


def _episode_payload(episode: MemoryEpisode) -> MemoryJournalDay:
    return MemoryJournalDay(
        date=episode.date,
        entries=[
            MemoryJournalLine(
                time=entry.time,
                text=_cap(entry.text, MEMORY_TOOL_CONTENT_MAX_CHARS),
                source=entry.source,
            )
            for entry in episode.entries
        ],
        summary=_cap(episode.summary, MEMORY_TOOL_CONTENT_MAX_CHARS) if episode.summary else None,
    )


def _document_payload(document: MemoryDocument) -> MemoryCardDocument:
    return MemoryCardDocument(
        doc_type=document.doc_type,
        content=_cap(document.content, MEMORY_TOOL_DOCUMENT_MAX_CHARS),
        version=document.version,
        updated_at=document.updated_at.isoformat(),
    )


def _hits_to_episode_payloads(hits: list[EpisodeHit]) -> list[MemoryJournalDay]:
    """Group journal search hits by day."""
    summaries: dict[date_type, str] = {}
    lines: dict[date_type, list[MemoryJournalLine]] = {}
    for hit in hits:
        day_lines = lines.setdefault(hit.date, [])
        text = _cap(hit.text, MEMORY_TOOL_CONTENT_MAX_CHARS)
        if hit.time is None:
            # Timeless hits are day-summary matches, not journal lines.
            summaries[hit.date] = text
        else:
            day_lines.append(MemoryJournalLine(time=hit.time, text=text, source=None))
    return [
        MemoryJournalDay(date=day.isoformat(), entries=lines[day], summary=summaries.get(day))
        for day in sorted(lines, reverse=True)
    ]


def _format_entry_line(index: int, entry: MemoryEntry) -> str:
    """One search-result line: the memory with its dates and what it replaced, id, folder, score."""
    details = [f"id: {entry.id}", f"folder: {entry.category_path}"]
    if entry.relevance_score is not None:
        details.append(f"score: {entry.relevance_score:.2f}")
    return f"{index}. {entry_to_note(entry)}\n   ({', '.join(details)})"


_SINCE_ARG = "Earliest day to search, as YYYY-MM-DD; omit for no limit"
_UNTIL_ARG = "Latest day to search, as YYYY-MM-DD; omit for no limit"


def _time_window(since: str | None, until: str | None) -> TimeWindow:
    """Read the tool's two days; raise ValueError naming the format when one is not a date."""
    try:
        window = TimeWindow(
            since=date_type.fromisoformat(since) if since else None,
            until=date_type.fromisoformat(until) if until else None,
        )
    except ValueError as error:
        raise ValueError("since and until must be dates written as YYYY-MM-DD") from error
    if window.since and window.until and window.since > window.until:
        raise ValueError("since must not be after until")
    return window


def _resolve_doc_type(doc_type: str) -> MemoryDocType | None:
    """Map a friendly or canonical document name onto MemoryDocType."""
    return _DOC_TYPE_ALIASES.get(doc_type.strip().lower().removesuffix(".md"))


@tool
@with_doc(ADD_MEMORY)
async def add_memory(
    config: RunnableConfig,
    content: Annotated[str, "The fact to remember, as one self-contained assertion"],
    folder: Annotated[
        str | None,
        "Optional folder to file under (e.g. 'work/gaia'); omit to auto-categorize",
    ] = None,
) -> str:
    if refusal := temporary_chat_refusal(config, MemoryUse.SAVE):
        return refusal
    user_id = get_user_id(config)

    try:
        retained = await memory_engine.retain_single(
            user_id, content, category_path=folder, source_type=MemorySourceType.TOOL
        )
    except MemoryLimitReachedError as e:
        # Free-plan cap: fail LOUD with the upgrade card + an agent-facing
        # instruction, so the user both sees the wall and hears why.
        log.info(
            "memory_cap_reached",
            event_name="memory_cap_reached",
            user_id=user_id,
            source="add_memory_tool",
            limit=e.limit,
        )
        log.set(memory=MemoryContext(operation="create", success=False))
        _stream_memory_limit_card()
        return (
            f"Memory limit reached: without Pro, GAIA keeps up to {e.limit} memories, "
            "and this user's memory is full. The new fact was NOT saved. Tell the "
            "user their saved memories are full and that upgrading to Pro unlocks "
            "unlimited memories (existing memories still work)."
        )
    except Exception as e:
        log.error(
            "memory_tool_failed",
            operation="create",
            error_type=type(e).__name__,
            error=str(e),
        )
        log.set(memory=MemoryContext(operation="create", success=False))
        return f"Error storing memory: {e}"

    entry = retained.entry
    outcome = _ADD_OUTCOMES[retained.outcome]
    log.set(
        user=UserContext(id=user_id),
        memory=MemoryContext(
            operation="create",
            success=True,
            memory_id=entry.id,
            content_length=len(content),
        ),
    )
    messages: dict[MemoryAddOutcome, str] = {
        MemoryAddOutcome.NEW: f"Memory stored under '{entry.category_path}'",
        MemoryAddOutcome.UPDATED: f"Updated an existing memory under '{entry.category_path}'",
        MemoryAddOutcome.EXTENDED: f"Stored under '{entry.category_path}', extending a related memory",
        MemoryAddOutcome.DUPLICATE: f"Already known: matched an existing memory under '{entry.category_path}'",
    }
    message = messages[outcome]
    _stream_memory_data(
        MemoryAddCard(
            memories=[_entry_payload(entry)],
            folder=entry.category_path,
            outcome=outcome,
            message=message,
        )
    )
    return f"{message} (ID: {entry.id})"


@tool
@with_doc(SEARCH_MEMORY)
async def search_memory(
    config: RunnableConfig,
    query: Annotated[str, "Query string to search for"],
    limit: Annotated[int, "Maximum number of results to return"] = 5,
    folder: Annotated[
        str | None,
        "Optional folder to search within (e.g. 'relationships'); includes subfolders",
    ] = None,
    since: Annotated[str | None, _SINCE_ARG] = None,
    until: Annotated[str | None, _UNTIL_ARG] = None,
) -> str:
    if refusal := temporary_chat_refusal(config, MemoryUse.READ):
        return refusal
    user_id = get_user_id(config)

    try:
        result = await memory_engine.recall(
            user_id,
            query,
            limit=limit or DEFAULT_RECALL_LIMIT,
            scope=RecallScope(folder=folder, window=_time_window(since, until)),
        )
    except Exception as e:
        log.error(
            "memory_tool_failed",
            operation="recall",
            error_type=type(e).__name__,
            error=str(e),
        )
        log.set(memory=MemoryContext(operation="recall", success=False))
        raise

    log.set(
        user=UserContext(id=user_id),
        memory=MemoryContext(
            operation="recall",
            success=True,
            query=user_text_shape(query),
            result_count=len(result.memories),
        ),
    )

    scope = f" in '{folder}'" if folder else ""
    message = (
        f"Found {len(result.memories)} memories{scope}"
        if result.memories
        else f"No matching memories{scope}"
    )
    _stream_memory_data(
        MemorySearchCard(
            query=query,
            folder=folder,
            memories=[_entry_payload(entry) for entry in result.memories],
            message=message,
        )
    )

    if not result.memories:
        return f"No matching memories found{scope}."
    lines = [_format_entry_line(index, entry) for index, entry in enumerate(result.memories, 1)]
    return f"{message}:\n\n" + "\n".join(lines)


@tool
@with_doc(UPDATE_MEMORY)
async def update_memory(
    config: RunnableConfig,
    memory_id: Annotated[str, "ID of the memory to correct (from search_memory)"],
    new_content: Annotated[str, "The corrected fact, as one self-contained assertion"],
) -> str:
    if refusal := temporary_chat_refusal(config, MemoryUse.SAVE):
        return refusal
    user_id = get_user_id(config)

    # A bad id RAISES (MemoryNotFoundError) instead of returning an error string:
    # the string version read back to the model as success on a typo'd id. A
    # superseded id is not a failure — the engine resolves it to the live head.
    try:
        entry = await memory_engine.update_memory(user_id, memory_id, new_content)
    except Exception as e:
        log.error(
            "memory_tool_failed",
            operation="update",
            error_type=type(e).__name__,
            error=str(e),
        )
        log.set(memory=MemoryContext(operation="update", success=False))
        raise

    log.set(
        user=UserContext(id=user_id),
        memory=MemoryContext(operation="update", success=True, memory_id=entry.id),
    )

    message = f"Memory corrected (now v{entry.version} under '{entry.category_path}')"
    _stream_memory_data(MemoryUpdateCard(memories=[_entry_payload(entry)], message=message))
    return f"{message}. New ID: {entry.id}"


@tool
@with_doc(FORGET_MEMORY)
async def forget_memory(
    config: RunnableConfig,
    about: Annotated[
        str,
        "What to forget, as one bare fact with its names and no dates, reasons or feelings: "
        "'Sam is allergic to peanuts', 'Sam has read Emma'",
    ],
) -> str:
    if refusal := temporary_chat_refusal(config, MemoryUse.READ):
        return refusal
    user_id = get_user_id(config)

    try:
        forgotten = await memory_engine.forget_about(user_id, about)
    except Exception as e:
        log.error(
            "memory_tool_failed",
            operation="delete",
            error_type=type(e).__name__,
            error=str(e),
        )
        log.set(memory=MemoryContext(operation="delete", success=False))
        raise

    log.set(user=UserContext(id=user_id), memory=MemoryContext(operation="delete", success=True))
    log.set_ns("memory_forget", **asdict(forgotten))
    if not forgotten:
        return "Nothing is kept about that, in notes, past chats or the journal."
    message = "Forgotten"
    _stream_memory_data(MemoryForgetCard(about=about, message=message))
    return (
        f"{message}: {forgotten.notes} notes, {forgotten.exchanges} past messages and "
        f"{forgotten.journal_lines} journal lines gave it away, and are gone."
    )


@tool
@with_doc(SEARCH_JOURNAL)
async def search_journal(
    config: RunnableConfig,
    query: Annotated[str, "What to look for in past activity"],
    since: Annotated[str | None, _SINCE_ARG] = None,
    until: Annotated[str | None, _UNTIL_ARG] = None,
) -> str:
    if refusal := temporary_chat_refusal(config, MemoryUse.READ):
        return refusal
    user_id = get_user_id(config)

    try:
        hits = await memory_engine.recall_episodes(
            user_id, query, window=_time_window(since, until)
        )
    except Exception as e:
        log.error(
            "memory_tool_failed",
            operation="recall_episodes",
            error_type=type(e).__name__,
            error=str(e),
        )
        log.set(memory=MemoryContext(operation="recall_episodes", success=False))
        raise

    episodes = _hits_to_episode_payloads(hits)
    log.set(
        user=UserContext(id=user_id),
        memory=MemoryContext(
            operation="recall_episodes",
            success=True,
            query=user_text_shape(query),
            result_count=len(episodes),
        ),
    )
    message = f"Found journal activity on {len(episodes)} days" if hits else "No journal matches"
    _stream_memory_data(MemoryJournalCard(query=query, episodes=episodes, message=message))

    if not hits:
        return f"No journal entries matching '{query}'."
    lines = [
        f"- {hit.date.isoformat()}{f' {hit.time}' if hit.time else ' (day summary)'}: {hit.text}"
        for hit in hits
    ]
    return f"{message}:\n" + "\n".join(lines)


def chat_note(chat: RecalledChat) -> str:
    """Render a recalled chat for the model: what the user said, then the exchanges that matched."""
    lines = [f"[{chat.began:%Y-%m-%d %H:%M}]"]
    if chat.said:
        heard = "The user said:" if chat.whole else "The user said, among other things:"
        lines += [heard, *(f"- {line}" for line in chat.said)]
    if chat.exchanges:
        lines += ["From the conversation:", "\n...\n".join(chat.exchanges)]
    return "\n".join(lines)


def _chat_searches(messages: Sequence[AnyMessage]) -> list[ToolMessage]:
    """Return the results of earlier searches of the chats, oldest first."""
    return [
        message
        for message in messages
        if isinstance(message, ToolMessage) and message.name == search_conversations.name
    ]


def _since_asked(messages: Sequence[AnyMessage]) -> Sequence[AnyMessage]:
    """Return what came after the latest message to the model: the work on this reply."""
    asked = [n for n, message in enumerate(messages) if isinstance(message, HumanMessage)]
    return messages[asked[-1] :] if asked else messages


def _unread(chat: RecalledChat, read: str) -> RecalledChat | None:
    """Return the chat without the lines already read; None when nothing is left of it."""
    said = [line for line in chat.said if f"- {line}\n" not in read]
    exchanges = [exchange for exchange in chat.exchanges if exchange not in read]
    if not said and not exchanges:
        return None
    return replace(
        chat, said=said, whole=chat.whole and len(said) == len(chat.said), exchanges=exchanges
    )


@tool
async def search_conversations(
    config: RunnableConfig,
    messages: Annotated[list[AnyMessage], InjectedState("messages")],
    query: Annotated[str, "What was said, in the words they would have used"],
    since: Annotated[str | None, _SINCE_ARG] = None,
    until: Annotated[str | None, _UNTIL_ARG] = None,
) -> str:
    """Search every past chat, word for word: what the user told you and what you told them.

    The first place to look for anything either of you said before ("what was I pre-approved
    for", "that list you gave me", "how many races have I run"). Returns the closest chats with
    all the user said in each, so one search often holds every part of an answer. Search in the
    words they would have used. since and until are when it was said, not when it happened: what
    they did on Tuesday may have been told on Friday. Pass them only for a time the two of you
    talked ("what did we decide last week").
    """
    if refusal := temporary_chat_refusal(config, MemoryUse.READ):
        return refusal
    user_id = get_user_id(config)
    searches = len(_chat_searches(_since_asked(messages)))
    if searches >= CHAT_SEARCHES_PER_REPLY:
        return CHAT_SEARCHED_ENOUGH_NOTE.format(searches=searches)

    try:
        window = _time_window(since, until)
        hits = await memory_engine.recall_chats(user_id, query, window=window)
        other_days = not hits and window != TimeWindow()
        if other_days:
            hits = await memory_engine.recall_chats(user_id, query, window=TimeWindow())
    except Exception as e:
        log.error(
            "memory_tool_failed",
            operation="recall_chats",
            error_type=type(e).__name__,
            error=str(e),
        )
        log.set(memory=MemoryContext(operation="recall_chats", success=False))
        raise

    log.set(
        user=UserContext(id=user_id),
        memory=MemoryContext(
            operation="recall_chats",
            success=True,
            query=user_text_shape(query),
            result_count=len(hits),
        ),
    )
    if not hits:
        return f"No past conversations matching '{query}'."
    # pragma: no mutate start — what is put between two results is in neither
    read = "".join(f"{extract_text_content(m.content)}\n" for m in _chat_searches(messages))
    # pragma: no mutate end
    new = [chat for hit in hits if (chat := _unread(hit, read))]
    notes = [CHAT_OTHER_DAYS_NOTE] if other_days else []
    if not new:
        return "\n\n".join([*notes, CHAT_NOTHING_NEW_NOTE])
    notes.append(CHAT_MORE_RESULTS_NOTE if read else CHAT_RESULTS_NOTE)
    return "\n\n".join([*notes, *map(chat_note, new)])


@tool
@with_doc(GET_JOURNAL)
async def get_journal(
    config: RunnableConfig,
    date: Annotated[str, "The day to read, as YYYY-MM-DD; omit for the user's local today"] = "",
) -> str:
    if refusal := temporary_chat_refusal(config, MemoryUse.READ):
        return refusal
    user_id = get_user_id(config)

    if date:
        try:
            day = date_type.fromisoformat(date)
        except ValueError:
            log.warning("memory_tool_invalid_date", operation="episodes", start=date)
            return f"Error: invalid date '{date}'. Use YYYY-MM-DD."
    else:
        # Journal days bucket on the user's wall clock: at 2am IST "today" is
        # still UTC's yesterday, so the default must be the LOCAL day.
        day = await local_today(user_id)
        date = day.isoformat()

    try:
        response = await memory_engine.get_episodes(user_id, day, day)
    except Exception as e:
        log.error(
            "memory_tool_failed",
            operation="episodes",
            error_type=type(e).__name__,
            error=str(e),
        )
        log.set(memory=MemoryContext(operation="episodes", success=False))
        raise

    episode = response.episodes[0] if response.episodes else None
    if episode is None or (not episode.entries and not episode.summary):
        log.set(
            user=UserContext(id=user_id),
            memory=MemoryContext(
                operation="episodes",
                success=True,
                result_count=0,
                start=date,
                end=date,
            ),
        )
        message = f"No journal entries for {date}"
        _stream_memory_data(MemoryJournalCard(query=None, episodes=[], message=message))
        return f"{message}."

    log.set(
        user=UserContext(id=user_id),
        memory=MemoryContext(
            operation="episodes",
            success=True,
            result_count=len(episode.entries),
            start=date,
            end=date,
        ),
    )
    message = f"Journal for {date} ({len(episode.entries)} entries)"
    _stream_memory_data(
        MemoryJournalCard(
            query=None,
            episodes=[_episode_payload(episode)],
            message=message,
        )
    )

    lines = [f"- {entry.time} {entry.text}".rstrip() for entry in episode.entries]
    parts = [f"{message}:"]
    if episode.summary:
        parts.append(f"Summary: {episode.summary}")
    if lines:
        parts.append("\n".join(lines))
    return "\n".join(parts)


@tool
@with_doc(READ_MEMORY_DOCUMENT)
async def read_memory_document(
    config: RunnableConfig,
    doc_type: Annotated[str, _DOC_TYPE_ARG_DESCRIPTION],
) -> str:
    if refusal := temporary_chat_refusal(config, MemoryUse.READ):
        return refusal
    user_id = get_user_id(config)

    resolved = _resolve_doc_type(doc_type)
    if resolved is None:
        log.warning("memory_tool_unknown_doc", operation="read_document", doc_type=doc_type)
        return f"Error: unknown document '{doc_type}'. Use one of: {_DOC_TYPE_CHOICES}."

    try:
        document = await memory_engine.get_document(user_id, resolved)
    except Exception as e:
        log.error(
            "memory_tool_failed",
            operation="read_document",
            error_type=type(e).__name__,
            error=str(e),
        )
        log.set(memory=MemoryContext(operation="read_document", success=False))
        raise

    log.set(
        user=UserContext(id=user_id),
        memory=MemoryContext(operation="read_document", success=True, doc_type=resolved.value),
    )
    if document is None or not document.content.strip():
        return (
            f"The '{doc_type}' document is empty: nothing has been written to it yet. "
            "It fills in automatically as memory accumulates."
        )

    _stream_memory_data(
        MemoryDocumentCard(
            document=_document_payload(document),
            updated=False,
            message=f"Read the '{doc_type}' memory document (v{document.version})",
        )
    )
    return document.content


@tool
@with_doc(UPDATE_MEMORY_DOCUMENT)
async def update_memory_document(
    config: RunnableConfig,
    doc_type: Annotated[str, _DOC_TYPE_ARG_DESCRIPTION],
    content: Annotated[str, "The complete new markdown content (full replace)"],
) -> str:
    if refusal := temporary_chat_refusal(config, MemoryUse.SAVE):
        return refusal
    user_id = get_user_id(config)

    resolved = _resolve_doc_type(doc_type)
    if resolved is None:
        log.warning("memory_tool_unknown_doc", operation="update_document", doc_type=doc_type)
        return f"Error: unknown document '{doc_type}'. Use one of: {_DOC_TYPE_CHOICES}."

    try:
        document = await memory_engine.update_document(user_id, resolved, content)
    except Exception as e:
        log.error(
            "memory_tool_failed",
            operation="update_document",
            error_type=type(e).__name__,
            error=str(e),
        )
        log.set(memory=MemoryContext(operation="update_document", success=False))
        raise

    log.set(
        user=UserContext(id=user_id),
        memory=MemoryContext(operation="update_document", success=True, doc_type=resolved.value),
    )
    message = f"Rewrote the '{doc_type}' memory document (now v{document.version})"
    _stream_memory_data(
        MemoryDocumentCard(
            document=_document_payload(document),
            updated=True,
            message=message,
        )
    )
    return f"{message}. The full content was replaced; prior versions are kept as history."


tools = [
    add_memory,
    search_memory,
    update_memory,
    forget_memory,
    search_journal,
    search_conversations,
    get_journal,
    read_memory_document,
    update_memory_document,
]
