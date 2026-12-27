"""Shared helpers for the persistent coding tools.

Centralizes:
  - user_id / session_id extraction from RunnableConfig
  - path canonicalization + workspace-containment checks (session-aware)
  - shell quoting
  - shorthand for emitting custom stream events to the frontend
"""

from __future__ import annotations

from collections.abc import Mapping
import contextlib
from datetime import UTC
import posixpath
import time
from typing import cast

from langchain_core.runnables import RunnableConfig

from app.agents.tools.temporary_chat import REMEMBERED_FILES_REFUSAL, memories_off
from app.agents.workspace.paths import (
    REMEMBERED_DIRNAMES,
    WORKSPACE_ROOT,
    MountRole,
    classify,
    detect_content_type,
    is_under_workspace,
    session_dir,
)
from app.constants.sandbox import WORKSPACE_TMP_SUFFIX
from app.models.agent_models import (
    current_stream_writer,
    get_session_id,
    get_user_id,
    read_agent_configurable,
)
from app.services import gaia_task_files
from app.services.sandbox import CodingSandbox
from app.services.storage.juicefs import leads_into
from app.utils.narrowing import is_json_object
from shared.py.wide_events import log

_SESSION_EVENT_KEYS = ("bash_data", "file_data", "artifact_data")


def note_writer(config: RunnableConfig, user_id: str) -> gaia_task_files.NoteWriter:
    """Name who writes a tracked todo's notes: the user, present unless this is a background run."""
    background = read_agent_configurable(config).execution_mode == "background"
    return gaia_task_files.NoteWriter(user_id=user_id, background=background)


def canonical_path(path: str, *, session_id: str | None) -> tuple[str, MountRole, str | None]:
    """Resolve a tool-supplied path to an absolute `/workspace` path.

    - Relative paths join to the session root (when `session_id` is known)
      else to `/workspace`. The session root is the base so that
      `artifacts/`, `user-uploaded/`, and `scratch/` are all reachable
      as plain `./X` and classify to the correct role (the artifact watcher
      keys off the real on-disk path, so they must not be scratch-nested).
    - Absolute paths must stay under `/workspace`.

    Returns (abs_path, role, role_conv_id).
    """
    if not path:
        raise ValueError("path is required")
    if not path.startswith("/"):
        base = session_dir(session_id) if session_id else WORKSPACE_ROOT
        path = posixpath.join(base, path)
    canonical = posixpath.normpath(path)
    if not is_under_workspace(canonical):
        raise ValueError("path must stay inside /workspace")
    role, conv = classify(canonical)
    return canonical, role, conv


def canonical_rel(path: str, *, session_id: str | None) -> tuple[str, str]:
    """Resolve a tool-supplied path to ``(abs_path, workspace_rel)``.

    Rejects a path that resolves to the workspace root itself (``rel == ""``),
    which is not a file. Raises ``ValueError`` on that or on any path that escapes
    ``/workspace``. Shared by the file-mining tools so their path handling can't
    drift.
    """
    abs_path, _, _ = canonical_path(path, session_id=session_id)
    rel = abs_path[len(WORKSPACE_ROOT) + 1 :] if abs_path != WORKSPACE_ROOT else ""
    if not rel:
        raise ValueError("path must be a file inside the workspace, not the workspace root")
    return abs_path, rel


async def require_open_path(config: RunnableConfig, abs_path: str) -> None:
    """Raise ValueError when a canonical path leads into a folder the run's chat may not see."""
    if memories_off(config) and await leads_into(
        get_user_id(config), posixpath.relpath(abs_path, WORKSPACE_ROOT), REMEMBERED_DIRNAMES
    ):
        raise ValueError(REMEMBERED_FILES_REFUSAL)


def sh_quote(s: str) -> str:
    """Single-quote a string for safe inclusion in a shell command."""
    return "'" + s.replace("'", "'\"'\"'") + "'"


async def atomic_write(sbx: CodingSandbox, abs_path: str, data: bytes) -> float:
    """Write bytes into the sandbox atomically; return the file's mtime (epoch s).

    Writes to a temp path then `rename`s into place — atomic on the same FS, so a
    concurrent reader never sees a partial file (and the watcher ignores the temp
    suffix). `rename` returns the new entry's metadata, giving the real mtime the
    artifact-event dedup signature needs with no extra round-trip.

    `EntryInfo.modified_time` is a NAIVE datetime in UTC (protobuf
    `Timestamp.ToDatetime()`), so it MUST be tagged UTC before `.timestamp()` —
    otherwise a non-UTC worker reinterprets it in local time and the epoch is off
    by the UTC offset, breaking dedup against the host/bash mtimes.
    """
    tmp_path = f"{abs_path}{WORKSPACE_TMP_SUFFIX}"
    await sbx.files.write(tmp_path, data)
    try:
        info = await sbx.files.rename(tmp_path, abs_path)
    except Exception:
        # Don't leave a half-written temp littering the workspace if the rename
        # fails (e.g. a transient sandbox blip). Best-effort — on a dead sandbox
        # the remove fails too, which is fine.
        with contextlib.suppress(Exception):
            await sbx.files.remove(tmp_path)
        raise
    mtime = getattr(info, "modified_time", None)
    return cast(
        "float", mtime.replace(tzinfo=UTC).timestamp() if mtime is not None else time.time()
    )


def safe_emit(event: Mapping[str, object], *, session_id: str | None = None) -> None:
    """Emit a custom stream event; a failed write is logged, never fails the tool.

    When `session_id` is given it is stamped into the
    artifact/bash/file payloads so the frontend can route the event to the
    right conversation.
    """
    if session_id is not None:
        for key in _SESSION_EVENT_KEYS:
            payload = event.get(key)
            if is_json_object(payload):
                payload.setdefault("session_id", session_id)
    try:
        current_stream_writer()(event)
    except Exception as e:
        log.debug("Stream writer failed silently", error_type=type(e).__name__)


# Re-exported from the pure workspace.paths module so non-agent callers
# (storage, HTTP endpoints) can reuse it without importing langchain.
__all__ = [
    "atomic_write",
    "canonical_path",
    "canonical_rel",
    "detect_content_type",
    "get_session_id",
    "get_user_id",
    "require_open_path",
    "safe_emit",
    "sh_quote",
]
