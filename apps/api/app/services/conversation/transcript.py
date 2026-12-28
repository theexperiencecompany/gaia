"""A stored chat as text GAIA can read: who said what, each tool call and what came back, approvals and failures.

Short by default, whole on request: a page of a chat fits in one tool answer, and one call can be
opened to see everything it was given and returned.
"""

from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
import json

from pydantic import BaseModel, ConfigDict

from app.constants.chat import SUBAGENT_GROUP_TOOL_NAME, TOOL_CALLS_CARD
from app.constants.conversation import (
    CHAT_CALL_MAX_CHARS,
    CHAT_LINE_CALL_CHARS,
    CHAT_LINE_TEXT_CHARS,
)
from app.db.repositories.conversation_log import conversation_log_repository
from app.models.conversation_log_models import (
    ApprovalDecided,
    ApprovalRequested,
    BargeIn,
    Entry,
    LoggedEntry,
    Notice,
    Reply,
    ReplySettled,
    StopRequested,
    TodoWoke,
    UserMessage,
    WaitMet,
    WorkFinished,
    WorkflowFired,
    WorkStarted,
)
from app.services.conversation.tool_cards import REASONING_STEP
from app.services.timeline.failure import without_labelled_secrets
from app.utils.timezone import Timezone
from shared.py.conversation_wire import ReplyOutcome, ToolDataEntry

#: How a reply can end that its own text does not show.
_WORTH_SAYING = (ReplyOutcome.FAILED, ReplyOutcome.STOPPED)


class ToolCallSeen(BaseModel):
    """One tool call as a card stores it."""

    model_config = ConfigDict(extra="ignore")

    tool_name: str = ""
    tool_call_id: str | None = None
    inputs: object = None
    output: str | None = None
    failed: bool = False
    output_original_length: int | None = None

    @property
    def arguments(self) -> str:
        """The call's arguments as one line of JSON."""
        return (
            "" if self.inputs is None else json.dumps(self.inputs, ensure_ascii=False, default=str)
        )


class _Group(BaseModel):
    """A subagent's card: its calls, and the subagents it started."""

    model_config = ConfigDict(extra="ignore")

    tool_calls: list[object] = []
    nested_subagents: list[object] = []


@dataclass(frozen=True)
class PageAsked:
    """Which size entries of a chat to read: the newest, or those before or after a number."""

    size: int
    before: int | None = None
    after: int | None = None
    whole: bool = False


@dataclass(frozen=True)
class ChatPage:
    """A stretch of a chat as text, and where the rest of it is."""

    lines: list[str]
    first_seq: int
    last_seq: int
    head: int


def calls_in(cards: Sequence[ToolDataEntry]) -> Iterator[ToolCallSeen]:
    """Yield every tool call the cards hold, a subagent's among them, in order; thinking is left out."""
    for card in cards:
        data = card["data"]
        if card["tool_name"] == TOOL_CALLS_CARD:
            yield from _seen(data if isinstance(data, list) else [data])
        elif card["tool_name"] == SUBAGENT_GROUP_TOOL_NAME:
            yield from _group_calls(data)


def _group_calls(data: object) -> Iterator[ToolCallSeen]:
    group = _Group.model_validate(data if isinstance(data, dict) else {})
    yield from _seen(group.tool_calls)
    for nested in group.nested_subagents:
        yield from _group_calls(nested)


def _seen(calls: Sequence[object]) -> Iterator[ToolCallSeen]:
    for call in calls:
        if not isinstance(call, dict):
            continue
        seen = ToolCallSeen.model_validate(call)
        if seen.tool_name != REASONING_STEP:
            yield seen


def _cut(text: str, limit: int) -> str:
    flat = without_labelled_secrets(" ".join(text.split()))
    return flat if len(flat) <= limit else f"{flat[:limit]}... ({len(flat)} characters)"


def _call_line(call: ToolCallSeen) -> str:
    ended = "FAILED" if call.failed else "ok"
    returned = _cut(call.output, CHAT_LINE_CALL_CHARS) if call.output else "nothing kept"
    opens = f" [call={call.tool_call_id}]" if call.tool_call_id else ""
    arguments = _cut(call.arguments, CHAT_LINE_CALL_CHARS)
    return f"   used {call.tool_name}({arguments}) {ended}: {returned}{opens}"


