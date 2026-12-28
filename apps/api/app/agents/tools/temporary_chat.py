"""What the memory tools may do in a temporary chat, answered by the run they are called in."""

from langchain_core.runnables import RunnableConfig

from app.models.agent_config import read_agent_configurable
from app.services.remembered_files import memories_off

_NOT_SAVED = (
    "This is a temporary chat, so nothing from it is saved to memory and this was NOT saved. "
    "Tell the user, and that they can ask again in an ordinary chat."
)
_NOT_READ = (
    "This is a temporary chat with memories off, so nothing was looked up. Answer from this chat "
    "alone. If the user wants their memories used, they can start a temporary chat with memories on."
)


def memory_save_refusal(config: RunnableConfig) -> str | None:
    """Return why the run's chat saves nothing to memory; None when it may."""
    return _NOT_SAVED if read_agent_configurable(config).temporary is not None else None


def memory_read_refusal(config: RunnableConfig) -> str | None:
    """Return why the run's chat may not use the user's memories; None when it may."""
    return _NOT_READ if memories_off(config) else None
