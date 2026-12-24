"""Path router for /workspace/gaia-tasks/ inside the coding tools.

The agent reads and edits its notes about a task with the ordinary read/write/edit
tools at /workspace/gaia-tasks/<slug>-<shortid>/{canvas,activity,observations}.md.
Those files live in Postgres and the disk tree is a read-only copy, so the tools
route these paths here instead of touching the filesystem — which also makes them
work in native dev, where there is no copy at all.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
import re

from app.constants.task_work import CANVAS_SECTIONS, OBSERVATIONS_MAX_CHARS
from app.constants.tasks import TaskAssignee, TaskDocumentKind
from app.db.repositories.tasks import task_repository
from app.models.task_models import TaskDocument, TaskNote
from app.services.canvas_markdown import (
    canvas_problems,
    standing_rules_changed,
    with_missing_sections,
)
from app.services.gaia_tasks_fs import fetch_active_projections, task_metas
from app.services.storage._vfs_common import INDEX_FILENAME, meta_body
from app.services.storage.gaia_tasks_vfs import (
    GAIA_TASKS_DIRNAME,
    render_index,
)
from app.services.tasks.notes import replace_note
from shared.py.ids import is_object_id

#: A line that opens with its own date and time is one record: the same line twice is one entry twice.
_TIMESTAMPED_ENTRY = re.compile(r"^- \d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}")


class GaiaTaskFile(StrEnum):
    CANVAS = "canvas.md"
    ACTIVITY = "activity.md"
    OBSERVATIONS = "observations.md"
    LOG = "log.md"
    SOURCES = "sources.md"
    META = "meta.json"


#: The file each name shows; meta.json is worked out from the task.
_KINDS = {
    GaiaTaskFile.CANVAS: TaskDocumentKind.CANVAS,
    GaiaTaskFile.ACTIVITY: TaskDocumentKind.ACTIVITY,
    GaiaTaskFile.OBSERVATIONS: TaskDocumentKind.OBSERVATIONS,
    GaiaTaskFile.LOG: TaskDocumentKind.LOG,
    GaiaTaskFile.SOURCES: TaskDocumentKind.SOURCES,
}
WRITABLE_FILES = (
    GaiaTaskFile.CANVAS,
    GaiaTaskFile.ACTIVITY,
    GaiaTaskFile.OBSERVATIONS,
    GaiaTaskFile.SOURCES,
)
# Refuses a write the router does not own, from every file tool; {rel} is the path tried.
NOT_A_NOTES_FILE = (
    "Error: {rel} is not an editable notes file. Only "
    f"{', '.join(WRITABLE_FILES)} under /workspace/{GAIA_TASKS_DIRNAME}/<task>/ can be edited."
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


@dataclass(frozen=True)
class NoteWriter:
    """Who writes a notes file: the user it belongs to, and whether that user is in the run."""

    user_id: str
    background: bool


# Standing rules hold only the user's own words, and no user is in a background run.
STANDING_RULES_NOT_YOURS = (
    "Error: canvas.md was not saved: this run changed its Standing rules, which hold only "
    "what the user said and are written only from their own turn. Keep the Standing rules "
    "exactly as they were and put what you concluded under Context or Current State."
)


def write_refusal(ref: GaiaTaskPath) -> str | None:
    """Why this path cannot be written, or None when it can."""
    if isinstance(ref, RootFile):
        return f"Error: {ref.name} is generated from the tasks and cannot be edited."
    if ref.filename not in WRITABLE_FILES:
        return (
            f"Error: {ref.filename.value} is system-written. Only "
            f"{', '.join(WRITABLE_FILES)} are editable under {GAIA_TASKS_DIRNAME}/."
        )
    if ref.task.assignee is TaskAssignee.USER:
        return f"Error: {OWN_TASKS_NOTE}"
    return None


def _content_refusal(ref: TaskFile, content: str) -> str | None:
    """Why this body breaks its file's shape, or None when it may be saved."""
    if ref.filename is GaiaTaskFile.OBSERVATIONS:
        if len(content) <= OBSERVATIONS_MAX_CHARS:
            return None
        return (
            f"Error: observations.md was not saved: {len(content)} characters, over its "
            f"{OBSERVATIONS_MAX_CHARS}. Fold the oldest daily counts into earlier and drop "
            "the entries seen least recently."
        )
    if ref.filename is GaiaTaskFile.ACTIVITY:
        if _added_lines(ref.body, content) is not None:
            return None
        return (
            "Error: activity.md is append-only. Keep every existing entry exactly as it "
            "is and add yours at the end; read the file again, since entries may have "
            "been added since you last read it."
        )
    if problems := canvas_problems(content):
        return (
            f"Error: canvas.md was not saved: {'; '.join(problems)}. The canvas keeps one "
            f"section each for {', '.join(CANVAS_SECTIONS)} (plus any of your own); dated "
            "entries and run logs belong in activity.md."
        )
    return None


def _added_lines(stored: str, content: str) -> list[str] | None:
    """Return the lines content adds to stored, in order; None when it drops or changes one of stored's."""
    kept = iter(_entries(stored))
    awaited = next(kept, None)
    added: list[str] = []
    for line in content.split("\n"):
        if line == awaited:
            awaited = next(kept, None)
        else:
            added.append(line)
    return added if awaited is None else None


def _entries(stored: str) -> list[str]:
    current = stored.rstrip()
    return current.split("\n") if current else []


def _with_added_entries(stored: str, content: str) -> str | None:
    """Return stored with the lines content adds at its end; None when it adds nothing new.

    An entry added above the newest ones still goes last: GAIA logs a run's schedule changes
    while the run writes its own entry, so the last line it read is rarely the last line.
    """
    entries = _entries(stored)
    seen = set(entries)
    new: list[str] = []
    for line in _added_lines(stored, content) or []:
        if _TIMESTAMPED_ENTRY.match(line):
            if line in seen:
                continue
            seen.add(line)
        new.append(line)
    return "\n".join([*entries, *new]) if any(line.strip() for line in new) else None


async def write_file(ref: GaiaTaskPath, writer: NoteWriter, content: str) -> str | None:
    """Persist a write to a notes file; return a refusal message on failure, None otherwise.

    A background run has no user in it, so it can never change canvas.md's Standing rules.
    """
    refusal = write_refusal(ref)
    if refusal is not None or not isinstance(ref, TaskFile):
        return refusal
    if refusal := _content_refusal(ref, content):
        return refusal
    if (
        writer.background
        and ref.filename is GaiaTaskFile.CANVAS
        and standing_rules_changed(ref.body, content)
    ):
        return STANDING_RULES_NOT_YOURS
    if ref.filename is GaiaTaskFile.CANVAS:
        content = with_missing_sections(content)
    elif ref.filename is GaiaTaskFile.ACTIVITY:
        extended = _with_added_entries(ref.body, content)
        if extended is None:
            return None
        content = extended
    kind = _KINDS[ref.filename]
    if await replace_note(writer.user_id, ref.task.id, ref.note, kind, content):
        return None
    # pragma: no mutate start — the path was resolved for this user, so the id alone finds the same task
    if await task_repository.get(ref.task.id, user_id=writer.user_id) is None:
        # pragma: no mutate end
        return f"Error: the task {ref.task.id} no longer exists."
    raise NoteConflictError(ref.task.id)


__all__ = [
    "STANDING_RULES_NOT_YOURS",
    "NoteWriter",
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
