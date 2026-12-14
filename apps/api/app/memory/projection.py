"""/workspace/memory materializer — pure filesystem + rendering, no DB.

Postgres is the source of truth. The on-disk tree is a hash-gated read-only
projection (mode 0444 like the gaia-tasks bodies): the agent reads it with
ls/cat/grep; mutations go through the memory tools → engine →
re-projection.

Layout under <user_root>/memory/::

    GUIDE.md                      hand-authored, mode 0644
    user.md  memory.md  agenda.md  people.md   mode 0444
    journal/YYYY-MM-DD.md         last 30 days, mode 0444
    facts/<category_path>.md      one file per leaf folder, mode 0444

The Postgres glue lives in :mod:app.services.memory_fs.
"""

from __future__ import annotations

from collections.abc import Sequence
from contextlib import suppress
from datetime import date as date_type
import errno
import hashlib
import os
from pathlib import Path

from app.memory.pg_store.episodes import EpisodeEntry
from app.services.storage._vfs_common import (
    GUIDE_FILENAME,
    READONLY_MODE,
    VfsProjection,
    write_rw_if_changed,
)
from shared.py.wide_events import log

# --- Path constants ---------------------------------------------------------

MEMORY_DIRNAME = "memory"
MEMORY_MARKER = ".gaia/memory.v"
JOURNAL_DIRNAME = "journal"
FACTS_DIRNAME = "facts"


class MemoryFileProjection(VfsProjection):
    """One projected file: stable id, path under memory/, full content."""

    path: str
    content: str


# ====================================================================
# signatures + marker
# ====================================================================


def per_doc_signature(doc: MemoryFileProjection) -> str:
    """sha256 of path + content — feeds the catalog signature gate."""
    digest = hashlib.sha256()
    digest.update(doc["path"].encode("utf-8"))
    digest.update(b"\x00")
    digest.update(doc["content"].encode("utf-8"))
    return digest.hexdigest()


def memory_marker_path(user_root: Path) -> Path:
    return user_root / MEMORY_MARKER


# ====================================================================
# rendering (pure helpers the Postgres glue feeds with primitives)
# ====================================================================


def render_journal_page(date: date_type, entries: list[EpisodeEntry], summary: str | None) -> str:
    """One journal day: timestamped lines plus the rollover summary when set."""
    lines = [f"# {date.isoformat()}", ""]
    lines.extend(f"- {entry.get('time', '')} {entry.get('text', '')}".rstrip() for entry in entries)
    if summary:
        lines.extend(["", "## Summary", "", summary])
    return "\n".join(lines) + "\n"


def render_facts_page(category_path: str, facts: list[tuple[str, str, float]]) -> str:
    """One category leaf: latest facts as bullets with id/importance markers.

    facts is (memory_id, content, importance) tuples, newest first.
    """
    lines = [f"# {category_path}", ""]
    lines.extend(
        f"- {content}  <!-- id:{memory_id} importance:{importance:.1f} -->"
        for memory_id, content, importance in facts
    )
    return "\n".join(lines) + "\n"


# ====================================================================
# materialize
# ====================================================================


_DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
_READ_FLAGS = os.O_RDONLY | os.O_NOFOLLOW
_WRITE_FLAGS = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW


def _safe_relative_parts(path: str) -> tuple[str, ...] | None:
    if not path or "\\" in path or "\x00" in path:
        return None
    parts = tuple(path.split("/"))
    if any(part in {"", ".", ".."} for part in parts):
        return None
    return parts


def _open_subdirs(root_fd: int, names: Sequence[str], *, create: bool) -> int:
    """Open a chain of directories from root_fd without following any symlink."""
    fd = os.dup(root_fd)
    try:
        for name in names:
            try:
                next_fd = os.open(name, _DIRECTORY_FLAGS, dir_fd=fd)
            except FileNotFoundError:
                if not create:
                    raise
                os.mkdir(name, mode=0o755, dir_fd=fd)
                next_fd = os.open(name, _DIRECTORY_FLAGS, dir_fd=fd)
            except OSError as exc:
                if exc.errno in (errno.ELOOP, errno.ENOTDIR):
                    raise ValueError(f"unsafe memory projection path: {name!r}") from exc
                raise
            os.close(fd)
            fd = next_fd
        return fd
    except BaseException:
        os.close(fd)
        raise


