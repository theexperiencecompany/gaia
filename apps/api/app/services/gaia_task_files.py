"""Path router for /workspace/gaia-tasks/ inside the coding tools.

The agent reads its notes about a task, and edits the documents it keeps in canvas.md, with
the ordinary read/write/edit tools at /workspace/gaia-tasks/<slug>-<shortid>/{canvas,activity}.md.
Those files live in Postgres and the disk tree is a read-only copy, so the tools
route these paths here instead of touching the filesystem — which also makes them
work in native dev, where there is no copy at all.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from app.constants.task_work import (
    CANVAS_CURRENT_STATE_SECTION,
    CANVAS_KEY_DETAILS_SECTION,
    CANVAS_LEARNINGS_SECTION,
    CANVAS_SECTIONS,
    CANVAS_STANDING_RULES_SECTION,
)
from app.constants.tasks import TaskAssignee, TaskDocumentKind
from app.db.repositories.tasks import task_repository
from app.models.task_models import TaskDocument, TaskNote
from app.services.canvas_markdown import canvas_problems, section_body, with_missing_sections
from app.services.gaia_tasks_fs import fetch_active_projections, task_metas
from app.services.storage._vfs_common import INDEX_FILENAME, meta_body
from app.services.storage.gaia_tasks_vfs import (
    GAIA_TASKS_DIRNAME,
    render_index,
)
from app.services.tasks.notes import replace_note
from shared.py.ids import is_object_id


class GaiaTaskFile(StrEnum):
    CANVAS = "canvas.md"
    ACTIVITY = "activity.md"
    LOG = "log.md"
    META = "meta.json"


#: The file each name shows; meta.json is worked out from the task.
_KINDS = {
    GaiaTaskFile.CANVAS: TaskDocumentKind.CANVAS,
    GaiaTaskFile.ACTIVITY: TaskDocumentKind.ACTIVITY,
    GaiaTaskFile.LOG: TaskDocumentKind.LOG,
}
#: What GAIA writes from a record or a rule, in this order; the rest of canvas.md is the agent's to edit.
_KEPT_SECTIONS = (
    CANVAS_STANDING_RULES_SECTION,
    CANVAS_KEY_DETAILS_SECTION,
    CANVAS_CURRENT_STATE_SECTION,
    CANVAS_LEARNINGS_SECTION,
)
_HOW_NOTES_ARE_KEPT = (
    "GAIA writes them from what you record: a run of the task ends with finish_task's record, "
    "and a chat uses update_task's record, add_rule and drop_rule."
)
# Refuses a write the router does not own, from every file tool; {rel} is the path tried.
NOT_A_NOTES_FILE = (
    f"Error: {{rel}} cannot be written. Under /workspace/{GAIA_TASKS_DIRNAME}/<task>/ only "
    f"{GaiaTaskFile.CANVAS} can be edited, for a document the task is about. A task's notes are "
    f"not files to edit: {_HOW_NOTES_ARE_KEPT}"
)


OWN_TASKS_NOTE = (
    "the user's own task keeps its note in its details, where they see it: read those with "
    "get_task and change them with update_task"
)


@dataclass(frozen=True)
class RootFile:
    """A generated file at the gaia-tasks root (only index.md today)."""

    name: str


@dataclass(frozen=True)
class TaskFile:
    """One of a task's files, as it was when the path was read."""

    task: TaskDocument
    filename: GaiaTaskFile
    note: TaskNote | None

    @property
    def body(self) -> str:
        """Return what the file says; empty when GAIA has not written it."""
        return self.note.body if self.note is not None else ""


GaiaTaskPath = RootFile | TaskFile


class GaiaTaskPathError(ValueError):
    """A gaia-tasks path that names no one task."""


class NoteConflictError(Exception):
    """A note write lost a revision race against a concurrent writer.

    Raised by write_file when the file was written since the caller resolved it. Callers holding a re-appliable patch should
    re-resolve and retry; full-body writers should report and stop.
    """


