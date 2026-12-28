"""Shared building blocks for VFS materializers under /workspace/.

The two materializers (gaia_tasks_vfs, user_todos_vfs) project Postgres state
into JuiceFS as a hash-gated tree of folders, differing only in the per-doc
body fields, the active-set filter, the on-disk path constants, and the
GUIDE.md/index.md prose.

Everything else — slug/shortid naming, marker read/write, removing read-only
trees, meta-JSON encoding, the "only rewrite if changed" guard — is identical
and lives here. Its one app import is the dependency-free WorkspacePath, so it
stays cheap to load and safe to reference from anywhere in app.services.storage.
"""

from __future__ import annotations

from contextlib import suppress
from datetime import datetime
import hashlib
import json
import re
from typing import TypedDict

from app.services.storage.workspace_path import WorkspacePath

# --- Filenames every materializer agrees on ---------------------------------

META_FILENAME = "meta.json"
INDEX_FILENAME = "index.md"
GUIDE_FILENAME = "GUIDE.md"

# --- File modes ---------------------------------------------------------
# Read-only bodies make a raw `Edit` fail loudly instead of desyncing the
# projection; GUIDE/index are writable since we rewrite them each sync.

READONLY_MODE = 0o444
RW_MODE = 0o644
# A projected task folder is read-only too: `sed -i` and rename-based writers
# never open the 0444 body, they create a sibling and rename over it, which
# needs write permission on the directory, not the file.
READONLY_DIR_MODE = 0o555
RW_DIR_MODE = 0o755

# --- Slug / shortid policy --------------------------------------------------

SLUG_MAX_LEN = 40
SHORTID_LEN = 8
_SLUG_INVALID_RE = re.compile(r"[^a-z0-9]+")
_UNTITLED = "untitled"


class VfsProjection(TypedDict):
    """What every VFS area's projection carries: the stable id its signature is keyed by."""

    id: str


class TodoProjectionMeta(TypedDict):
    """The meta.json fields every todo projection carries, as its Postgres glue builds them from a TodoDocument."""

    title: str
    completed: bool
    completed_at: datetime | None
    priority: str
    due_date: datetime | None
    due_date_timezone: str | None
    labels: list[str]
    project_id: str | None
    created_at: datetime | None
    updated_at: datetime | None


# ====================================================================
# naming
# ====================================================================


def slugify(title: str | None) -> str:
    """Lowercase, alphanumeric + dashes, ≤ 40 chars; "untitled" on empty."""
    if not title:
        return _UNTITLED
    cleaned = _SLUG_INVALID_RE.sub("-", title.lower().strip()).strip("-")
    if not cleaned:
        return _UNTITLED
    return cleaned[:SLUG_MAX_LEN].rstrip("-") or _UNTITLED


def short_id(doc_id: str) -> str:
    """Last 8 hex chars of the ObjectId — the tail, not the timestamp head.

    An ObjectId opens with a 4-byte timestamp, so the head is identical for
    every doc minted in the same second and two same-second docs with alike
    titles collapsed into one folder.
    """
    return doc_id[-SHORTID_LEN:]


def folder_name(doc_id: str, title: str | None) -> str:
    """Human-readable <slug>-<shortid> folder name."""
    return f"{slugify(title)}-{short_id(doc_id)}"


# ====================================================================
# hashing
# ====================================================================


def hash_meta_only(meta: TodoProjectionMeta) -> str:
    """sha256 of the canonical JSON encoding of meta."""
    payload = json.dumps(meta, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def hash_body_with_meta(*bodies: str, meta: TodoProjectionMeta) -> str:
    """sha256 of each body then meta, NUL-separated.

    Used by materializers that project a body bigger than just the
    metadata (currently only gaia_tasks_vfs).
    """
    h = hashlib.sha256()
    for body in bodies:
        h.update(body.encode("utf-8"))  # pragma: no mutate — codec names are case-insensitive
        h.update(b"\x00")
    h.update(json.dumps(meta, sort_keys=True, default=str).encode("utf-8"))
    return h.hexdigest()


def catalog_signature(per_doc: dict[str, str]) -> str:
    """Stable hash of sorted id:sig pairs — gates the full sync."""
    joined = "\n".join(f"{tid}:{sig}" for tid, sig in sorted(per_doc.items()))
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()


# ====================================================================
# markers
# ====================================================================


def read_marker(path: WorkspacePath) -> str | None:
    """Return marker contents (stripped), or None if missing/unreadable."""
    try:
        return path.read_text().strip() or None
    except (OSError, ValueError):
        return None


def write_marker(path: WorkspacePath, value: str) -> None:
    """Stamp the marker. Creates parent dirs as needed."""
    path.parent.mkdir()
    path.write_text(value)


def per_doc_marker_path(per_doc_dir: WorkspacePath, doc_id: str) -> WorkspacePath:
    """Conventional path for a per-doc marker file inside per_doc_dir."""
    return per_doc_dir / f"{doc_id}.v"


def prune_per_doc_markers(per_doc_dir: WorkspacePath, active_ids: set[str]) -> None:
    """Remove per-doc markers whose id is no longer in active_ids."""
    if not per_doc_dir.is_dir():
        return
    for marker in per_doc_dir.iterdir():
        if marker.is_file() and marker.rel.suffix == ".v" and marker.rel.stem not in active_ids:
            marker.unlink()


# ====================================================================
# filesystem
# ====================================================================


def remove_tree(path: WorkspacePath) -> None:
    """Remove a projected folder, its 0555 folders included; what cannot be removed stays."""
    if path.is_symlink() or not path.is_dir():
        return
    with suppress(OSError):
        for folder in (path, *path.below(only_folders=True)):
            folder.chmod(RW_DIR_MODE)
    path.remove_tree(ignore_errors=True)


def matches_text(path: WorkspacePath, expected: str) -> bool:
    """Cheap "do we need to rewrite this file?" check.

    Treats decode errors as "doesn't match" so corrupted bytes get
    rewritten rather than silently kept. A symlink is treated as "matches"
    so the de-duplicated system-file symlinks (which point at the read-only
    _system mount and don't resolve host-side) are never clobbered.
    """
    if path.is_symlink():
        return True
    try:
        return path.read_text() == expected
    except (OSError, ValueError):
        return False


def write_readonly_body(target: WorkspacePath, content: str) -> None:
    """Write a projected body and chmod it to 0444.

    Unlinks first so an existing 0444 file does not block the overwrite —
    open(O_TRUNC | O_WRONLY) honours mode bits even for the owner.
    """
    target.unlink()
    target.write_text(content)
    target.chmod(READONLY_MODE)


def write_rw_if_changed(target: WorkspacePath, content: str) -> bool:
    """Write to target (mode 0644) only if content differs; return True if it wrote."""
    if matches_text(target, content):
        return False
    target.write_text(content)
    target.chmod(RW_MODE)
    return True


def write_rw_body(target: WorkspacePath, content: str) -> None:
    """Unconditionally write to target and chmod 0644.

    Used for index.md, which is small and cheaper to rewrite than to
    hash-compare on every sync.
    """
    target.write_text(content)
    target.chmod(RW_MODE)


def meta_body(meta: TodoProjectionMeta) -> str:
    """Serialize meta to canonical JSON for on-disk storage."""
    return json.dumps(meta, sort_keys=True, default=str, indent=2) + "\n"


# ====================================================================
# index rendering
# ====================================================================


def updated_at_key(meta: TodoProjectionMeta) -> str:
    """Sort key for index.md — updated_at, then created_at, then ""."""
    stamp = meta["updated_at"] or meta["created_at"]
    return stamp.isoformat() if stamp else ""
