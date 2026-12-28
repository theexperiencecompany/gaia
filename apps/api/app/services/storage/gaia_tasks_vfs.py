"""Gaia-tasks VFS catalog materialization for /workspace/gaia-tasks/.

Postgres is the source of truth; the on-disk tree is a hash-gated projection
— steady-state syncs do zero I/O because the catalog marker
(.gaia/gaia-tasks.v) and per-doc markers (.gaia/gaia-tasks/<id>.v)
short-circuit unchanged content.

Layout under <user_root>/gaia-tasks/: GUIDE.md and index.md (mode 0644),
plus per-doc <slug>-<shortid>/ folders holding canvas.md, activity.md,
observations.md, log.md and meta.json (mode 0444). Folder names are a kebab-case title (up to 40 chars) plus the
ObjectId's last 8 hex chars; a title rename removes the stale folder and
writes a fresh one under the new slug.

cleanup_legacy_todos_dir is a one-shot migration removing the prior release's
/workspace/todos/ projection, kept for a release or two before deletion.
"""

from __future__ import annotations

from datetime import datetime
from typing import TypedDict

from app.services.storage._vfs_common import (
    GUIDE_FILENAME,
    INDEX_FILENAME,
    META_FILENAME,
    READONLY_DIR_MODE,
    RW_DIR_MODE,
    TodoProjectionMeta,
    VfsProjection,
    folder_name as common_folder_name,
    hash_body_with_meta,
    meta_body,
    per_doc_marker_path,
    prune_per_doc_markers,
    read_marker,
    remove_tree,
    updated_at_key,
    write_marker,
    write_readonly_body,
    write_rw_body,
    write_rw_if_changed,
)
from app.services.storage.user_todos_vfs import (
    USER_TODOS_MARKER,
    USER_TODOS_PER_DOC_MARKER_DIR,
)
from app.services.storage.workspace_path import WorkspacePath

# --- Path constants ---------------------------------------------------------

GAIA_TASKS_DIRNAME = "gaia-tasks"
GAIA_TASKS_MARKER = ".gaia/gaia-tasks.v"
GAIA_TASKS_PER_DOC_MARKER_DIR = ".gaia/gaia-tasks"
CANVAS_FILENAME = "canvas.md"
ACTIVITY_FILENAME = "activity.md"
OBSERVATIONS_FILENAME = "observations.md"
LOG_FILENAME = "log.md"

# --- Legacy paths (one-shot migration from the prior release) ---------------

LEGACY_TODOS_DIRNAME = "todos"
LEGACY_TODOS_MARKER = ".gaia/todos.v"
LEGACY_TODOS_PER_DOC_MARKER_DIR = ".gaia/todos"


class GaiaTaskMeta(TodoProjectionMeta):
    """A gaia-task's meta.json: the shared todo fields plus the tracking ones."""

    references: list[str]
    scheduled_at: datetime | None
    recurrence: str | None
    expires_at: datetime | None


class GaiaTaskBodies(TypedDict):
    """A gaia-task's note files: read from Postgres only when its folder is stale."""

    canvas: str
    activity: str
    observations: str
    log: str


class GaiaTaskProjection(VfsProjection):
    """In-memory shape passed from the Postgres glue to the materializer.

    bodies is None until a stale folder needs them.
    """

    meta: GaiaTaskMeta
    bodies: GaiaTaskBodies | None


# ====================================================================
# signatures (per-doc body shape is canvas + activity + observations + log + meta)
# ====================================================================


def per_doc_signature(doc: GaiaTaskProjection) -> str:
    """sha256 of meta, whose updated_at moves on every write: gates per-folder rewrite unread."""
    return hash_body_with_meta(meta=doc["meta"])


def stale_task_ids(user_root: WorkspacePath, docs: list[GaiaTaskProjection]) -> list[str]:
    """Return the ids whose folder is missing or written from another version: those needing bodies."""
    tasks_root = user_root / GAIA_TASKS_DIRNAME
    per_doc_dir = gaia_tasks_per_doc_dir(user_root)
    return [
        doc["id"]
        for doc in docs
        if read_marker(per_doc_marker_path(per_doc_dir, doc["id"])) != per_doc_signature(doc)
        or not (tasks_root / _folder_name(doc)).is_dir()
    ]


# ====================================================================
# marker accessors (re-exported as named public API for the Postgres glue)
# ====================================================================


def gaia_tasks_marker_path(user_root: WorkspacePath) -> WorkspacePath:
    return user_root / GAIA_TASKS_MARKER


def gaia_tasks_per_doc_dir(user_root: WorkspacePath) -> WorkspacePath:
    return user_root / GAIA_TASKS_PER_DOC_MARKER_DIR


def read_gaia_tasks_marker(user_root: WorkspacePath) -> str | None:
    """Catalog marker reader — kept for backwards-compatible imports."""
    return read_marker(gaia_tasks_marker_path(user_root))


def write_gaia_tasks_marker(user_root: WorkspacePath, value: str) -> None:
    """Catalog marker writer — kept for backwards-compatible imports."""
    write_marker(gaia_tasks_marker_path(user_root), value)


# ====================================================================
# migration cleanup (one-shot)
# ====================================================================


