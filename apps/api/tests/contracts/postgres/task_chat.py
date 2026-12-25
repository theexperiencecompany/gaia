"""A chat about tasks: what GAIA asks its task tools for, what they answer, and the cards the user gets."""

from __future__ import annotations

from collections.abc import Generator, Mapping, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
import json
from unittest.mock import patch

from langchain_core.messages import ToolMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool, StructuredTool
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.contracts.postgres.task_world import ME, World
from tests.helpers import at, ensure_postgres_conversation

from app.agents.tools import task_tools

CHAT = "6812f0b3c9a14e2b7d5a9c01"
AS_ME = RunnableConfig(configurable={"user_id": ME, "conversation_id": CHAT})


def as_me(**changed: object) -> RunnableConfig:
    """Return the chat's own setting with these changes to it."""
    return RunnableConfig(configurable={"user_id": ME, "conversation_id": CHAT, **changed})


@contextmanager
def cards_shown() -> Generator[list[Mapping[str, object]]]:
    """Catch the cards the tools show in the chat."""
    shown: list[Mapping[str, object]] = []
    with patch.object(task_tools, "current_stream_writer", lambda: shown.append):
        yield shown


async def says(
    tool: BaseTool, config: RunnableConfig = AS_ME, /, **asked: object
) -> dict[str, object]:
    """Call a tool the way the graph does and read the text the model gets."""
    call = {"type": "tool_call", "id": "c1", "name": tool.name, "args": asked}
    message = await tool.ainvoke(call, config)
    assert isinstance(message, ToolMessage)
    said = json.loads(str(message.content))
    assert isinstance(said, dict)
    return said


async def says_by_default(tool: BaseTool, **asked: object) -> dict[str, object]:
    """Call a tool's function with only these arguments, so its own defaults fill in the rest."""
    assert isinstance(tool, StructuredTool)
    assert tool.coroutine is not None
    said = await tool.coroutine(config=AS_ME, **asked)
    assert isinstance(said, dict)
    return said


async def chat_world(engine: AsyncEngine, make_user: MakeUser) -> World:
    """Return the world of a user who has this chat open, on Monday at 6:00 in Kolkata."""
    await make_user(ME)
    await ensure_postgres_conversation(engine, CHAT, ME)
    here = World(engine, datetime(2027, 1, 4, 0, 30, tzinfo=UTC))
    await here.move_to(here.zone)
    return here


def shown_in(cards: Sequence[Mapping[str, object]]) -> list[tuple[str, list[str]]]:
    """Return each card's heading and the titles of its tasks."""
    return [
        (
            at(card, "task_data", "action"),
            [task["title"] for task in at(card, "task_data", "tasks")],
        )
        for card in cards
    ]
