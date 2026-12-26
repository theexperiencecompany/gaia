"""An agent edits several checklist items in one step, and every edit lands, against real Postgres."""

import asyncio
from collections.abc import Iterator
from unittest.mock import MagicMock, patch

from langchain_core.runnables import RunnableConfig
import pytest

from app.agents.tools.todo_tool import (
    add_checklist_item,
    delete_checklist_item,
    update_checklist_item,
)
from app.db.repositories.projects import project_repository
from app.db.repositories.todos import todo_repository
from app.models.todo_models import SubTask, TodoDocument
from tests.tool_helpers import tool_coroutine

pytestmark = [pytest.mark.service, pytest.mark.regression]


@pytest.fixture(autouse=True)
def _no_stream() -> Iterator[None]:
    with patch("app.agents.tools.todo_tool.current_stream_writer", return_value=MagicMock()):
        yield


async def _todo(user_id: str, *items: str) -> str:
    inbox = await project_repository.get_or_create_inbox(user_id)
    todo = await todo_repository.create(
        TodoDocument(
            user_id=user_id,
            title="sort the catering",
            project_id=inbox.id,
            subtasks=[SubTask(id=f"{user_id}-{item}", title=item) for item in items],
        )
    )
    return todo.id


async def _checklist(todo_id: str, user_id: str) -> dict[str, bool]:
    todo = await todo_repository.get(todo_id, user_id=user_id)
    assert todo is not None
    return {item.title: item.completed for item in todo.subtasks}


async def test_items_added_in_one_step_are_all_kept(user_id: str) -> None:
    """Regression: three adds in one step each reported success, and one item was saved."""
    config: RunnableConfig = {"configurable": {"user_id": user_id}}
    todo_id = await _todo(user_id)

    results = await asyncio.gather(
        *(
            tool_coroutine(add_checklist_item)(config=config, todo_id=todo_id, title=title)
            for title in ("the tasting", "the deposit", "the final headcount")
        )
    )

    assert [result["error"] for result in results] == [None, None, None]
    assert await _checklist(todo_id, user_id) == {
        "the tasting": False,
        "the deposit": False,
        "the final headcount": False,
    }


async def test_a_tick_a_removal_and_an_add_in_one_step_do_not_undo_each_other(user_id: str) -> None:
    config: RunnableConfig = {"configurable": {"user_id": user_id}}
    todo_id = await _todo(user_id, "tick me", "drop me", "leave me")
    call = {"config": config, "todo_id": todo_id}

    await asyncio.gather(
        tool_coroutine(update_checklist_item)(**call, item_id=f"{user_id}-tick me", completed=True),
        tool_coroutine(delete_checklist_item)(**call, item_id=f"{user_id}-drop me"),
        tool_coroutine(add_checklist_item)(**call, title="add me"),
    )

    assert await _checklist(todo_id, user_id) == {
        "tick me": True,
        "leave me": False,
        "add me": False,
    }
