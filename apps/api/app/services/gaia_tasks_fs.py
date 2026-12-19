"""Postgres → VFS glue for /workspace/gaia-tasks/.

The Postgres side: todos table, gaia-tracked label, 30-day
completion window.

The VFS side: :mod:app.services.storage.gaia_tasks_vfs.

The shared orchestration (mount check, hash gate, fire-and-forget
scheduler, structured logging) lives in
:mod:app.services._vfs_scheduler.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

from app.agents.workspace.system_docs import GAIA_TASKS_GUIDE_MD
from app.db.repositories.todos import todo_repository
from app.models.todo_models import TodoDocument, TrackedTodoHead
from app.services._vfs_scheduler import HashedSyncSpec, make_scheduler, run_hashed_sync
from app.services.storage.gaia_tasks_vfs import (
    GaiaTaskBodies,
    GaiaTaskMeta,
    GaiaTaskProjection,
    gaia_tasks_marker_path,
    materialize_gaia_tasks,
    per_doc_signature,
    stale_task_ids,
)
from app.services.storage.juicefs import user_workspace_path
from app.services.storage.metrics import FsOps

ACTIVE_WINDOW_DAYS = 30


async def sync_user_gaia_tasks(user_id: str) -> int:
    """Materialize the user's active gaia-tasks to JuiceFS.

    Returns the number of task bodies rewritten. 0 means either the
    mount is missing (native dev) or the on-disk catalog signature
    already matched Postgres — both are no-ops from the caller's POV.
    """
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
            complete_fn=load_stale_bodies,
        ),
    )


# Fire-and-forget wrapper for tracked-todo / canvas / log write paths.
# See the docstring on :func:`make_scheduler` for the contract.
schedule_gaia_tasks_sync = make_scheduler(sync_user_gaia_tasks, log_name="gaia_tasks_vfs")


async def fetch_active_projections(user_id: str) -> list[GaiaTaskProjection]:
    """Pull the user's active gaia-tasks from Postgres, without their note bodies.

    Filter: carries the gaia-tracked label AND (open OR completed
    within the last 30 days).
    """
    cutoff = datetime.now(UTC) - timedelta(days=ACTIVE_WINDOW_DAYS)
    heads = await todo_repository.list_tracked_heads_since(user_id, completed_since=cutoff)
    return [{"id": head.id, "meta": gaia_task_meta(head), "bodies": None} for head in heads]


async def load_stale_bodies(
    user_id: str, docs: list[GaiaTaskProjection]
) -> list[GaiaTaskProjection]:
    """Read the note bodies of the tasks whose folders are stale; the rest stay without."""
    stale = await asyncio.to_thread(stale_task_ids, user_workspace_path(user_id), docs)
    bodies = {doc.id: task_bodies(doc) for doc in await todo_repository.find_by_ids(user_id, stale)}
    return [{**doc, "bodies": bodies.get(doc["id"])} for doc in docs]


def task_bodies(doc: TodoDocument) -> GaiaTaskBodies:
    return {
        "canvas": doc.canvas_content or "",
        "activity": doc.activity_content or "",
        "observations": doc.observations_content or "",
        "log": doc.log_content or "",
    }


def gaia_task_meta(todo: TrackedTodoHead | TodoDocument) -> GaiaTaskMeta:
    """Build the meta.json fields of a gaia-task: every field the agent uses."""
    return {
        "title": todo.title,
        "completed": todo.completed,
        "completed_at": todo.completed_at,
        "priority": todo.priority.value,
        "due_date": todo.due_date,
        "due_date_timezone": todo.due_date_timezone,
        "labels": todo.labels,
        "references": todo.references,
        "scheduled_at": todo.scheduled_at,
        "recurrence": todo.recurrence,
        "expires_at": todo.expires_at,
        "project_id": todo.project_id,
        "created_at": todo.created_at,
        "updated_at": todo.updated_at,
    }
