"""What one chat of the browser stack was shown, oldest first, read from the real bot's transcript.

The bot (gaia-sim serve, bot.py) records every message it sends as a JSONL event:
a bubble it sends and then edits as the reply streams, a notice, a run's photo
(an outbound attachment with its caption, swapped at each step), a backend delivery, a
command's reply, a card (an approval, a connect prompt) as its text. A chat's
transcript holds each message as it reads now: a bubble's or photo's newest edit, never
one it deleted.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import re
import time
from typing import Any

_POLL_SECONDS = 0.2
#: The transcript event types that put something in a chat.
_SEND = "send"
_EDIT = "edit"
_DELETE = "delete"
_DELIVERY = "outbound-delivery"
_ATTACHMENT = "outbound-attachment"
#: The run's one photo, swapped for a later step's.
_PHOTO_EDIT = "photo-edit"
#: A command's reply to the one who sent it.
_EPHEMERAL = "ephemeral"
#: A card (an approval, a connect prompt, a command's answer), recorded as the text the platform shows.
_CARD = "card"


@dataclass
class Delivery:
    """One message the user sees in a chat: its newest text, or a photo and its caption."""

    destination_id: str
    text: str
    #: The photo's file name, for a step photo; None for a text message.
    photo: str | None
    at: float

    @property
    def said(self) -> str:
        """Everything the user reads in it: the text, or a photo's caption."""
        return self.text


@dataclass
class Transcript:
    """Everything shown in one chat, oldest first."""

    destination_id: str
    deliveries: list[Delivery] = field(default_factory=list)
    #: How many step pictures it showed, each swap of the run's one photo among them.
    pictures_shown: int = 0
    #: A bubble's or a photo's delivery by its message id, so an edit or delete finds it.
    _bubbles: dict[str, Delivery] = field(default_factory=dict)

    @property
    def texts(self) -> list[str]:
        return [d.text for d in self.deliveries if d.photo is None]

    def matching(self, pattern: str) -> list[Delivery]:
        return [d for d in self.deliveries if re.search(pattern, d.said, re.IGNORECASE)]

    def apply(self, event: dict[str, Any]) -> None:
        """Apply one of the bot's events addressed to this chat."""
        kind, at = event["type"], time.monotonic()
        if kind == _SEND:
            delivery = Delivery(self.destination_id, event["text"], None, at)
            self._bubbles[event["messageId"]] = delivery
            self.deliveries.append(delivery)
        elif kind == _EDIT:
            self._bubbles[event["messageId"]].text = event["text"]
        elif kind == _DELETE:
            self.deliveries.remove(self._bubbles.pop(event["messageId"]))
        elif kind in (_DELIVERY, _EPHEMERAL, _CARD):
            self.deliveries.append(Delivery(self.destination_id, event["text"], None, at))
        elif kind == _ATTACHMENT:
            photo = Delivery(self.destination_id, event["text"], event["filename"], at)
            self.deliveries.append(photo)
            self.pictures_shown += 1
            if (message_id := event.get("messageId")) is not None:
                self._bubbles[message_id] = photo
        elif kind == _PHOTO_EDIT:
            photo = self._bubbles[event["messageId"]]
            photo.text, photo.photo = event["text"], event["filename"]
            self.pictures_shown += 1


def destination_of(event: dict[str, Any]) -> str | None:
    """Return the chat an event put something in; None for one that shows nothing (typing, an inbound message)."""
    kind = event["type"]
    if kind in (_SEND, _EDIT, _DELETE, _EPHEMERAL, _CARD):
        return str(event["channelId"])
    if kind in (_DELIVERY, _ATTACHMENT, _PHOTO_EDIT):
        return str(event["destinationId"])
    return None


async def wait_for(transcript: Transcript, pattern: str, *, timeout: float) -> Delivery:
    """Return the first delivery to transcript matching pattern, polling until timeout."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        found = transcript.matching(pattern)
        if found:
            return found[0]
        await asyncio.sleep(_POLL_SECONDS)
    raise AssertionError(
        f"nothing matching {pattern!r} reached {transcript.destination_id} in {timeout}s: "
        f"{[d.said[:120] for d in transcript.deliveries]}"
    )
