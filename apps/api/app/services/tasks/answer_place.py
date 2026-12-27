"""The chat an answer is being given in, known at the door and kept with the answer far below it."""

from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar

from app.constants.chat import ConversationSource

_chat: ContextVar[ConversationSource | None] = ContextVar("answering_in", default=None)


@contextmanager
def answering_in(chat: ConversationSource) -> Generator[None]:
    """Have every answer given in the block known as given in this chat."""
    token = _chat.set(chat)
    try:
        yield
    finally:
        _chat.reset(token)


def answered_in() -> ConversationSource | None:
    """Return the chat an answer is being given in; None anywhere else."""
    return _chat.get()
