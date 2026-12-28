"""Session lifecycle — user provisioning, deletion, idle scan.

Session dirs themselves are created on demand by the write/bash tool paths.
provision_user_workspace / materialize_user_integrations do the
user-level materialization, driven by registration, integration changes,
and startup — not by the chat turn. The rest is admin (idle prune, hard delete,
stale scan) reached from workers and the /sessions admin endpoints.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

from app.agents.workspace.skill_loader import library_hash
from app.services.storage.juicefs import (
    USERS_SUBDIR,
    _is_mounted,
    _mount_root,
    _require_mount,
    session_root,
    user_workspace_path,
)
from app.services.storage.metrics import FsOps, fs_timer
from app.services.storage.sessions._paths import session_base
from app.services.storage.sessions.meta import (
    SESSION_META_FILENAME,
    now_iso,
    parse_last_active,
    read_session_meta,
    write_session_meta,
)
from app.services.storage.sessions.skills import (
    materialize_instructions,
    materialize_skills,
    read_skills_marker,
    read_text_or_none,
    write_skills_marker,
)
from app.services.storage.workspace_path import WorkspacePath


def _materialize_if_stale(
    u_root: WorkspacePath,
    expected_hash: str,
    connected: set[str],
    instructions: dict[str, str],
    instructions_sig: str,
) -> None:
    """Rewrite the SKILL.md catalog + instructions projection if anything changed.

    Gated on three signatures: the global skill-library hash, the connected-set,
    and the per-user instructions hash. A change in any one triggers a rewrite;
    the per-file matches_text checks inside the materializers keep untouched
    files at zero I/O.
    """
    current = read_skills_marker(u_root)
    connected_marker_path = u_root / ".gaia" / "connected.v"
    instructions_marker_path = u_root / ".gaia" / "instructions.v"
    connected_signature = ",".join(sorted(connected))
    previous_connected = read_text_or_none(connected_marker_path)
    previous_instructions = read_text_or_none(instructions_marker_path)
    if (
        current == expected_hash
        and previous_connected == connected_signature
        and previous_instructions == instructions_sig
    ):
        return
    materialize_skills(u_root, connected)
    materialize_instructions(u_root, instructions)
    write_skills_marker(u_root, expected_hash)
    connected_marker_path.parent.mkdir()
    connected_marker_path.write_text(connected_signature)
    instructions_marker_path.write_text(instructions_sig)


async def materialize_user_integrations(user_id: str, connected_ids: set[str]) -> None:
    """Hash-gated materialization of the full SKILL.md catalog for a user.

    Soft-fails if the JuiceFS mount is missing (dev mode).
    """
    # Late-bound to break the storage -> sessions -> lifecycle -> service ->
    # storage import cycle (the service transitively re-enters the storage pkg).
    from app.services.user_instructions_service import (  # noqa: PLC0415 -- breaks the storage -> sessions -> lifecycle -> service -> storage import cycle
        get_all_instructions,
        instructions_signature,
        integration_instructions,
    )

    expected = library_hash()
    connected = set(connected_ids)
    instructions = integration_instructions(await get_all_instructions(user_id))
    instructions_sig = instructions_signature(instructions)

    def _go() -> None:
        if not _is_mounted():
            return
        u_root = user_workspace_path(user_id)
        _materialize_if_stale(u_root, expected, connected, instructions, instructions_sig)

    async with fs_timer(FsOps.MATERIALIZE_INTEGRATIONS):
        await asyncio.to_thread(_go)


async def provision_user_workspace(user_id: str, connected_ids: set[str] | None = None) -> None:
    """User-level workspace provisioning: system-file symlinks + the SKILL.md/instructions catalog.

    Run on events that change it — registration, integration
    connect/disconnect, startup — not every chat turn. Idempotent and
    hash-gated; soft-fails when JuiceFS is unmounted (native dev).
    """
    # Late-bound: ``app.services.storage`` re-exports this module, so importing
    # ``system_workspace`` (which imports ``storage.juicefs``) at top level would
    # re-enter the half-initialized storage package.
    from app.services.storage.system_workspace import (  # noqa: PLC0415 -- deferred
        link_system_files_into_workspace,
    )

    await link_system_files_into_workspace(user_id)
    await materialize_user_integrations(user_id, connected_ids or set())

    # Late-bound for the same reason (workspace_areas -> account_fs -> storage).
    from app.services.workspace_areas import all_areas  # noqa: PLC0415 -- deferred

    for area in all_areas():
        area.schedule_sync(user_id)


async def delete_session_dir(user_id: str, conv_id: str) -> None:
    """Delete a session dir, with every file in it; raise when any of it stays.

    A host with no mount point keeps no sessions. One whose mount is away raises
    JuiceFSUnavailable: the files are still there, only out of reach.
    """

    def _delete() -> None:
        if not _mount_root().exists():
            return
        _require_mount()
        try:
            base = session_root(user_id, conv_id)
        except ValueError:
            return
        if base.is_symlink() or not base.exists():
            return
        base.remove_tree()

    async with fs_timer(FsOps.DELETE_SESSION_DIR):
        await asyncio.to_thread(_delete)


async def touch_session_last_active(user_id: str, conv_id: str) -> None:
    """Bump .meta.json.last_active. Raises JuiceFSUnavailable if unmounted."""

    def _touch() -> None:
        base = session_base(user_id, conv_id)
        base.mkdir()
        meta = base / SESSION_META_FILENAME
        data = read_session_meta(meta)
        now = now_iso()
        data.setdefault("created_at", now)
        data.setdefault("msg_count", 0)
        data["last_active"] = now
        write_session_meta(meta, data)

    async with fs_timer(FsOps.TOUCH_LAST_ACTIVE):
        await asyncio.to_thread(_touch)


async def chmod_path(path: WorkspacePath, mode: int) -> None:
    """Off-loop chmod."""
    await asyncio.to_thread(path.chmod, mode)


def _stale_in_user_dir(user_id: str, cutoff: datetime) -> list[tuple[str, str]]:
    sessions_dir = user_workspace_path(user_id) / "sessions"
    if not sessions_dir.is_dir():
        return []
    found: list[tuple[str, str]] = []
    for sess in sorted(sessions_dir.iterdir(), key=lambda session: session.name):
        if not sess.is_dir():
            continue
        last_active = parse_last_active(sess / SESSION_META_FILENAME)
        if last_active is None or last_active >= cutoff:
            continue
        found.append((user_id, sess.name))
    return found


def _scan_stale_sessions(cutoff_days: int, limit: int | None) -> list[tuple[str, str]]:
    if not _is_mounted():
        return []
    users_root = _mount_root() / USERS_SUBDIR
    if not users_root.is_dir():
        return []
    cutoff = datetime.now(UTC) - timedelta(days=cutoff_days)
    stale: list[tuple[str, str]] = []
    for user_dir in sorted(users_root.iterdir()):
        if not user_dir.is_dir():
            continue
        stale.extend(_stale_in_user_dir(user_dir.name, cutoff))
        if limit is not None and len(stale) >= limit:
            return stale[:limit]
    return stale


async def list_stale_sessions(cutoff_days: int, limit: int | None = None) -> list[tuple[str, str]]:
    """Return (user_id, conv_id) for sessions inactive past cutoff_days.

    Sessions whose last_active cannot be parsed are skipped, never pruned.
    """
    async with fs_timer(FsOps.LIST_STALE_SESSIONS):
        return await asyncio.to_thread(_scan_stale_sessions, cutoff_days, limit)