def _projected_file_matches(dir_fd: int, name: str, expected: str) -> bool:
    """Read the file relative to dir_fd; a symlink or unreadable entry never matches."""
    try:
        fd = os.open(name, _READ_FLAGS, dir_fd=dir_fd)
    except OSError:
        return False
    try:
        with os.fdopen(fd, "rb") as handle:
            decoded = handle.read().decode("utf-8")  # pragma: no mutate — utf-8 aliases
            return decoded == expected
    except (OSError, UnicodeDecodeError):
        return False


def _write_projected_file(root_fd: int, rel_path: str, content: str) -> bool:
    """Write one projected body below root_fd using dirfd-relative, no-follow operations."""
    parts = _safe_relative_parts(rel_path)
    if parts is None:
        raise ValueError(f"unsafe memory projection path: {rel_path!r}")
    parent_fd = _open_subdirs(root_fd, parts[:-1], create=True)
    try:
        name = parts[-1]
        if _projected_file_matches(parent_fd, name, content):
            return False
        with suppress(FileNotFoundError):
            os.unlink(name, dir_fd=parent_fd)
        fd = os.open(name, _WRITE_FLAGS, 0o600, dir_fd=parent_fd)
        try:
            data = content.encode("utf-8")  # pragma: no mutate — utf-8 aliases
            view = memoryview(data)
            while view:
                written = os.write(fd, view)
                view = view[written:]
            os.fchmod(fd, READONLY_MODE)
        finally:
            os.close(fd)
        return True
    finally:
        os.close(parent_fd)


def materialize_memory(user_root: Path, docs: list[MemoryFileProjection], guide_md: str) -> int:
    """Idempotently project docs into <user_root>/memory/.

    Returns the number of file bodies rewritten (excluding GUIDE.md). Files
    and journal days that disappeared from the projection are removed, and
    emptied directories pruned.
    """
    memory_root = user_root / MEMORY_DIRNAME
    memory_root.mkdir(parents=True, exist_ok=True)
    write_rw_if_changed(memory_root / GUIDE_FILENAME, guide_md)

    written = 0
    expected = {GUIDE_FILENAME}
    root_fd = os.open(memory_root, _DIRECTORY_FLAGS)
    try:
        for doc in docs:
            try:
                if _write_projected_file(root_fd, doc["path"], doc["content"]):
                    written += 1
            except ValueError as exc:
                log.warning(
                    "memory_projection_path_escape_blocked",
                    path=doc["path"],
                    error_type=type(exc).__name__,
                    error=str(exc),
                )
                continue
            expected.add(doc["path"])
    finally:
        os.close(root_fd)

    _remove_stale_paths(memory_root, expected)
    return written


def _remove_stale_paths(memory_root: Path, expected: set[str]) -> None:
    """Drop files no longer projected and prune directories they emptied.

    Reverse-sorted rglob visits children before their parent directory,
    so an emptied folder is removable in the same pass. Symlinks (the
    de-duplicated system GUIDE.md) count as files and are kept via
    expected.
    """
    for path in sorted(memory_root.rglob("*"), reverse=True):
        if path.is_dir() and not path.is_symlink():
            if not any(path.iterdir()):
                path.rmdir()
        elif path.relative_to(memory_root).as_posix() not in expected:
            path.unlink(missing_ok=True)


__all__ = [
    "FACTS_DIRNAME",
    "JOURNAL_DIRNAME",
    "MEMORY_DIRNAME",
    "MEMORY_MARKER",
    "MemoryFileProjection",
    "materialize_memory",
    "memory_marker_path",
    "per_doc_signature",
    "render_facts_page",
    "render_journal_page",
]
