"""A reply's text as it streams, and the bubble deltas that carry it to clients.

The server turns text into bubbles in one place, screen_bubbles, for the live deltas and the settled
screen alike, and shown text only grows: a client only appends to the bubble a delta names.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
import re

from app.constants.agents import AGENT_TAG_NAMES_PATTERN, AgentTag
from app.constants.comms import TURN_ENDING_TOOL_NAMES
from app.models.conversation_frame_models import MessageBoundaryEvent, ResponseEvent
from app.utils.errors import ShownTextTakenBackError
from app.utils.file_links import FileLinks, unfinished_path_start
from app.utils.message_breaks import shown_so_far, split_message_bubbles
from shared.py.conversation_wire import NEW_MESSAGE_BREAKER, BubbleTextDelta

#: A framed payload, open to the end when the echo stops before it closes, an opener
#: the text ends inside, or a stray closer.
_AGENT_PAYLOAD_PATTERN = re.compile(
    rf"<({AGENT_TAG_NAMES_PATTERN})(?:\s[^>]*)?>.*?(?:</\1\s*>|\Z)"
    rf"|<(?:{AGENT_TAG_NAMES_PATTERN})\s[^>]*\Z"
    rf"|</(?:{AGENT_TAG_NAMES_PATTERN})\s*>",
    re.IGNORECASE | re.DOTALL,
)

#: The end of streamed text that may still become a tag: "<", "<deliv", "</deliv", "<last_run a=".
_AGENT_TAG_TAIL_PATTERN = re.compile(
    "</?(?:"
    + "|".join(sorted({re.escape(tag[:end]) for tag in AgentTag for end in range(len(tag) + 1)}))
    + rf"|(?:{AGENT_TAG_NAMES_PATTERN})\s[^>]*)$",
    re.IGNORECASE,
)


_TURN_ENDING_NAMES = "|".join(sorted(TURN_ENDING_TOOL_NAMES))

# A call's arguments: plain characters, or quoted text that may hold parentheses.
_CALL_ARGS = r"""(?:[^()'"\n]|'[^'\n]*'|"[^"\n]*")*"""
_TOOL_CALL = rf"(?:{_TURN_ENDING_NAMES})\({_CALL_ARGS}\)[ \t]*"

#: Where an echoed call starts: its own line, or after a sentence's end. Never mid-sentence, so
#: a word like "answer" streams as it arrives instead of waiting to see if it opens a call.
_SENTENCE_END = r"(?<=[.!?:])"

#: Turn-ending tool calls the model wrote as text instead of calling them, ending their line:
#: alone on the line (taken with its newline) or after a sentence on it (eol keeps the newline).
_TOOL_CALL_ECHO_PATTERN = re.compile(
    rf"^[ \t]*(?:{_TOOL_CALL})+(?:\n|\Z)|{_SENTENCE_END}[ \t]+(?:{_TOOL_CALL})+(?P<eol>\n|\Z)",
    re.MULTILINE,
)

#: The end of streamed text that may still become such a call: "answ", "answered([3", "answered([31])".
_TOOL_CALL_TAIL_PATTERN = re.compile(
    rf"(?:(?:^|(?<=\n))[ \t]*|{_SENTENCE_END}[ \t]+)(?:{_TOOL_CALL})*(?:"
    + "|".join(
        sorted(
            {
                re.escape(name[:end])
                for name in TURN_ENDING_TOOL_NAMES
                for end in range(1, len(name) + 1)
            }
        )
    )
    + rf"|(?:{_TURN_ENDING_NAMES})\({_CALL_ARGS}(?:'[^'\n]*|\"[^\"\n]*)?\)?[ \t]*)\Z"
)


def _strip_internal_agent_tags(text: str) -> str:
    """Remove every internal payload a model echoed into user-facing text, framing and body alike."""
    return _AGENT_PAYLOAD_PATTERN.sub("", text)


def _bubbles(text: str) -> list[str]:
    """Split text into the bubbles a client is shown, without any internal marker the model echoed."""
    bubbles = (
        _TOOL_CALL_ECHO_PATTERN.sub(lambda echo: echo.group("eol") or "", bubble).strip()
        for bubble in split_message_bubbles(_strip_internal_agent_tags(text))
    )
    return [bubble for bubble in bubbles if bubble]


def _agent_tag_tail_start(text: str) -> int:
    """Return where streamed text may still be writing an internal tag or call; len(text) when it is not."""
    starts = [
        found.start()
        for pattern in (_AGENT_TAG_TAIL_PATTERN, _TOOL_CALL_TAIL_PATTERN)
        if (found := pattern.search(text))
    ]
    # Equivalent under mutation: a slice to None and to len(text) keep the same text.
    return min(starts, default=len(text))  # pragma: no mutate


@dataclass(frozen=True)
class ReplyText:
    """The raw text of the messages a reply kept, each later one opened by a break."""

    raw: str = ""
    # Where in raw the message still streaming begins.
    message_start: int = 0
    # A kept message just ended: the next text opens a new bubble.
    break_pending: bool = False

    @classmethod
    def kept(cls, text: str) -> ReplyText:
        """Return text as one whole kept message, so the next chunk opens a bubble below it."""
        ended = _strip_internal_agent_tags(text)
        return cls(raw=ended, message_start=len(ended), break_pending=bool(ended))

    def take(self, payload: ResponseEvent | MessageBoundaryEvent) -> ReplyText:
        """Fold one streamed chunk or message boundary; text only ever grows."""
        match payload:
            case ResponseEvent(response=chunk) if self.break_pending:
                raw = f"{self.raw}{NEW_MESSAGE_BREAKER}"
                return ReplyText(raw=raw + chunk, message_start=len(raw))
            case ResponseEvent(response=chunk):
                return replace(self, raw=self.raw + chunk)
            case MessageBoundaryEvent():
                # A payload left open ends with its message, so it can't hide the next one.
                ended = _strip_internal_agent_tags(self.raw[self.message_start :])
                raw = self.raw[: self.message_start] + ended
                # An empty message (a tool call alone) keeps the break an earlier one left pending.
                return ReplyText(
                    raw=raw, message_start=len(raw), break_pending=bool(ended) or self.break_pending
                )

    @property
    def text(self) -> str:
        """Return the bubbles joined by the break: the text a reply entry stores."""
        return _joined_bubbles(self.raw)

    @property
    def shown(self) -> str:
        """Return the text a client may see yet: all of it but a break, sandbox path or internal tag the open message is still writing."""
        if len(self.raw) == self.message_start:
            return self.text
        open_message = shown_so_far(self.raw[self.message_start :])
        open_message = open_message[: unfinished_path_start(open_message)]
        # The tail is read on the text a client sees: a closed tag is gone, so a call may follow it.
        visible = _strip_internal_agent_tags(open_message)
        return _joined_bubbles(
            self.raw[: self.message_start] + visible[: _agent_tag_tail_start(visible)]
        )


def _joined_bubbles(raw: str) -> str:
    return NEW_MESSAGE_BREAKER.join(_bubbles(raw))


def screen_bubbles(text: str, conversation_id: str, links: FileLinks) -> tuple[str, ...]:
    """Return the bubbles every client shows for a reply's text, live or settled: sandbox paths resolved, then split, internal markers gone."""
    return tuple(_bubbles(links.resolve(text, conversation_id)))


def bubble_deltas(shown: Sequence[str], now: Sequence[str]) -> list[BubbleTextDelta]:
    """Return the deltas that carry a client from the shown bubbles to now: text only appends.

    The one place shown text is guarded: now short of shown is held until it reads past it, and
    now that changes shown text raises, since no client takes back what it showed.
    """
    if NEW_MESSAGE_BREAKER.join(shown).startswith(NEW_MESSAGE_BREAKER.join(now)):
        return []
    rewrites = list(now[: max(len(shown) - 1, 0)]) != list(shown[:-1]) or len(now) < len(shown)
    if rewrites or (shown and not now[len(shown) - 1].startswith(shown[-1])):
        raise ShownTextTakenBackError(
            message="a reply's bubbles would change text a client already showed",
            meta={"shown": list(shown), "now": list(now)},
        )
    return [
        BubbleTextDelta(bubble=bubble, text=now[bubble][len(before) :])
        for bubble in range(len(now))
        if now[bubble] != (before := shown[bubble] if bubble < len(shown) else "")
    ]
