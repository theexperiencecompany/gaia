"""What a comms attempt shows the model: log entries as stable-id thread messages, and the notes around them.

Every message made from an entry has the id LOG_MESSAGE_ID_PREFIX + entry id and
the entry's seq under additional_kwargs[LOG_SEQ], so re-sending a batch after a
restart upserts in place and the model sees each input once.
"""

from collections import Counter
from collections.abc import Collection, Iterable, Mapping, Sequence
import json
from types import MappingProxyType

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage
from pydantic import BaseModel, ConfigDict

from app.agents.core.interruption import INTERRUPTION_MARKER, INTERRUPTION_SOURCE
from app.agents.prompts.wait_prompts import wait_met_entry
from app.constants.chat import (
    ARTIFACT_CARD,
    BOT_CONVERSATION_SOURCES,
    CHAT_APP_WHOLE_CARDS,
    SUBAGENT_GROUP_TOOL_NAME,
    UNRENDERED_SOURCES,
    ConversationSource,
)
from app.constants.conversation import (
    ABSORBED_NOTE,
    ABSORBED_NOTE_SUFFIX,
    APP_MESSAGE_CLOSE,
    APP_MESSAGE_FENCE,
    BARGE_IN_NOTE,
    LOG_MESSAGE_ID_PREFIX,
    LOG_SEQ,
    MESSAGE_HANDLE,
    NOTICE_DELIVERED_NOTE,
    REACTION_NOTE,
    REACTION_NOTE_SUFFIX,
    SERVER_RESTART_NOTE,
    WAIT_MET_NOTE,
    WORK_CARD_LINE,
    WORK_CARD_MAKER,
    WORK_CARDS_NOTE,
    WORK_DONE_NOTE,
    WORK_FILES_NOTE,
    WORK_MADE_LINE,
    WORK_MADE_NOTE,
    WORK_UNFINISHED_NOTE,
    WORKFLOW_RUN_REQUEST,
)
from app.models.artifact_models import ArtifactCard
from app.models.chat_models import ReactionBy, tool_fields
from app.models.conversation_log_models import (
    ApprovalDecided,
    ApprovalRequested,
    BargeIn,
    Batch,
    LoggedEntry,
    MadeInApp,
    Notice,
    Reply,
    ReplySettled,
    StopRequested,
    TodoWoke,
    UserMessage,
    WaitMet,
    WorkFinished,
    WorkflowFired,
    WorkOutcome,
    WorkStarted,
)
from app.utils.timezone import age_since
from shared.py.conversation_wire import FailureReason, ToolDataEntry

#: Every user message reads as its text.
AS_TYPED: Mapping[str, str] = MappingProxyType({})
#: additional_kwargs key record_interruption tags its marker with.
_SOURCE_KEY = "lc_source"


def entry_message_id(entry_id: str) -> str:
    """Return the thread message id of the log entry with entry_id."""
    return f"{LOG_MESSAGE_ID_PREFIX}{entry_id}"


def verbatim_message_ids(
    thread: Sequence[AnyMessage], inputs: Iterable[str], pinned: Sequence[LoggedEntry]
) -> list[str]:
    """Return the thread ids history summarization keeps word for word: inputs, and what the user pinned.

    A pinned reply keeps the text GAIA wrote between the last input logged before it and
    the first logged after it: its turn's words, whose messages carry no entry id.
    """
    kept = {entry_message_id(i) for i in inputs}
    kept |= {entry_message_id(p.entry.id) for p in pinned if isinstance(p.entry, UserMessage)}
    replies = [p.seq for p in pinned if isinstance(p.entry, Reply)]
    after = -1
    words: list[str] = []
    for message in [*thread, None]:
        seq = None if message is None else message.additional_kwargs.get(LOG_SEQ)
        if message is None or isinstance(seq, int):
            before = seq if isinstance(seq, int) else None
            if any(after < r and (before is None or r < before) for r in replies):
                kept.update(words)
            after = before if before is not None else after
            words = []
        elif isinstance(message, AIMessage) and message.text and message.id is not None:
            words.append(message.id)
    return sorted(kept)


def attempt_messages(
    batch: Batch,
    context: Sequence[LoggedEntry],
    thread: Sequence[AnyMessage],
    said: Mapping[str, str],
) -> list[AnyMessage]:
    """Render context and batch in seq order; a Stop the thread already records is not said twice.

    said maps a user message's or a workflow fire's id to what the model reads for it.
    """
    ordered = sorted([*context, *batch.waking], key=lambda logged: logged.seq)
    return [
        message
        for logged in ordered
        if not (isinstance(logged.entry, StopRequested) and _stop_recorded(thread, logged.seq))
        and not (logged not in batch.waking and _left_to_its_decision(logged))
        for message in entry_messages(logged, said)
    ]


