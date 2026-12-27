"""What a run in a temporary chat may do with the user's memories, in the memory tools and as files."""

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


REMEMBERED_FILES_REFUSAL = (
    "This is a temporary chat with memories off, so the memory/ and gaia-tasks/ folders are closed "
    "to it. Answer from this chat alone."
)


def memories_off(config: RunnableConfig) -> bool:
    """Return whether the run's chat may not see anything GAIA remembers of the user."""
    return read_agent_configurable(config).temporary is TemporaryChat.WITHOUT_MEMORY


def temporary_chat_refusal(config: RunnableConfig, use: MemoryUse) -> str | None:
    """Return why the run's chat does not allow this use of memory; None when it does."""
    temporary = read_agent_configurable(config).temporary
    if temporary is None:
        return None
    if use is MemoryUse.SAVE:
        return _NOT_SAVED
    return _NOT_READ if memories_off(config) else None
