"""Check the chat agent's reasons before an open item takes its answer: the one owner of that rule.

The agent quotes the user's words, names the parts of the message it acts on as new requests,
and says why the words are this item's: the message names what the item is about, the item was
the last thing GAIA sent before it, or the platform says the message replies to the item's
message. Code checks each against the message and the conversation log, so a request is never
read as an answer to something that was only waiting nearby. One message may also decide
several numbered approvals at once, counting them ("send all but the second").
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import datetime
import re
from typing import TYPE_CHECKING, Literal, cast, get_args

from app.db.repositories.conversation_log import conversation_log_repository
from app.models.conversation_log_models import (
    ApprovalDecided,
    ApprovalRequested,
    BargeIn,
    Entry,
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

if TYPE_CHECKING:
    # open_items answers through this check, so it cannot be imported at run time.
    from app.services.hil.open_items import OpenItem

#: Why the agent reads the user's words as this item's answer.
Anchor = Literal["follows", "named", "reply_to", "several"]
_ANCHORS = cast("tuple[Anchor, ...]", get_args(Anchor))
#: How far back the log is read for what GAIA last sent before the message.
_LOOKBACK = 40
#: The end of a refusal when no reason ties the message to the item.
_NOTHING_TIES = (
    "Nothing ties their message to this item, so leave it waiting: handle what the message "
    "asks for, and ask which item they meant only if it asks for nothing."
)
#: The end of a refusal when another reason does tie them.
_HOLDS_HINT = (
    " Here {anchors} holds: call answer_open_item again with anchor='{first}' if their words "
    "answer it."
)
#: The words that count waiting items instead of naming one: how many, or which by place or number.
_COUNTS = re.compile(
    r"\b(?:all|both|each|every|everything|rest|others?|first|second|third|fourth|fifth|last|\d+(?:st|nd|rd|th)?)\b"
)
_APOSTROPHES = str.maketrans({"’": "'", "‘": "'"})


@dataclass(frozen=True)
class Justification:
    """The agent's reasons for one answer: the user's words, the requests beside them, and why this item."""

    user_words: str
    anchor: Anchor
    requests: tuple[str, ...] = ()
    choice: str | None = None
    # The item the agent means by its id, in the item's own name: one message for several mixes ids up.
    item_name: str | None = None
    # The same turn also hands work off, so the message holds a request.
    handing_off: bool = False


@dataclass(frozen=True)
class SaidTurn:
    """The user's message an answer is read from, and the log entries before it, oldest first."""

    message: UserMessage
    before: tuple[Entry, ...]
    # The entry the message replies to, read by its id however long ago it was sent.
    replied: Entry | None = None
    # When the message was logged; None where no log says.
    at: datetime | None = None


async def load_said_turn(conversation_id: str, user_id: str, seq: int) -> SaidTurn | None:
    """Return the user's message at seq with what came before it; None when seq holds no user message."""
    logged = await conversation_log_repository.read_log(
        conversation_id, user_id=user_id, after_seq=max(0, seq - _LOOKBACK), through_seq=seq
    )
    if not logged or not isinstance(message := logged[-1].entry, UserMessage):
        return None
    replied = None
    if message.reply_to is not None:
        found = await conversation_log_repository.read_log(
            conversation_id, user_id=user_id, ids=[message.reply_to]
        )
        replied = found[0].entry if found else None
    earlier = [entry.entry for entry in logged[:-1]]
    if isinstance(replied, Reply) and replied.narrates:
        # The work a reply narrates is read by its task, however long ago it ended.
        narrated = await conversation_log_repository.read_task_entries(
            conversation_id, user_id=user_id, through_seq=seq, task_ids=replied.narrates
        )
        known = {entry.id for entry in earlier}
        earlier = [e.entry for e in narrated or [] if e.entry.id not in known] + earlier
    return SaidTurn(
        message=message,
        before=tuple(earlier),
        replied=replied,
        at=logged[-1].at,
    )


def refusal(
    item: OpenItem, why: Justification, said: SaidTurn, rivals: Sequence[OpenItem] = ()
) -> str | None:
    """Return, in words for the agent, why the answer cannot stand; None when every check holds."""
    return words_refusal(item, why, said) or reason_refusal(item, why, said, rivals)