def _said(entry: Entry, text_chars: int) -> list[str]:
    """Return an entry as lines without their number and time; empty for one that says nothing on its own."""
    lines: list[str]
    match entry:
        case UserMessage() as message:
            files = ", ".join(file.filename for file in message.files)
            attached = f" [attached: {files}]" if files else ""
            lines = [f"USER ({message.surface.value}): {_cut(message.text, text_chars)}{attached}"]
        case Reply() as reply:
            text = [f"GAIA: {_cut(reply.text, text_chars)}"] if reply.text else []
            lines = [*text, *map(_call_line, calls_in(reply.tool_data))]
        case Notice() as notice:
            lines = [f"GAIA ({notice.origin}): {_cut(notice.text, text_chars)}"]
        case WorkFinished() as work:
            head = f"background work {work.outcome.value} [{work.task_id}]"
            calls = map(_call_line, calls_in(work.tool_data))
            lines = [f"-- {head}: {_cut(work.report, text_chars)}", *calls]
        case BargeIn():
            lines = []
        case ReplySettled(outcome=outcome) if outcome not in _WORTH_SAYING:
            lines = []
        case _:
            lines = [f"-- {_happened(entry)}"]
    return lines


def _happened(
    entry: ReplySettled
    | WorkStarted
    | ApprovalRequested
    | ApprovalDecided
    | WorkflowFired
    | TodoWoke
    | StopRequested
    | WaitMet,
) -> str:
    """Say in one line what happened in the chat that nobody said."""
    match entry:
        case ReplySettled() as settled:
            why = f" ({settled.failure.value})" if settled.failure else ""
            line = f"the reply {settled.outcome.value}{why}"
        case WorkStarted() as work:
            line = f"background work started [{work.task_id}]"
        case ApprovalRequested() as asked:
            line = f"asked the user to allow: {asked.description.headline}"
        case ApprovalDecided() as decided:
            by = f" by {decided.decider.value}" if decided.decider else ""
            ran = f", then {decided.action.value}" if decided.action else ""
            line = f"that was {decided.outcome.value}{by}{ran}"
        case WorkflowFired(run=run):
            line = f'the workflow "{run.workflow.title}" fired'
        case TodoWoke(run=run):
            line = f'the todo "{run.title}" woke ({run.wake.kind.value})'
        case StopRequested() as stop:
            line = f"stopped by {stop.by.value}"
        case WaitMet() as met:
            line = f"the user did what was waited on: {met.subject_name}"
    return line


def _numbered(logged: LoggedEntry, zone: Timezone, text_chars: int) -> list[str]:
    first, *rest = _said(logged.entry, text_chars) or [""]
    if not first:
        return []
    return [f"#{logged.seq} {logged.at.astimezone(zone.tzinfo):%b %d %H:%M} {first}", *rest]


async def read_page(
    user_id: str, conversation_id: str, zone: Timezone, asked: PageAsked
) -> ChatPage | None:
    """Read the asked page of the user's chat; None when they have no such chat."""
    head = await conversation_log_repository.log_head(conversation_id, user_id=user_id)
    if asked.after is not None:
        start, end = asked.after + 1, min(asked.after + asked.size, head)
    else:
        end = head if asked.before is None else min(asked.before - 1, head)
        start = max(end - asked.size + 1, 1)
    entries = await conversation_log_repository.read_log(
        conversation_id, user_id=user_id, after_seq=start - 1, through_seq=end
    )
    if entries is None:
        return None
    text_chars = CHAT_CALL_MAX_CHARS if asked.whole else CHAT_LINE_TEXT_CHARS
    lines = [line for logged in entries for line in _numbered(logged, zone, text_chars)]
    return ChatPage(lines, start, end, head)


async def read_call(user_id: str, conversation_id: str, tool_call_id: str) -> str | None:
    """Return one tool call whole, as far as it was kept; None when the chat holds no such call."""
    entries = await conversation_log_repository.read_log(conversation_id, user_id=user_id)
    for logged in reversed(entries or []):
        cards = logged.entry.tool_data if isinstance(logged.entry, Reply | WorkFinished) else ()
        for call in calls_in(cards):
            if call.tool_call_id != tool_call_id:
                continue
            output = without_labelled_secrets(call.output or "")
            kept = (
                f" (the first {len(output)} of {call.output_original_length} characters it returned)"
                if call.output_original_length
                else ""
            )
            return "\n".join(
                [
                    f"{call.tool_name}, {'FAILED' if call.failed else 'ok'}, in #{logged.seq}",
                    f"given: {without_labelled_secrets(call.arguments)[:CHAT_CALL_MAX_CHARS]}",
                    f"returned{kept}: {output[:CHAT_CALL_MAX_CHARS] or 'nothing kept'}",
                ]
            )
    return None


def ago(moment: datetime | None) -> str:
    """Return how long ago a chat was last active, in its largest unit."""
    if moment is None:
        return "never"
    seconds = int((datetime.now(UTC) - moment).total_seconds())
    for size, unit in ((86400, "d"), (3600, "h"), (60, "m")):
        if seconds >= size:
            return f"{seconds // size}{unit} ago"
    return "just now"