def _left_to_its_decision(logged: LoggedEntry) -> bool:
    """Return True for a chat run's finish that its approval's decision carries on, so the next work reports."""
    entry = logged.entry
    return isinstance(entry, WorkFinished) and entry.left_to_decision


def absorbed_messages(
    entries: Sequence[LoggedEntry], said: Mapping[str, str], source: str | None
) -> tuple[list[AnyMessage], tuple[LoggedEntry, ...]]:
    """Render entries absorbed into a running attempt up to the first Stop, with the entries that joined it.

    Absorbed user messages end with a note that the run's earlier request is still owed: read
    as a fresh turn, the newest message alone gets answered and the work in progress is dropped.
    """
    messages: list[AnyMessage] = []
    joined: list[LoggedEntry] = []
    for logged in entries:
        if isinstance(logged.entry, StopRequested):
            break
        messages.extend(entry_messages(logged, said))
        if isinstance(logged.entry, WorkFinished):
            messages.extend(delivery_notes([logged.entry], source))
        joined.append(logged)
    said_by_user = [logged for logged in joined if isinstance(logged.entry, UserMessage)]
    if said_by_user:
        messages.append(_message(said_by_user[-1], ABSORBED_NOTE, ABSORBED_NOTE_SUFFIX))
    return messages, tuple(joined)


def entry_messages(logged: LoggedEntry, said: Mapping[str, str] = AS_TYPED) -> list[AnyMessage]:
    """Return the messages one log entry shows the model; most bookkeeping entries show nothing."""
    entry = logged.entry
    if isinstance(entry, UserMessage):
        handle = MESSAGE_HANDLE.format(seq=logged.seq)
        text = said.get(entry.id, entry.text)
        if entry.surface is ConversationSource.MCP:
            text = APP_MESSAGE_FENCE.format(text=text.replace(APP_MESSAGE_CLOSE, ""))
        message = _message(logged, f"{handle}{text}")
        reaction = entry.reaction
        if reaction is None or reaction.by is not ReactionBy.JEV:
            return [message]
        note = REACTION_NOTE.format(emoji=reaction.emoji)
        return [message, _message(logged, note, REACTION_NOTE_SUFFIX)]
    if isinstance(entry, WorkflowFired):
        request = WORKFLOW_RUN_REQUEST.format(title=entry.run.workflow.title)
        return [_message(logged, said.get(entry.id, request))]
    if isinstance(entry, StopRequested):
        marker = _message(logged, INTERRUPTION_MARKER)
        marker.additional_kwargs[_SOURCE_KEY] = INTERRUPTION_SOURCE
        return [marker]
    note = _note_text(logged)
    return [] if note is None else [_message(logged, note)]


def _note_text(logged: LoggedEntry) -> str | None:
    """Return the note a non-message entry leaves the model, or None for one it never sees."""
    note: str | None = None
    match logged.entry:
        case WorkFinished(shown_to_model=False):
            pass
        case WorkFinished(outcome=WorkOutcome.DONE) as finished:
            note = WORK_DONE_NOTE.format(report=_reported(finished))
        case WorkFinished(outcome=outcome) as finished:
            note = WORK_UNFINISHED_NOTE.format(outcome=outcome, report=_reported(finished))
        case Reply(heard_through=int() as heard_through, text=text):
            note = BARGE_IN_NOTE.format(heard=text[:heard_through])
        case Notice(text=text):
            note = NOTICE_DELIVERED_NOTE.format(text=text)
        case WaitMet(condition=condition, subject_name=name, asked_at=asked_at):
            age = age_since(asked_at, until=logged.at)
            note = WAIT_MET_NOTE.format(entry=wait_met_entry(condition, name, age))
        # A dead holder's open reply is settled failed by recovery.
        case ReplySettled(failure=FailureReason.SERVER_RESTART):
            note = SERVER_RESTART_NOTE
        case (
            UserMessage()
            | StopRequested()
            | BargeIn()
            | WorkflowFired()
            | TodoWoke()
            | WorkStarted()
            | ApprovalRequested()
            | ApprovalDecided()
            | Reply()
            | ReplySettled()
        ):
            pass
    return note


def delivery_notes(finished: Sequence[WorkFinished], source: str | None) -> list[AnyMessage]:
    """Return what a reply read on source is told of the files and cards finished work left; cards only where they show."""
    notes = [work_files_note(work) for work in finished]
    if source not in UNRENDERED_SOURCES:
        shown = CHAT_APP_WHOLE_CARDS if source in BOT_CONVERSATION_SOURCES else tool_fields
        notes += [work_cards_note(work, shown) for work in finished]
    return [HumanMessage(content=note) for note in notes if note]


