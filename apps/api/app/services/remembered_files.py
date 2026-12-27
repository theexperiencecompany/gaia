"""Which runs may open what GAIA remembers of the user as files: the memory and tracked-todo folders.

A temporary chat with memories off may not, whether it reads a file, attaches one or runs a command.
"""

import asyncio
import posixpath

from langchain_core.runnables import RunnableConfig
from langchain_core.runnables.config import ensure_config

from app.agents.workspace.paths import REMEMBERED_DIRNAMES, WORKSPACE_ROOT
from app.constants.chat import TemporaryChat
from app.models.agent_config import get_user_id, read_agent_configurable
from app.services.storage.juicefs import leads_into

REMEMBERED_FILES_REFUSAL = (
    "This is a temporary chat with memories off, so the memory/ and gaia-tasks/ folders are closed "
    "to it. Answer from this chat alone."
)


def memories_off(config: RunnableConfig) -> bool:
    """Return whether the run's chat may not see anything GAIA remembers of the user."""
    return read_agent_configurable(config).temporary is TemporaryChat.WITHOUT_MEMORY


async def require_open_path(config: RunnableConfig, abs_path: str) -> None:
    """Raise ValueError when a canonical path leads into a folder the run's chat may not see."""
    if memories_off(config) and await asyncio.to_thread(
        leads_into,
        get_user_id(config),
        posixpath.relpath(abs_path, WORKSPACE_ROOT),
        REMEMBERED_DIRNAMES,
    ):
        raise ValueError(REMEMBERED_FILES_REFUSAL)


def require_open_to_current_run(user_id: str, workspace_rel_path: str) -> None:
    """Raise ValueError as require_open_path does, for a Composio hook, which is handed no config."""
    if memories_off(ensure_config()) and leads_into(
        user_id, workspace_rel_path, REMEMBERED_DIRNAMES
    ):
        raise ValueError(REMEMBERED_FILES_REFUSAL)
