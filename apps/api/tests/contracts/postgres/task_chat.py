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
from app.agents.tools.task_items import Completion, NewTask, TaskChange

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


def _alone(said: dict[str, object]) -> dict[str, object]:
    """Return what became of the one task asked for, without the name it is told apart by."""
    results = said.get("results")
    if results is None:
        return said
    [only] = [dict(each) for each in at(said, "results")]
    only.pop("task_id", None)
    only.pop("title", None)
    return only


async def creates(config: RunnableConfig = AS_ME, /, **task: object) -> dict[str, object]:
    """Make one task, a list of one, and read what became of it."""
    return _alone(await says(task_tools.create_tasks, config, tasks=[task]))


async def updates(
    task_id: str, config: RunnableConfig = AS_ME, /, **change: object
) -> dict[str, object]:
    """Change one task and read what became of it."""
    changes = [{"task_ids": [task_id], **change}]
    return _alone(await says(task_tools.update_tasks, config, changes=changes))


async def completes(
    task_id: str, config: RunnableConfig = AS_ME, /, **finish: object
) -> dict[str, object]:
    """Finish one task and read what became of it."""
    tasks = [{"task_id": task_id, **finish}]
    return _alone(await says(task_tools.complete_tasks, config, tasks=tasks))


async def creates_by_default(**task: object) -> dict[str, object]:
    """Make one task with only these fields, so the item's own defaults fill in the rest."""
    return _alone(
        await says_by_default(task_tools.create_tasks, tasks=[NewTask.model_validate(task)])
    )


async def updates_by_default(task_id: str, **change: object) -> dict[str, object]:
    changes = [TaskChange.model_validate({"task_ids": [task_id], **change})]
    return _alone(await says_by_default(task_tools.update_tasks, changes=changes))


async def completes_by_default(task_id: str, **finish: object) -> dict[str, object]:
    tasks = [Completion.model_validate({"task_id": task_id, **finish})]
    return _alone(await says_by_default(task_tools.complete_tasks, tasks=tasks))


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
