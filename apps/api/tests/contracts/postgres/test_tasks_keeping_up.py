"""What follows a change to a task: search, its folder, open pages, and what it held for the brief."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from unittest.mock import AsyncMock, MagicMock, call, patch

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser

from app.constants.tasks import TASKS_CHANGED_EVENT
from app.db.unit_of_work import unit_of_work
from app.schemas.tasks import TaskCreateRequest
from app.services.conversation_service import get_or_create_task_conversation
from app.services.tasks import keeping_up
from app.services.tasks.keeping_up import state_changed, told_at_once, words_changed
from app.services.tasks.reading import get_task
from app.services.tasks.writing import create_task

ME = "6812f0b3c9a14e2b7d5a9b01"
TASK = "6b2d0e55d2cd566734414664"


@pytest.fixture(autouse=True)
async def _me(pg_engine: AsyncEngine, make_user: MakeUser) -> None:
    await make_user(ME)


@pytest.fixture
def seams() -> Iterator[MagicMock]:
    """Record the background work, the folder sync and the message to open pages."""
    seams = MagicMock(announce=AsyncMock())
    with (
        patch.object(keeping_up, "spawn_logged_task", seams.spawn),
        patch.object(keeping_up, "index_task", seams.index),
        patch.object(keeping_up, "schedule_gaia_tasks_sync", seams.sync),
        patch.object(keeping_up.websocket_manager, "announce", seams.announce),
    ):
        yield seams


@unit_of_work
async def _changing(note: Callable[..., None], *about: str, fails: bool = False) -> None:
    note(*about)
    if fails:
        raise ConnectionError("postgres down")


async def test_new_words_are_searched_and_shown_in_folders_and_on_open_pages(
    seams: MagicMock,
) -> None:
    await _changing(words_changed, ME, TASK)

    seams.index.assert_called_once_with(ME, TASK)
    seams.spawn.assert_called_once_with("task_index", seams.index.return_value)
    seams.sync.assert_called_once_with(ME)
    seams.announce.assert_awaited_once_with(ME, {"type": TASKS_CHANGED_EVENT})


async def test_a_new_state_is_shown_without_searching_the_same_words_again(
    seams: MagicMock,
) -> None:
    await _changing(state_changed, ME)

    assert (seams.sync.mock_calls, seams.spawn.mock_calls) == ([call(ME)], [])
    seams.announce.assert_awaited_once_with(ME, {"type": TASKS_CHANGED_EVENT})


async def test_a_change_that_was_not_saved_is_shown_nowhere(seams: MagicMock) -> None:
    with pytest.raises(ConnectionError):
        await _changing(words_changed, ME, TASK, fails=True)

    assert seams.mock_calls == []


async def test_a_page_hears_once_that_its_task_got_a_chat_to_follow(seams: MagicMock) -> None:
    request = TaskCreateRequest.model_validate({"title": "Flowers", "assignee": "gaia"})
    task = await create_task(ME, request, "UTC")
    seams.announce.reset_mock()

    chats = {await get_or_create_task_conversation(ME, task.id, task.title) for _ in range(2)}

    assert chats == {(await get_task(ME, task.id)).conversation_id}
    seams.announce.assert_awaited_once_with(ME, {"type": TASKS_CHANGED_EVENT})


async def test_what_a_task_held_for_the_brief_is_owed_to_its_user(pg_engine: AsyncEngine) -> None:
    await told_at_once(ME, TASK)

    async with pg_engine.connect() as connection:
        [row] = await connection.execute(text("SELECT user_id, effect, payload FROM outbox"))
    assert (row.user_id, row.effect) == (ME, "task_held_results")
    assert (row.payload["user_id"], row.payload["task_id"]) == (ME, TASK)
