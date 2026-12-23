"""What follows a change to a task once it is saved: its folder in the workspace, search, and the counts."""

from functools import partial

from app.constants.tasks import TASKS_CHANGED_EVENT
from app.core.websocket_manager import websocket_manager
from app.db.repositories.outbox import outbox_repository
from app.db.unit_of_work import current_unit
from app.db.vector.task_vectors import index_task
from app.models.outbox_models import Owed, TaskHeldResults
from app.services.analytics_service import capture
from app.services.gaia_tasks_fs import schedule_gaia_tasks_sync
from shared.py.analytics import UserId
from shared.py.analytics.catalog.base import ServerEvent
from shared.py.ids import new_object_id
from shared.py.wide_events import spawn_logged_task


def words_changed(user_id: str, task_id: str) -> None:
    """Search the task by its new words once this transaction commits, and show them in its folder."""
    current_unit().after_commit(partial(_search_by_new_words, user_id, task_id))
    state_changed(user_id)


def count(user_id: str, event: ServerEvent) -> None:
    """Count what happened once this transaction commits."""
    current_unit().after_commit(partial(_count, user_id, event))


async def told_at_once(user_id: str, task_id: str) -> None:
    """Owe the user what the task held for the brief, now that its results come at once."""
    await outbox_repository.add(
        [Owed(payload=TaskHeldResults(user_id=user_id, task_id=task_id), key=new_object_id())],
        user_id=user_id,
    )


def state_changed(user_id: str) -> None:
    """Show where the user's tasks stand now, in their folders and on open pages, once this transaction commits."""
    current_unit().after_commit(partial(_show_in_folders, user_id))
    current_unit().after_commit(partial(_tell_open_pages, user_id))


async def _search_by_new_words(user_id: str, task_id: str) -> None:
    spawn_logged_task("task_index", index_task(user_id, task_id))


async def _show_in_folders(user_id: str) -> None:
    schedule_gaia_tasks_sync(user_id)


async def _tell_open_pages(user_id: str) -> None:
    await websocket_manager.announce(user_id, {"type": TASKS_CHANGED_EVENT})


async def _count(user_id: str, event: ServerEvent) -> None:
    capture(UserId(user_id), event)
