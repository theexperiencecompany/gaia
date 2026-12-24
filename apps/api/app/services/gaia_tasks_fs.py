"""The user's tasks from Postgres to their folders under /workspace/gaia-tasks/.

The disk side is app.services.storage.gaia_tasks_vfs; the mount check, hash gate
and fire-and-forget scheduler are app.services._vfs_scheduler.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

from app.agents.workspace.system_docs import GAIA_TASKS_GUIDE_MD
from app.constants.tasks import TASK_DONE_PAGE_SIZE, TASK_OPEN_MAX, TaskDocumentKind
from app.db.repositories.tasks import task_repository
from app.models.task_models import TaskDocument, TaskNote
from app.services._vfs_scheduler import HashedSyncSpec, make_scheduler, run_hashed_sync
from app.services.storage.gaia_tasks_vfs import (
    GaiaTaskMeta,
    GaiaTaskProjection,
    gaia_tasks_marker_path,
    materialize_gaia_tasks,
    per_doc_signature,
    stale_task_ids,
)
from app.services.storage.juicefs import user_workspace_path
from app.services.storage.metrics import FsOps
from app.services.tasks.reading import rows_of

#: How long a finished task keeps its folder; search finds it after that.
DONE_FOLDER_KEPT = timedelta(days=30)


def file_name(kind: TaskDocumentKind) -> str:
    """Name one of a task's files as its folder shows it."""
    return f"{kind.value}.md"


async def sync_user_gaia_tasks(user_id: str) -> int:
    """Bring the folders up to date; return how many were rewritten, 0 with no mount."""
    return await run_hashed_sync(
        user_id,
        HashedSyncSpec[GaiaTaskProjection](
            fs_op=FsOps.SYNC_GAIA_TASKS_VFS,
            fetch_fn=fetch_active_projections,
            per_doc_sig_fn=per_doc_signature,
            materialize_fn=materialize_gaia_tasks,
            guide_md=GAIA_TASKS_GUIDE_MD,
            catalog_marker_path_fn=gaia_tasks_marker_path,
            log_name="gaia_tasks_vfs",
            complete_fn=_with_files_of_stale,
        ),
    )


# Fire-and-forget; see make_scheduler for the contract.
schedule_gaia_tasks_sync = make_scheduler(sync_user_gaia_tasks, log_name="gaia_tasks_vfs")


async def fetch_active_projections(user_id: str) -> list[GaiaTaskProjection]:
    """Read the open tasks and the lately finished ones, without GAIA's files about them."""
    tasks = [
        *await task_repository.list_open(user_id, limit=TASK_OPEN_MAX),
        *await task_repository.list_done(
            user_id, limit=TASK_DONE_PAGE_SIZE, since=datetime.now(UTC) - DONE_FOLDER_KEPT
        ),
    ]
    metas = await task_metas(user_id, tasks)
    return [{"id": task.id, "meta": metas[task.id]} for task in tasks]


async def task_metas(user_id: str, tasks: Sequence[TaskDocument]) -> dict[str, GaiaTaskMeta]:
    """Return each task's meta.json: the task as the app lists it, its details and its checklist."""
    ids = [task.id for task in tasks]
    checklists = await task_repository.checklists(ids)
    written = await task_repository.notes_changed_at(ids)
    by_id = {task.id: task for task in tasks}
    metas: dict[str, GaiaTaskMeta] = {}
    for row in await rows_of(user_id, tasks):
        task = by_id[row.id]
        changed = max(task.updated_at, written.get(task.id, task.updated_at))
        metas[row.id] = GaiaTaskMeta(
            title=row.title,
            body=task.body,
            assignee=row.assignee.value,
            state=row.state.value,
            needs=row.needs.value if row.needs is not None else None,
            priority=row.priority.value,
            is_reminder=row.is_reminder,
            parent_id=row.parent_id,
            due_on=row.due_on.isoformat() if row.due_on is not None else None,
            due_time=row.due_time.isoformat("minutes") if row.due_time is not None else None,
            triggers=[
                trigger.model_dump(mode="json", exclude_none=True) for trigger in row.triggers
            ],
            waiting_for=row.waiting_for,
            flags=[flag.value for flag in row.flags],
            delivery=row.delivery.value if row.delivery is not None else None,
            checklist=[item.model_dump() for item in checklists.get(row.id, [])],
            created_at=row.created_at.isoformat(),
            updated_at=changed.isoformat(),
            completed_at=row.completed_at.isoformat() if row.completed_at is not None else None,
        )
    return metas


async def _with_files_of_stale(
    user_id: str, docs: list[GaiaTaskProjection]
) -> list[GaiaTaskProjection]:
    """Return the tasks whose folders are stale with GAIA's files of them, the rest without."""
    stale = await asyncio.to_thread(stale_task_ids, user_workspace_path(user_id), docs)
    files = {task_id: _files(await task_repository.notes(task_id)) for task_id in stale}
    return [{**doc, "files": files[doc["id"]]} if doc["id"] in files else doc for doc in docs]


def _files(notes: Sequence[TaskNote]) -> dict[str, str]:
    return {file_name(note.kind): note.body for note in notes}
