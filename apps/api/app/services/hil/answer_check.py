"""Check the facts of an answer before an open item takes it: the one owner of that rule.

What the user's message means is the chat agent's to read, in whatever words or language it
comes. Code checks only what it can know: the item was already asked, the number and name given
are one item's (one message may answer several, and a slip would decide the wrong one), a choice
was one offered, and the words passed on as a question's answer are ones the user typed, not a
request the agent acts on.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
import re
from typing import TYPE_CHECKING

from app.db.repositories.conversation_log import conversation_log_repository
from app.models.conversation_log_models import UserMessage
from app.services.hil.errors import OpenItemRefusedError

if TYPE_CHECKING:
    # open_items answers through this check, so it cannot be imported at run time.
    from app.services.hil.open_items import OpenItem

_APOSTROPHES = str.maketrans({"’": "'", "‘": "'"})


@dataclass(frozen=True)
class Justification:
    """What the agent gives for one answer: the user's words, and the requests beside them."""

    user_words: str
    requests: tuple[str, ...] = ()
    choice: str | None = None
    # The same turn also hands work off, so the message holds a request.
    handing_off: bool = False


@dataclass(frozen=True)
class SaidTurn:
    """The user's message an answer is read from."""

    message: UserMessage
    # When the message was logged; None where no log says.
    at: datetime | None = None


async def load_said_turn(conversation_id: str, user_id: str, seq: int) -> SaidTurn | None:
    """Return the user's message at seq; None when seq holds no user message."""
    logged = await conversation_log_repository.read_log(
        conversation_id, user_id=user_id, after_seq=seq - 1, through_seq=seq
    )
    if not logged or not isinstance(message := logged[-1].entry, UserMessage):
        return None
    return SaidTurn(message=message, at=logged[-1].at)


def asked_later_refusal(item: OpenItem, said: SaidTurn) -> str | None:
    """Return why a message sent before the item was asked cannot answer it; None when it came after."""
    if said.at is not None and item.created_at is not None and said.at < item.created_at:
        return (
            f"That isn't recorded: their message came before “{item.summary}” was asked, so "
            "it can't answer it. Leave it waiting."
        )
    return None


def words_refusal(item: OpenItem, why: Justification, said: SaidTurn) -> str | None:
    """Return why the quoted words cannot answer a question: not the user's, or a request's; None when they can.

    Its answer is handed to the work as what the user typed, which may let it act unasked. Checked
    before an unsure answer is let through, since a request is never a question to ask back.
    """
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


def called(waiting: Sequence[OpenItem], name: str, number: int | None = None) -> OpenItem:
    """Return the one waiting item the agent calls by that name, under that number when its line has one.

    The name is the item's own, or its summary; one the others share tells nothing. Raises
    OpenItemRefusedError, in words for the agent, when that is no item or not one alone.
    """
    # A long question cut short still names the one item it is from.
    meant = [item for item in waiting if _goes_by(item, name, waiting)] or [
        item for item in waiting if _spans(_plain(item.summary), _plain(name))
    ]
    if number is None:
        if len(meant) == 1:
            return meant[0]
        found = "More than one item here is" if meant else "Nothing waiting here is"
        raise OpenItemRefusedError(f"{found} called “{name}”. Copy the name from its line.")
    item = next((item for item in waiting if item.number == number), None)
    if item is None and len(meant) == 1 and meant[0].number is None:
        # A question has no number: one made up for it takes nothing from its name.
        return meant[0]
    if item is None:
        raise OpenItemRefusedError(f"No [{number}] is waiting in this chat.")
    if item not in meant:
        raise OpenItemRefusedError(
            f"That isn't recorded: [{number}] is “{_own_names(item, waiting)[0]}”, not “{name}”. "
            f"If their message says {number}, they mean “{_own_names(item, waiting)[0]}”: call "
            f"again with [{number}] and that name. Change the number only if they said the name."
        )
    return item


def _goes_by(item: OpenItem, name: str, waiting: Sequence[OpenItem]) -> bool:
    given = _plain(name)
    return any(_spans(given, _plain(own)) for own in (*_own_names(item, waiting), item.summary))


def _own_names(item: OpenItem, waiting: Sequence[OpenItem]) -> list[str]:
    """Return the names no other waiting item goes by; its summary when it has none."""
    shared = {_plain(name) for other in waiting if other is not item for name in other.names}
    return [name for name in item.names if _plain(name) not in shared] or [item.summary]


def offers_choice(item: OpenItem, choice: str) -> bool:
    """Whether the item offers that option; a question with no options offers none."""
    return _plain(choice) in {_plain(c) for c in item.choices}


def choice_refusal(item: OpenItem, choice: str | None) -> str | None:
    if not item.choices or (choice is not None and offers_choice(item, choice)):
        return None
    offered = " or ".join(f"“{c}”" for c in item.choices)
    return f"That isn't recorded: “{item.summary}” offered {offered}; pass the one they chose in choice."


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