def words_refusal(item: OpenItem, why: Justification, said: SaidTurn) -> str | None:
    """Return why the quoted words cannot be an answer at all: not the user's, or a request's; None when they can.

    Checked before an unsure answer is let through, since a request is never a question to ask back.
    """
    if _asked_after(item, said):
        return (
            f"That isn't recorded: their message came before “{item.summary}” was asked, so "
            "it can't answer it. Leave it waiting."
        )
    text = _plain(said.message.text)
    quoted = [why.user_words, *why.requests]
    if any(not _plain(words) or not _spans(text, _plain(words)) for words in quoted):
        return (
            "That isn't recorded: the quote has to be words the user actually wrote in this "
            "message, and they didn't write that. Leave the item waiting."
        )
    if why.handing_off and not why.requests:
        return (
            "That isn't recorded: you're also handing off a request from this message. Name "
            "its words in requests, so they aren't read as this answer too."
        )
    if not _free_of_requests(text, _plain(why.user_words), [_plain(r) for r in why.requests]):
        return (
            f"That isn't recorded: those words include the request you're acting on, so they "
            f"don't answer “{item.summary}”. Quote only the part that answers it, without the "
            "request's words, or leave it waiting."
        )
    return None


def reason_refusal(
    item: OpenItem, why: Justification, said: SaidTurn, rivals: Sequence[OpenItem] = ()
) -> str | None:
    """Return why the reason or the choice does not hold for this item; None when both do.

    rivals are the other open items: a reason that holds for one of them as well ties the
    message to neither.
    """
    refused = _anchor_refusal(item, why, said, rivals)
    if why.anchor == "several" and refused is None:
        return _misnamed(item, why.item_name, rivals)
    holding = [a for a in _ANCHORS if a != why.anchor and _holds(item, a, why, said, rivals)]
    if refused is not None and "several" in holding:
        return refused + _HOLDS_HINT.format(anchors="several", first="several")
    # An item asked after the message could not have been meant by it.
    shared = [
        rival
        for rival in rivals
        if not _asked_after(rival, said) and _anchor_refusal(rival, why, said, ()) is None
    ]
    if refused is None and shared:
        named = " or ".join(f"“{other.summary}”" for other in (item, *shared))
        return (
            f"That isn't recorded: that reason fits more than one item ({named}), so ask "
            "them which they meant."
        )
    if refused is not None and len(shared) == 1:
        (meant,) = shared
        return (
            f"{refused} Their words fit “{meant.summary}” instead: call answer_open_item again "
            f"with item_id={meant.id!r} if that is the one they answered."
        )
    if refused is not None:
        hint = (
            _HOLDS_HINT.format(anchors=" or ".join(holding), first=holding[0])
            if holding
            else f" {_NOTHING_TIES}"
        )
        return refused + hint
    return choice_refusal(item, why.choice)


def untied_refusal(
    item: OpenItem, why: Justification, said: SaidTurn, rivals: Sequence[OpenItem] = ()
) -> str | None:
    """Return why the message can't be about the item at all: no reason ties them; None when one could."""
    if any(_holds(item, a, why, said, rivals) for a in _ANCHORS):
        return None
    return f"“{item.summary}” isn't what they answered. {_NOTHING_TIES}"


def _holds(
    item: OpenItem, anchor: Anchor, why: Justification, said: SaidTurn, rivals: Sequence[OpenItem]
) -> bool:
    return _anchor_refusal(item, replace(why, anchor=anchor), said, rivals) is None


def _asked_after(item: OpenItem, said: SaidTurn) -> bool:
    """Return whether the item was asked after the message was sent."""
    return said.at is not None and item.created_at is not None and said.at < item.created_at


def _anchor_refusal(
    item: OpenItem, why: Justification, said: SaidTurn, rivals: Sequence[OpenItem]
) -> str | None:
    match why.anchor:
        case "named":
            quote = _plain(why.user_words)
            if any(_spans(quote, _plain(name)) for name in item.names):
                return None
            named = " or ".join(item.names)
            return (
                f"That isn't recorded: the quote doesn't name what “{item.summary}” is about"
                f"{f' ({named})' if named else ''}."
            )
        case "follows":
            if _is_items(item, _last_sent(said.before), said.before):
                return None
            return (
                f"That isn't recorded: “{item.summary}” wasn't the last thing GAIA sent before "
                "their message."
            )
        case "reply_to":
            if said.replied is not None and _is_items(item, said.replied, said.before):
                return None
            return f"That isn't recorded: their message isn't a reply to “{item.summary}”."
        case "several":
            return _count_refusal(item, why, said, rivals)


def _misnamed(item: OpenItem, named: str | None, rivals: Sequence[OpenItem]) -> str | None:
    """Return why the name given is not this item's alone; None when it tells it from the others."""
    shared = {_plain(name) for rival in rivals for name in rival.names}
    own = [name for name in item.names if _plain(name) not in shared] or [item.summary]
    if named and any(_spans(_plain(named), _plain(name)) for name in (*own, item.summary)):
        return None
    return (
        f"That isn't recorded: item_id={item.id!r} is “{own[0]}”, and item_name says "
        f"“{named or 'nothing'}”. Match each part of their message to its item by name, then call "
        "again with the item_id and item_name of the same line."
    )


