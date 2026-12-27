"""What the memory tools may do in a temporary chat, answered by the run they are called in."""

from enum import StrEnum

from langchain_core.runnables import RunnableConfig

from app.constants.chat import TemporaryChat
from app.models.agent_config import read_agent_configurable


class MemoryUse(StrEnum):
    """What a memory tool does with the user's memories."""

    READ = "read"
    SAVE = "save"


_NOT_SAVED = (
    "This is a temporary chat, so nothing from it is saved to memory and this was NOT saved. "
    "Tell the user, and that they can ask again in an ordinary chat."
)
_NOT_READ = (
    "This is a temporary chat with memories off, so nothing was looked up. Answer from this chat "
    "alone. If the user wants their memories used, they can start a temporary chat with memories on."
)


def temporary_chat_refusal(config: RunnableConfig, use: MemoryUse) -> str | None:
    """Return why the run's chat does not allow this use of memory; None when it does."""
    match read_agent_configurable(config).temporary, use:
        case None, _:
            return None
        case _, MemoryUse.SAVE:
            return _NOT_SAVED
        case TemporaryChat.WITHOUT_MEMORY, MemoryUse.READ:
            return _NOT_READ
        case _:
            return None
