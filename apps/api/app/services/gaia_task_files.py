"""Path router for /workspace/gaia-tasks/ inside the coding tools.

The agent reads and edits a tracked todo's working notes with the ordinary
read/write/edit tools at /workspace/gaia-tasks/<slug>-<shortid>/{canvas,activity,observations}.md.
Those bodies live on the todo document (see todo_canvas_storage), and the disk
tree is a read-only projection, so the tools route these paths here instead
of touching the filesystem — which also makes them work in native dev, where
the projection does not exist at all.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from app.agents.workspace.paths import GAIA_TASKS_DIRNAME
from app.constants.todos import CANVAS_SECTIONS, GAIA_TRACKED_LABEL, OBSERVATIONS_MAX_CHARS
from app.db.repositories.todos import todo_repository
from app.models.todo_models import TodoDocument
from app.services.canvas_markdown import (
    canvas_problems,
    standing_rules_changed,
    with_missing_sections,
)
from app.services.gaia_tasks_fs import fetch_active_projections, gaia_task_meta
from app.services.storage._vfs_common import INDEX_FILENAME, meta_body
from app.services.storage.gaia_tasks_vfs import (
    render_index,
)
from app.services.todo_activity import TIMESTAMPED_ENTRY
from app.services.todo_canvas_storage import write_activity, write_canvas, write_observations
from app.services.tracked_todo_service import tracked_todo_service
from shared.py.wide_events import log


class GaiaTaskFile(StrEnum):
    CANVAS = "canvas.md"
    ACTIVITY = "activity.md"
    OBSERVATIONS = "observations.md"
    LOG = "log.md"
    META = "meta.json"


WRITABLE_FILES = (GaiaTaskFile.CANVAS, GaiaTaskFile.ACTIVITY, GaiaTaskFile.OBSERVATIONS)
# Refuses a write the router does not own, from every file tool; {rel} is the path tried.
NOT_A_NOTES_FILE = (
    "Error: {rel} is not an editable notes file. Only "
    f"{', '.join(WRITABLE_FILES)} under /workspace/{GAIA_TASKS_DIRNAME}/<todo>/ can be edited."
)


@dataclass(frozen=True)
class RootFile:
    """A generated file at the gaia-tasks root (only index.md today)."""

    name: str


@dataclass(frozen=True)
class TaskFile:
    todo: TodoDocument
    filename: GaiaTaskFile


GaiaTaskPath = RootFile | TaskFile


class GaiaTaskPathError(ValueError):
    """A gaia-tasks path that names a todo we cannot resolve to exactly one doc."""


class NoteConflictError(Exception):
    """A note write lost a revision race against a concurrent writer.

    Raised by write_file when the todo still exists but its revision moved
    since the caller resolved it. Callers holding a re-appliable patch should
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
                f"tracked-todo files live at /workspace/{GAIA_TASKS_DIRNAME}/ (absolute path); "
                f"use /workspace/{tail}"
            )
        return None
    if len(parts) == 2:
        return RootFile(name=parts[1]) if parts[1] == INDEX_FILENAME else None
    if len(parts) != 3 or parts[2] not in GaiaTaskFile:
        return None
    todo = await _resolve_folder(parts[1], user_id)
    return TaskFile(todo=todo, filename=GaiaTaskFile(parts[2]))


async def _resolve_folder(folder: str, user_id: str) -> TodoDocument:
    if todo_repository.is_valid_id(folder):
        doc = await todo_repository.get(folder, user_id=user_id)
        if doc is None:
            raise GaiaTaskPathError(f"no tracked todo with id {folder}")
        if GAIA_TRACKED_LABEL not in doc.labels:
            raise GaiaTaskPathError(f"{folder} is not a tracked todo (no canvas)")
        return doc
    # `rpartition` splits on the last "-" with no maxsplit argument, so there is
    # no equivalent maxsplit mutant to suppress and the `[2]` tail stays a real
    # assertion target (the short id handed to the finder below).
    suffix = folder.rpartition("-")[2]
    matches = await todo_repository.find_tracked_by_short_id(user_id, short_id=suffix)
    if len(matches) == 1:
        return matches[0]
    if not matches:
        raise GaiaTaskPathError(
            f"no tracked todo matches folder '{folder}'; ls /workspace/{GAIA_TASKS_DIRNAME}/ "
            "or read its index.md for the current folder names"
        )
    ids = ", ".join(sorted(m.id for m in matches))
    raise GaiaTaskPathError(
        f"folder '{folder}' matches {len(matches)} tracked todos ({ids}); "
        "use the full todo id as the folder name instead"
    )


async def read_file(ref: GaiaTaskPath, user_id: str) -> str:
    if isinstance(ref, RootFile):
        return render_index(await fetch_active_projections(user_id))
    doc = ref.todo
    match ref.filename:
        case GaiaTaskFile.CANVAS:
            return doc.canvas_content or ""
        case GaiaTaskFile.ACTIVITY:
            return doc.activity_content or ""
        case GaiaTaskFile.OBSERVATIONS:
            return doc.observations_content or ""
        case GaiaTaskFile.LOG:
            return doc.log_content or ""
        case GaiaTaskFile.META:
            return meta_body(gaia_task_meta(doc))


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
        return f"Error: {ref.name} is generated from the todos and cannot be edited."
    if ref.filename not in WRITABLE_FILES:
        return (
            f"Error: {ref.filename.value} is system-written. Only "
            f"{', '.join(WRITABLE_FILES)} are editable under {GAIA_TASKS_DIRNAME}/."
        )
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
        if _added_lines(ref.todo.activity_content or "", content) is not None:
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
        if TIMESTAMPED_ENTRY.match(line):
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
        and standing_rules_changed(ref.todo.canvas_content, content)
    ):
        return STANDING_RULES_NOT_YOURS
    if ref.filename is GaiaTaskFile.CANVAS:
        content = with_missing_sections(content)
        store = write_canvas
    elif ref.filename is GaiaTaskFile.ACTIVITY:
        extended = _with_added_entries(ref.todo.activity_content or "", content)
        if extended is None:
            return None
        content = extended
        store = write_activity
    else:
        store = write_observations
    if not await store(
        ref.todo.id, writer.user_id, content, expected_updated_at=ref.todo.updated_at
    ):
        # The guarded write matched nothing: either the todo is gone or a
        # concurrent writer moved the revision. Re-read to tell them apart.
        if await todo_repository.get(ref.todo.id, user_id=writer.user_id) is None:
            return f"Error: tracked todo {ref.todo.id} no longer exists."
        raise NoteConflictError(ref.todo.id)
    try:
        await tracked_todo_service.system_log(
            todo_id=ref.todo.id,
            user_id=writer.user_id,
            event_type="CANVAS_UPDATED",
            details=f"Agent wrote {ref.filename.value} ({len(content)} chars)",
        )
    except Exception as e:
        log.warning(
            "gaia task audit log failed",
            error_type=type(e).__name__,
            todo_id=ref.todo.id,
            user_id=writer.user_id,
            exc_info=True,
        )
    return None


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
