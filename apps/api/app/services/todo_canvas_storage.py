"""MongoDB-backed canvas/activity/observations/log storage for tracked todos.

Canvas (canvas.md), activity (activity.md), observations (observations.md) and
log (log.md) content live as fields on the todo document itself. Reading,
writing, and appending go through the todos repository — no FUSE mount or
JuiceFS required, so tracked todos work in every dev mode.

Every successful canvas/activity write re-embeds the todo's canvas in Postgres here, so
all writers (agent file tools, code-written run markers) keep search fresh.
Observations are counts rewritten every run, nothing to search for: never embedded.

The legacy vfs_path field is a display label (/workspace/gaia-tasks/{todo_id}),
no longer a filesystem path, and never carries the host-side /users/<uid> prefix.
"""

from datetime import datetime

from app.db.repositories.todos import todo_repository
from app.models.todo_models import TodoDocument, TodoUpdate
from app.services.gaia_tasks_fs import schedule_gaia_tasks_sync
from app.utils.canvas_vector_utils import (
    CanvasRow,
    delete_canvas_embedding,
    update_canvas_embedding,
)
from shared.py.wide_events import log, spawn_logged_task


def build_vfs_label(todo_id: str) -> str:
    """Stable label used wherever the old VFS path was surfaced for display."""
    return f"/workspace/gaia-tasks/{todo_id}"


def embedding_text(doc: TodoDocument) -> str:
    """Build the text embedded for canvas search: canvas + activity, skipping empties."""
    parts = [p for p in (doc.canvas_content, doc.activity_content) if p]
    return "\n\n".join(parts)


def canvas_row(doc: TodoDocument) -> CanvasRow | None:
    """Build the canvas row a todo is indexed as; None when it has no canvas or activity text."""
    text = embedding_text(doc)
    if not text:
        return None
    return CanvasRow(
        todo_id=doc.id,
        user_id=doc.user_id,
        title=doc.title,
        text=text,
        revision=doc.updated_at.isoformat() if doc.updated_at is not None else None,
        completed=doc.completed,
        completed_at=doc.completed_at,
    )


def _schedule_reindex(doc: TodoDocument) -> None:
    row = canvas_row(doc)
    if row is None:
        spawn_logged_task("canvas_reindex_delete", delete_canvas_embedding(doc.id))
        return
    spawn_logged_task("canvas_reindex", update_canvas_embedding(row))


async def read_canvas(todo_id: str, user_id: str) -> str | None:
    """Return the todo's canvas body, or None when the todo does not exist."""
    doc = await todo_repository.get(todo_id, user_id=user_id)
    if not doc:
        return None
    return doc.canvas_content or ""


async def write_canvas(
    todo_id: str, user_id: str, content: str, *, expected_updated_at: datetime | None = None
) -> bool:
    """Replace the canvas body; schedules VFS sync + canvas reindex on success."""
    updated = await todo_repository.replace_note_fields(
        todo_id,
        user_id,
        update=TodoUpdate(canvas_content=content),
        expected_updated_at=expected_updated_at,
    )
    if updated is not None:
        schedule_gaia_tasks_sync(user_id)
        _schedule_reindex(updated)
        return True
    return False


async def repair_notes(
    todo_id: str, user_id: str, notes: TodoUpdate, *, expected_updated_at: datetime | None
) -> TodoDocument | None:
    """Replace note bodies as a system repair of their shape; None when the revision moved.

    updated_at stays put (dormancy and recency read it), and nothing is re-embedded:
    a repair only moves text between the bodies and adds empty headings.
    """
    repaired = await todo_repository.replace_note_fields(
        todo_id, user_id, update=notes, expected_updated_at=expected_updated_at, touch=False
    )
    if repaired is not None:
        schedule_gaia_tasks_sync(user_id)
    return repaired


async def write_observations(
    todo_id: str, user_id: str, content: str, *, expected_updated_at: datetime | None = None
) -> bool:
    """Replace the observations body; schedules VFS sync on success."""
    updated = await todo_repository.replace_note_fields(
        todo_id,
        user_id,
        update=TodoUpdate(observations_content=content),
        expected_updated_at=expected_updated_at,
    )
    if updated is None:
        return False
    schedule_gaia_tasks_sync(user_id)
    return True


async def write_activity(
    todo_id: str, user_id: str, content: str, *, expected_updated_at: datetime | None = None
) -> bool:
    """Replace the activity body; schedules VFS sync + canvas reindex on success."""
    updated = await todo_repository.replace_note_fields(
        todo_id,
        user_id,
        update=TodoUpdate(activity_content=content),
        expected_updated_at=expected_updated_at,
    )
    if updated is not None:
        schedule_gaia_tasks_sync(user_id)
        _schedule_reindex(updated)
        return True
    return False


async def append_activity(
    todo_id: str, user_id: str, entry: str, *, once: str | None = None
) -> bool:
    """Append an entry at the end of the activity log (chronological order).

    once names the entry: a log that already holds it is left as is.
    """
    suffix = entry if entry.startswith("\n") else f"\n{entry}"
    updated = await todo_repository.append_text_field(
        todo_id, user_id, field="activity_content", suffix=suffix, once=once
    )
    if updated is None:
        log.warning("todo_canvas.activity_append_missing_todo", todo_id=todo_id)
        return False
    schedule_gaia_tasks_sync(user_id)
    _schedule_reindex(updated)
    return True


async def append_log(todo_id: str, user_id: str, content: str) -> bool:
    """Append to the system-log body, ensuring a leading newline separator."""
    suffix = content if content.startswith("\n") else f"\n{content}"
    updated = await todo_repository.append_text_field(
        todo_id, user_id, field="log_content", suffix=suffix
    )
    if updated is None:
        log.warning("todo_canvas.log_append_missing_todo", todo_id=todo_id)
        return False
    schedule_gaia_tasks_sync(user_id)
    return True