async def resolve(rel: str, user_id: str) -> GaiaTaskPath | None:
    """Map a workspace-relative path to a virtual gaia-tasks file.

    Returns None for paths this router does not own (not under gaia-tasks/,
    unknown filenames, nested paths) so the caller falls through to disk.
    Raises GaiaTaskPathError when the folder segment cannot be resolved.
    """
    parts = rel.split("/")
    if parts[0] != GAIA_TASKS_DIRNAME:
        # A relative "gaia-tasks/..." resolves into the session scratch dir;
        # hand back the absolute path the caller meant instead of "not found".
        if GAIA_TASKS_DIRNAME in parts[1:]:
            tail = "/".join(parts[parts.index(GAIA_TASKS_DIRNAME) :])
            raise GaiaTaskPathError(
                f"task files live at /workspace/{GAIA_TASKS_DIRNAME}/ (absolute path); "
                f"use /workspace/{tail}"
            )
        return None
    if len(parts) == 2:
        return RootFile(name=parts[1]) if parts[1] == INDEX_FILENAME else None
    if len(parts) != 3 or parts[2] not in GaiaTaskFile:
        return None
    task = await _resolve_folder(parts[1], user_id)
    filename = GaiaTaskFile(parts[2])
    notes = {note.kind: note for note in await task_repository.notes(task.id)}
    kind = _KINDS.get(filename)
    if kind is not None and kind not in notes and task.assignee is TaskAssignee.USER:
        raise GaiaTaskPathError(OWN_TASKS_NOTE)
    return TaskFile(task=task, filename=filename, note=notes.get(kind) if kind else None)


async def _resolve_folder(folder: str, user_id: str) -> TaskDocument:
    if is_object_id(folder):
        task = await task_repository.get(folder, user_id=user_id)
        if task is None:
            raise GaiaTaskPathError(f"no task with id {folder}")
        return task
    matches = await task_repository.by_short_id(user_id, folder.rpartition("-")[2])
    if len(matches) == 1:
        return matches[0]
    if not matches:
        raise GaiaTaskPathError(
            f"no task matches folder '{folder}'; ls /workspace/{GAIA_TASKS_DIRNAME}/ "
            "or read its index.md for the current folder names"
        )
    ids = ", ".join(sorted(m.id for m in matches))
    raise GaiaTaskPathError(
        f"folder '{folder}' matches {len(matches)} tasks ({ids}); "
        "use the full task id as the folder name instead"
    )


async def read_file(ref: GaiaTaskPath, user_id: str) -> str:
    if isinstance(ref, RootFile):
        return render_index(await fetch_active_projections(user_id))
    if ref.filename is GaiaTaskFile.META:
        return meta_body((await task_metas(user_id, [ref.task]))[ref.task.id])
    return ref.body


def write_refusal(ref: GaiaTaskPath) -> str | None:
    """Why this path cannot be written, or None when it can."""
    if isinstance(ref, RootFile):
        return f"Error: {ref.name} is generated from the tasks and cannot be edited."
    if ref.filename is not GaiaTaskFile.CANVAS:
        return NOT_A_NOTES_FILE.format(rel=ref.filename.value)
    if ref.task.assignee is TaskAssignee.USER:
        return f"Error: {OWN_TASKS_NOTE}"
    return None


def _content_refusal(before: str, after: str) -> str | None:
    """Why this canvas may not be saved, or None when it may."""
    kept = [
        section
        for section in _KEPT_SECTIONS
        if (section_body(before, section) or "") != (section_body(after, section) or "")
    ]
    if kept:
        return (
            f"Error: canvas.md was not saved: {', '.join(kept)} cannot be changed in the file. "
            f"{_HOW_NOTES_ARE_KEPT} Leave those sections exactly as they are."
        )
    had = canvas_problems(before)
    if problems := [problem for problem in canvas_problems(after) if problem not in had]:
        return (
            f"Error: canvas.md was not saved: {'; '.join(problems)}. The canvas keeps one "
            f"section each for {', '.join(CANVAS_SECTIONS)} (plus any of your own)."
        )
    return None


async def write_file(ref: GaiaTaskPath, user_id: str, content: str) -> str | None:
    """Save a canvas the agent edited; return a refusal message on failure, None otherwise."""
    refusal = write_refusal(ref)
    if refusal is not None or not isinstance(ref, TaskFile):
        return refusal
    if refusal := _content_refusal(ref.body, content):
        return refusal
    if await replace_note(
        user_id, ref.task.id, ref.note, TaskDocumentKind.CANVAS, with_missing_sections(content)
    ):
        return None
    # pragma: no mutate start — the path was resolved for this user, so the id alone finds the same task
    if await task_repository.get(ref.task.id, user_id=user_id) is None:
        # pragma: no mutate end
        return f"Error: the task {ref.task.id} no longer exists."
    raise NoteConflictError(ref.task.id)


__all__ = [
    "GaiaTaskFile",
    "GaiaTaskPath",
    "GaiaTaskPathError",
    "NoteConflictError",
    "RootFile",
    "TaskFile",
    "read_file",
    "resolve",
    "write_file",
    "write_refusal",
]
