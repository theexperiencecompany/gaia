"""Cut a conversation's log into the passages memory searches: a pure function of the log.

An exchange is a user's message and everything GAIA said until their next one. The message is
kept alone, and statement by statement when it holds several sentences, because an aside ("by the way, I moved
to Goa") drowns in what is around it. The exchange is kept whole, in overlapping windows, so a
detail of a reply can be quoted.
An exchange in which the user had something forgotten is left out: the request repeats it.
"""

from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import datetime
import re
from typing import override

from pydantic import BaseModel, ConfigDict

from app.constants.memory import (
    FORGET_MEMORY_TOOL,
    PASSAGE_MAX_CHARS,
    PASSAGE_OPENING_CHARS,
    PASSAGE_OVERLAP_CHARS,
    PASSAGES_PER_EXCHANGE,
    SAID_MAX_CHARS,
    SENTENCE_MAX_CHARS,
    SENTENCE_MIN_CHARS,
    SENTENCES_PER_MESSAGE,
    PassageKind,
)
from app.db.vector.memory_chats import Passage
from app.models.conversation_log_models import LoggedEntry, Notice, Reply, UserMessage
from shared.py.conversation_wire import ToolDataEntry

#: After a full stop, question or exclamation mark and a space (none in Chinese or Japanese), or a new line.
_SENTENCE_END = re.compile(r"(?<=[.!?…।])\s+|(?<=[。！？])|\n+")


_QUESTION_MARKS = ("?", "？", "؟")


class _ToolCall(BaseModel):
    """Which tool a stored card's data says was called; other cards name none."""

    model_config = ConfigDict(extra="ignore")

    tool_name: object = None


@dataclass(frozen=True)
class _Line:
    seq: int
    at: datetime
    by_user: bool
    text: str
    forgot: bool = False

    @override
    def __str__(self) -> str:
        return f"{'user' if self.by_user else 'gaia'}: {self.text}"


def passages(entries: Iterable[LoggedEntry]) -> Iterator[Passage]:
    """Yield the passages of a run of log entries, in order."""
    exchange: list[_Line] = []
    for line in _spoken(entries):
        if line.by_user and exchange:
            yield from _exchange_passages(exchange)
            exchange = []
        exchange.append(line)
    if exchange:
        yield from _exchange_passages(exchange)


def _spoken(entries: Iterable[LoggedEntry]) -> Iterator[_Line]:
    for logged in entries:
        entry = logged.entry
        if isinstance(entry, UserMessage | Reply | Notice) and entry.text.strip():
            yield _Line(
                logged.seq,
                logged.at,
                isinstance(entry, UserMessage),
                entry.text,
                forgot=isinstance(entry, Reply) and any(map(_is_forgetting, entry.tool_data)),
            )


def _is_forgetting(card: ToolDataEntry) -> bool:
    data = card["data"]
    return isinstance(data, dict) and _ToolCall.model_validate(data).tool_name == FORGET_MEMORY_TOOL


def _exchange_passages(lines: list[_Line]) -> Iterator[Passage]:
    if any(line.forgot for line in lines):
        return
    opening = lines[0]
    if opening.by_user:
        said = opening.text[:SAID_MAX_CHARS]
        yield Passage(opening.seq, PassageKind.SAID, 0, opening.at, said)
        for part, sentence in enumerate(_sentences(opening.text)):
            yield Passage(opening.seq, PassageKind.SENTENCE, part, opening.at, sentence)
        if len(lines) == 1 and len(opening.text) <= SAID_MAX_CHARS:
            return
    whole = "\n".join(map(str, lines))
    for part, window in enumerate(_windows(whole, str(opening)[:PASSAGE_OPENING_CHARS])):
        yield Passage(opening.seq, PassageKind.EXCHANGE, part, opening.at, window)


def _sentences(text: str) -> list[str]:
    """Return what a message of several sentences states, a short one joined to the next.

    Its questions are left out: "any suggestions?" would be found for every request that ends so.
    """
    found: list[str] = []
    for piece in filter(None, map(str.strip, _SENTENCE_END.split(text))):
        if found and len(found[-1]) < SENTENCE_MIN_CHARS:
            found[-1] = f"{found[-1]} {piece}"
        elif len(found) == SENTENCES_PER_MESSAGE:
            break
        else:
            found.append(piece)
    if len(found) == 1:
        return []
    return [piece[:SENTENCE_MAX_CHARS] for piece in found if not piece.endswith(_QUESTION_MARKS)]


def _windows(text: str, opening: str) -> Iterator[str]:
    """Yield text whole, or as overlapping windows that each open with what they answer."""
    yield text[:PASSAGE_MAX_CHARS]
    step = PASSAGE_MAX_CHARS - PASSAGE_OVERLAP_CHARS
    last = min(len(text) - PASSAGE_OVERLAP_CHARS, step * PASSAGES_PER_EXCHANGE)
    for start in range(step, last, step):
        yield f"{opening}\n...\n{text[start : start + PASSAGE_MAX_CHARS]}"