def _count_refusal(
    item: OpenItem, why: Justification, said: SaidTurn, rivals: Sequence[OpenItem]
) -> str | None:
    """Return why a message counting the waiting items does not decide this one; None when it does."""
    if item.number is None:
        return f"That isn't recorded: “{item.summary}” has no number, so no count includes it."
    if _COUNTS.search(_plain(why.user_words)) is None:
        return "That isn't recorded: the quote doesn't say all, which or how many."
    last = _last_sent(said.before)
    numbered = [item, *(rival for rival in rivals if rival.number is not None)]
    if any(_is_items(one, last, said.before) for one in numbered) or _tells_of_asking(
        {one.id for one in numbered}, last, said.before
    ):
        return None
    return "That isn't recorded: what GAIA last sent before their message wasn't asking about them."


def _tells_of_asking(asked: set[str], entry: Entry | None, before: Sequence[Entry]) -> bool:
    """Return whether entry is GAIA's reply telling of work that, or whose subagent, asked one of these approvals."""
    if not isinstance(entry, Reply):
        return False
    for at, request in enumerate(before):
        if not isinstance(request, ApprovalRequested) or request.approval_id not in asked:
            continue
        # Asked while the work ran: it ended after the request, and did not start after it.
        later = [
            type(work)
            for work in before[at:]
            if isinstance(work, WorkStarted | WorkFinished) and work.task_id in entry.narrates
        ]
        if later == [WorkFinished]:
            return True
    return False


def offers_choice(item: OpenItem, choice: str) -> bool:
    """Whether the item offers that option; a question with no options offers none."""
    return _plain(choice) in {_plain(c) for c in item.choices}


def choice_refusal(item: OpenItem, choice: str | None) -> str | None:
    if not item.choices or (choice is not None and offers_choice(item, choice)):
        return None
    offered = " or ".join(f"“{c}”" for c in item.choices)
    return f"That isn't recorded: “{item.summary}” offered {offered}; pass the one they chose in choice."


def _last_sent(before: Sequence[Entry]) -> Entry | None:
    """Return what GAIA last sent before the message, or None when the user spoke last or nothing was sent."""
    for entry in reversed(before):
        match entry:
            case UserMessage():
                return None
            case Notice() | ApprovalRequested():
                return entry
            case Reply(text=text) if text.strip():
                return entry
            case (
                StopRequested()
                | BargeIn()
                | WorkflowFired()
                | TodoWoke()
                | WorkStarted()
                | ApprovalDecided()
                | WorkFinished()
                | Reply()
                | ReplySettled()
                | WaitMet()
            ):
                pass
    return None


def _is_items(item: OpenItem, entry: Entry | None, before: Sequence[Entry]) -> bool:
    """Return whether entry is the item's own ask: its approval request, the notice or reply carrying its words, or the reply narrating the work that asked it."""
    match entry:
        case ApprovalRequested(approval_id=approval_id):
            return approval_id == item.id
        case Notice(text=text):
            return _plain(item.summary) in _plain(text)
        case Reply(text=text, narrates=narrates):
            asked = _plain(item.summary)
            return asked in _plain(text) or any(
                isinstance(earlier, WorkFinished)
                and earlier.awaits_decision
                and earlier.task_id in narrates
                and asked in _plain(earlier.report)
                for earlier in before
            )
        case (
            None
            | UserMessage()
            | StopRequested()
            | BargeIn()
            | WorkflowFired()
            | TodoWoke()
            | WorkStarted()
            | ApprovalDecided()
            | WorkFinished()
            | ReplySettled()
            | WaitMet()
        ):
            pass
    return False


def _free_of_requests(text: str, words: str, requests: list[str]) -> bool:
    """Return whether some occurrence of words in text overlaps no occurrence of any request."""
    taken = [span for request in requests for span in _spans(text, request)]
    return any(
        all(end <= start or begin >= stop for start, stop in taken)
        for begin, end in _spans(text, words)
    )


def _spans(text: str, words: str) -> list[tuple[int, int]]:
    """Return where words stand in text as whole words: an edge that is a letter or digit may not touch another."""
    if not words:
        return []
    left = r"(?<!\w)" if words[0].isalnum() else ""
    right = r"(?!\w)" if words[-1].isalnum() else ""
    # A lookahead finds every start, so overlapping occurrences are each found.
    pattern = f"(?={left}{re.escape(words)}{right})"
    return [(found.start(), found.start() + len(words)) for found in re.finditer(pattern, text)]


def _plain(text: str) -> str:
    # Both sides of every comparison are joined alike, so the joiner is never observed.
    return " ".join(text.translate(_APOSTROPHES).casefold().split())  # pragma: no mutate