def cleanup_legacy_todos_dir(user_root: WorkspacePath) -> bool:
    """Remove the prior release's /todos/ projection if present; idempotent.

    Gated on .gaia/todos.v (the legacy marker). /todos/ is the SAME path in
    both layouts, and a migrating user can have that marker alongside an
    already-written user-todos projection, so the shared content dir is only
    removed while the new projection hasn't claimed it.
    """
    legacy_marker = user_root / LEGACY_TODOS_MARKER
    if not legacy_marker.exists():
        return False
    # Either marker means the new projection owns the dir: the service path
    # stamps the top-level one, while `materialize_user_todos` on its own only
    # writes per-doc markers.
    claimed = (user_root / USER_TODOS_MARKER).exists() or (
        user_root / USER_TODOS_PER_DOC_MARKER_DIR
    ).exists()
    if not claimed:
        remove_tree(user_root / LEGACY_TODOS_DIRNAME)
    remove_tree(user_root / LEGACY_TODOS_PER_DOC_MARKER_DIR)
    legacy_marker.unlink()
    return True


# ====================================================================
# index.md rendering
# ====================================================================


def _glyph(meta: GaiaTaskMeta) -> str:
    return "DONE" if meta.get("completed") else "OPEN"


def _folder_name(doc: GaiaTaskProjection) -> str:
    meta: GaiaTaskMeta = doc["meta"]
    return common_folder_name(doc["id"], meta.get("title"))


def _recency(doc: GaiaTaskProjection) -> str:
    return updated_at_key(doc["meta"])


def render_index(docs: list[GaiaTaskProjection]) -> str:
    """Build the generated index.md body: one line per task, newest-updated first."""
    header = (
        "<!-- Generated index of active gaia-tasks. Sorted by "
        "last-updated, newest first. Do not edit — regenerated on every "
        "sync. -->\n"
    )
    sorted_docs: list[GaiaTaskProjection] = sorted(docs, key=_recency, reverse=True)
    if not sorted_docs:
        return header + "\n# No active gaia-tasks.\n"
    body = []
    for d in sorted_docs:
        meta: GaiaTaskMeta = d["meta"]
        title = (meta.get("title") or "(untitled)").replace("\n", " ").strip()
        updated = updated_at_key(meta) or "—"
        body.append(f"- [{_glyph(meta)}] `{_folder_name(d)}`  {title}  _(updated {updated})_")
    return "\n".join([header, "", *body]) + "\n"


# ====================================================================
# materialize — split into named steps for readability
# ====================================================================


def materialize_gaia_tasks(
    user_root: WorkspacePath, docs: list[GaiaTaskProjection], guide_md: str
) -> int:
    """Idempotently project docs into <user_root>/gaia-tasks/.

    Returns the number of task bodies rewritten (excluding GUIDE / index).
    """
    cleanup_legacy_todos_dir(user_root)

    tasks_root = user_root / GAIA_TASKS_DIRNAME
    tasks_root.mkdir()
    write_rw_if_changed(tasks_root / GUIDE_FILENAME, guide_md)

    written, expected_folders = _write_changed_docs(user_root, tasks_root, docs)
    _remove_stale_folders(tasks_root, expected_folders)
    prune_per_doc_markers(gaia_tasks_per_doc_dir(user_root), {d["id"] for d in docs})
    write_rw_body(tasks_root / INDEX_FILENAME, render_index(docs))
    return written


def _write_changed_docs(
    user_root: WorkspacePath, tasks_root: WorkspacePath, docs: list[GaiaTaskProjection]
) -> tuple[int, set[str]]:
    """Write the per-doc bodies that changed; return (count, expected folder names)."""
    expected: set[str] = set()
    written = 0
    per_doc_dir = gaia_tasks_per_doc_dir(user_root)
    for doc in docs:
        fname = _folder_name(doc)
        expected.add(fname)
        sig = per_doc_signature(doc)
        folder = tasks_root / fname
        marker_path = per_doc_marker_path(per_doc_dir, doc["id"])
        if read_marker(marker_path) == sig and folder.is_dir():
            continue

        bodies: GaiaTaskBodies | None = doc["bodies"]
        if bodies is None:
            raise ValueError(
                f"gaia-task {doc['id']} is stale on disk but its bodies were not loaded"
            )
        folder.mkdir()
        folder.chmod(RW_DIR_MODE)
        write_readonly_body(folder / CANVAS_FILENAME, bodies["canvas"])
        write_readonly_body(folder / ACTIVITY_FILENAME, bodies["activity"])
        write_readonly_body(folder / OBSERVATIONS_FILENAME, bodies["observations"])
        write_readonly_body(folder / LOG_FILENAME, bodies["log"])
        write_readonly_body(folder / META_FILENAME, meta_body(doc["meta"]))
        folder.chmod(READONLY_DIR_MODE)
        write_marker(marker_path, sig)
        written += 1
    return written, expected


def _remove_stale_folders(tasks_root: WorkspacePath, expected: set[str]) -> None:
    """Remove subdirectories of tasks_root not in expected."""
    for child in tasks_root.iterdir():
        if child.is_dir() and child.name not in expected:
            remove_tree(child)


# Public surface used by app.services.gaia_tasks_fs. Generic helpers
# (catalog_signature, read_marker, write_marker) live in _vfs_common —
# import them from there, not via this module.
__all__ = [
    "GAIA_TASKS_DIRNAME",
    "GAIA_TASKS_MARKER",
    "GAIA_TASKS_PER_DOC_MARKER_DIR",
    "GaiaTaskBodies",
    "GaiaTaskProjection",
    "cleanup_legacy_todos_dir",
    "gaia_tasks_marker_path",
    "materialize_gaia_tasks",
    "per_doc_signature",
    "read_gaia_tasks_marker",
    "stale_task_ids",
    "write_gaia_tasks_marker",
]
