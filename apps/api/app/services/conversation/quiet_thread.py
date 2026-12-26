"""What a comms thread sheds when its chat wakes after a quiet spell.

A warm thread is append-only: the provider re-reads it at a tenth of the price, and any
change bills it whole again. Once that cache has expired the next request is billed in
full either way, so what only an earlier turn needed is dropped for free.
"""

from collections.abc import Sequence
from datetime import datetime, timedelta
import re

from langchain_core.messages import AnyMessage, RemoveMessage

from app.agents.context.slots import PromptSlot, slot_of
from app.constants.agents import AgentTag
from app.constants.conversation import USER_MESSAGE_OPENING
from app.constants.llm_ledger import PROMPT_CACHE_LIFETIME_SECONDS

#: How to deliver one result: spent once the turn that reported it has replied.
_DELIVERY_INSTRUCTIONS = re.compile(
    rf"\s{{0,2}}<{AgentTag.DELIVERY_INSTRUCTIONS}>.*?</{AgentTag.DELIVERY_INSTRUCTIONS}>", re.DOTALL
)


def cache_expired(written_at: str | None, now: datetime) -> bool:
    """Return whether a thread last written at written_at (ISO, None when never) has outlived its prompt cache."""
    if written_at is None:
        return False
    quiet = now - datetime.fromisoformat(written_at)
    return quiet > timedelta(seconds=PROMPT_CACHE_LIFETIME_SECONDS)


def spent_notes(
    thread: Sequence[AnyMessage], arriving: Sequence[AnyMessage]
) -> list[AnyMessage | RemoveMessage]:
    """Return the update that sheds earlier turns' recall notes and delivery instructions from thread.

    Every turn writes its own recall note, so an older one only repeats it or is out of date.
    A message arriving again replaces its own copy and is left alone, as is what the user wrote.
    """
    returning = {message.id for message in arriving}
    update: list[AnyMessage | RemoveMessage] = []
    for message in thread:
        if message.id is None or message.id in returning:
            continue
        if slot_of(message) is PromptSlot.MEMORY_RECALL:
            update.append(RemoveMessage(id=message.id))
        elif (
            message.type == "human"
            and isinstance(message.content, str)
            and not USER_MESSAGE_OPENING.match(message.content)
        ):
            text = _DELIVERY_INSTRUCTIONS.sub("", message.content)
            if text != message.content:
                update.append(message.model_copy(update={"content": text}))
    return update