def work_cards_note(finished: WorkFinished, shown: Collection[str]) -> str | None:
    """Return the note naming which of the shown cards a work's result put on screen, with the subagent that made each; None when it shows none."""
    makers = _subagent_names(finished.tool_data)
    counts: Counter[tuple[str, str]] = Counter()
    cards: tuple[ToolDataEntry, ...] = finished.tool_data
    for card in cards:
        data = card["data"]
        if card["tool_name"] not in shown or _retracts_a_file(card):
            continue
        maker = makers.get(card.get("subagent_id") or "", "")
        counts[card["tool_name"], maker] += len(data) if isinstance(data, list) else 1
    if not counts:
        return None
    lines = [
        WORK_CARD_LINE.format(
            name=name, count=count, maker=WORK_CARD_MAKER.format(subagent=maker) if maker else ""
        )
        for (name, maker), count in counts.items()
    ]
    return WORK_CARDS_NOTE.format(cards="\n".join(lines))


def work_files_note(finished: WorkFinished) -> str | None:
    """Return the note naming the files a work's result wrote and still holds; None when it wrote none."""
    written: list[str] = []
    for artifact in map(_artifact_of, finished.tool_data):
        if artifact is None:
            continue
        if artifact.event == "upsert" and artifact.path not in written:
            written.append(artifact.path)
        elif artifact.event != "upsert" and artifact.path in written:
            written.remove(artifact.path)
    return WORK_FILES_NOTE.format(paths=", ".join(written)) if written else None


def _artifact_of(card: ToolDataEntry) -> ArtifactCard | None:
    """Return the file card a tool-data entry holds; None for any other card."""
    return ArtifactCard.model_validate(card["data"]) if card["tool_name"] == ARTIFACT_CARD else None


def _retracts_a_file(card: ToolDataEntry) -> bool:
    """Return whether card is a deleted file's remove card, which shows nothing itself."""
    artifact = _artifact_of(card)
    return artifact is not None and artifact.event == "remove"


def _subagent_names(cards: Sequence[ToolDataEntry]) -> dict[str, str]:
    """Map each subagent the cards' groups hold, nested ones too, to its name."""
    names: dict[str, str] = {}
    groups = [card["data"] for card in cards if card["tool_name"] == SUBAGENT_GROUP_TOOL_NAME]
    while groups:
        group = groups.pop()
        if not isinstance(group, dict):
            continue
        credited = _CreditedSubagent.model_validate(group)
        if credited.subagent_name:
            names[credited.subagent_id] = credited.subagent_name
        groups.extend(credited.nested_subagents)
    return names


class _CreditedSubagent(BaseModel):
    """The part of a subagent group card that says who made the cards under it."""

    model_config = ConfigDict(extra="ignore")

    subagent_id: str
    subagent_name: str | None = None
    nested_subagents: list[object] = []


def _reported(finished: WorkFinished) -> str:
    """Return the work's report with what it made and what the review of its declared outcome adds."""
    parts = (finished.report, _made_note(finished.made), finished.note)
    return "\n\n".join(part for part in parts if part)


def _made_note(made: Sequence[MadeInApp]) -> str:
    """Return the record of what work made in the user's apps; empty when it made nothing."""
    if not made:
        return ""
    lines = (
        WORK_MADE_LINE.format(
            tool=thing.tool,
            arguments=json.dumps(thing.arguments, ensure_ascii=False),
            returned=json.dumps(thing.returned, ensure_ascii=False),
        )
        for thing in made
    )
    return WORK_MADE_NOTE.format(made="\n".join(lines))


def _message(logged: LoggedEntry, text: str, suffix: str = "") -> HumanMessage:
    return HumanMessage(
        content=text,
        id=f"{entry_message_id(logged.entry.id)}{suffix}",
        additional_kwargs={LOG_SEQ: logged.seq},
    )


def _stop_recorded(thread: Sequence[AnyMessage], stop_seq: int) -> bool:
    """Return True when the thread already holds an interruption marker after every input older than the stop."""
    older = [
        index
        for index, message in enumerate(thread)
        if isinstance(seq := message.additional_kwargs.get(LOG_SEQ), int) and seq < stop_seq
    ]
    if not older:
        return False
    return any(
        message.additional_kwargs.get(_SOURCE_KEY) == INTERRUPTION_SOURCE
        for message in thread[older[-1] + 1 :]
    )
