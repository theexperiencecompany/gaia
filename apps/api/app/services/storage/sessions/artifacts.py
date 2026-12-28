"""Artifact + user-uploaded listing, stat, path resolution, pinning.

Covers the read paths driving GET /sessions/<id>/artifacts. Every path is a
WorkspacePath, so no rel_path and no link reaches outside the user's folder.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import posixpath
import stat as stat_module
from typing import Literal

from app.agents.workspace.paths import (
    ARTIFACTS_DIRNAME,
    USER_UPLOADED_DIRNAME,
    detect_content_type,
)
from app.services.storage.juicefs import user_workspace_path
from app.services.storage.metrics import FsOps, fs_timer
from app.services.storage.sessions._paths import session_base
from app.services.storage.workspace_path import WorkspacePath

SessionRole = Literal["artifacts", "uploaded"]
_ROLE_DIRNAMES: dict[SessionRole, str] = {
    "artifacts": ARTIFACTS_DIRNAME,
    "uploaded": USER_UPLOADED_DIRNAME,
}


class ArtifactsScanIncomplete(Exception):
    """The walk could not read part of the tree, so its listing is not the whole tree."""


@dataclass(slots=True)
class ArtifactInfo:
    """A single listed artifact/upload: relative path, size, mtime, MIME type."""

    path: str
    size_bytes: int
    mtime: float
    content_type: str | None
    inode: int = 0


def _list_files(base: WorkspacePath, *, complete_required: bool = False) -> list[ArtifactInfo]:
    """List regular files under base.

    Walks with os.scandir, not Path.rglob: a DirEntry's cached d_type/stat costs
    at most one JuiceFS metadata round-trip. Symlinks are skipped and never
    followed; complete_required raises on a read error instead of shrinking the
    listing.
    """
    out: list[ArtifactInfo] = []
    stack = [base]
    while stack:
        _scan_one_dir(stack.pop(), base, stack, out, complete_required=complete_required)
    out.sort(key=lambda a: a.path)
    return out


def _scan_one_dir(
    folder: WorkspacePath,
    base: WorkspacePath,
    stack: list[WorkspacePath],
    out: list[ArtifactInfo],
    *,
    complete_required: bool,
) -> None:
    """Scan a single directory: queue subdirs onto stack, append files to out.

    Symlinks are skipped and never followed, so the walk cannot escape base. An
    entry gone mid-walk is skipped; complete_required raises on any other read
    error rather than returning an incomplete listing.
    """
    try:
        with folder.scan() as it:
            for entry in it:
                path = folder / entry.name
                try:
                    if entry.is_symlink():
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        stack.append(path)
                        continue
                    if not entry.is_file(follow_symlinks=False):
                        continue
                    st = entry.stat(follow_symlinks=False)
                except FileNotFoundError:
                    continue
                except OSError as error:
                    if complete_required:
                        raise ArtifactsScanIncomplete(str(path.rel)) from error
                    continue
                out.append(
                    ArtifactInfo(
                        path=str(path.rel.relative_to(base.rel)),
                        size_bytes=st.st_size,
                        mtime=st.st_mtime,
                        content_type=detect_content_type(entry.name),
                        inode=st.st_ino,
                    )
                )
    except FileNotFoundError:
        return
    except (OSError, ValueError) as error:  # ValueError: not a place in the user's folder
        if complete_required:
            raise ArtifactsScanIncomplete(str(folder.rel)) from error


async def list_artifacts(
    user_id: str, conv_id: str, *, complete_required: bool = False
) -> list[ArtifactInfo]:
    """Recursive scan of a session's artifacts/."""

    def _go() -> list[ArtifactInfo]:
        return _list_files(
            session_base(user_id, conv_id) / ARTIFACTS_DIRNAME,
            complete_required=complete_required,
        )

    async with fs_timer(FsOps.LIST_ARTIFACTS):
        return await asyncio.to_thread(_go)


async def list_user_uploaded(user_id: str, conv_id: str) -> list[ArtifactInfo]:
    """Recursive scan of a session's user-uploaded/."""

    def _go() -> list[ArtifactInfo]:
        return _list_files(session_base(user_id, conv_id) / USER_UPLOADED_DIRNAME)

    async with fs_timer(FsOps.LIST_USER_UPLOADED):
        return await asyncio.to_thread(_go)


async def stat_artifact(user_id: str, conv_id: str, rel_path: str) -> ArtifactInfo | None:
    """Stat a single file under artifacts/. Returns None if not a file."""

    def _stat() -> ArtifactInfo | None:
        target = session_base(user_id, conv_id) / ARTIFACTS_DIRNAME / rel_path
        try:
            st = target.stat()
        except OSError:
            return None
        if not stat_module.S_ISREG(st.st_mode):
            return None
        return ArtifactInfo(
            path=posixpath.normpath(rel_path),
            size_bytes=st.st_size,
            mtime=st.st_mtime,
            content_type=detect_content_type(target.name),
            inode=st.st_ino,
        )

    async with fs_timer(FsOps.STAT_ARTIFACT):
        return await asyncio.to_thread(_stat)


async def resolve_session_path(
    user_id: str, conv_id: str, role: SessionRole, rel_path: str
) -> WorkspacePath:
    """Resolve a request path under a session's artifacts/ or user-uploaded/ root.

    Raises JuiceFSUnavailable if the mount is missing, ValueError if
    rel_path escapes the root. Opening the file says whether it exists.
    """

    def _resolve() -> WorkspacePath:
        return session_base(user_id, conv_id) / _ROLE_DIRNAMES[role] / rel_path

    async with fs_timer(FsOps.RESOLVE_SESSION_PATH, role=role):
        return await asyncio.to_thread(_resolve)


async def pin_session_artifact(
    user_id: str, conv_id: str, rel_path: str, target_name: str | None = None
) -> str:
    """Copy an artifact into the user's cross-session pinned/ dir.

    Returns the /workspace/... path of the pinned copy.
    """

    def _pin() -> str:
        src = session_base(user_id, conv_id) / ARTIFACTS_DIRNAME / rel_path
        dest = user_workspace_path(user_id) / "pinned" / (target_name or src.name)
        with src.open() as artifact:
            dest.parent.mkdir()
            dest.copy_from(artifact)
        return f"/workspace/{dest.rel}"

    async with fs_timer(FsOps.PIN_ARTIFACT):
        return await asyncio.to_thread(_pin)
