"""Serve an agent-written file over HTTP without letting it run on our origin.

Agent-generated artifacts are untrusted content served from the API origin,
which holds the session cookie. The owner's session-file endpoints stream them
through here so the stored-XSS fence lives in one place. A shared link's bytes
never come from this origin: app/services/links/serving.py serves them from the
content origin.
"""

import asyncio
import os
from typing import BinaryIO, override

from fastapi.responses import FileResponse
from starlette.types import Receive, Scope, Send

from app.agents.workspace.paths import detect_content_type
from app.services.storage.workspace_path import WorkspacePath

_DOWNLOAD_OCTET = "application/octet-stream"
# Content types a browser executes script from when navigated to top-level;
# served with a sandbox CSP so artifacts can't run JS on the API origin
# (which holds the session cookie). Covers every XML flavour detect_content_type emits.
_ACTIVE_CONTENT_TYPES = (
    "text/html",
    "image/svg+xml",
    "application/xhtml+xml",
    "application/xml",
)
_SANDBOX_CSP = {"Content-Security-Policy": "sandbox"}
# The owner's inline types; the rest download. HTML previews in a srcDoc iframe instead,
# and a PDF carries no sandbox CSP, which would block the browser's viewer.
_SAFE_INLINE_TYPES = ("image/png", "image/jpeg", "image/gif", "image/webp", "application/pdf")


class OpenFileResponse(FileResponse):
    """Serve a file that is already open, ranges included, and close it."""

    def __init__(
        self, file: BinaryIO, *, media_type: str, headers: dict[str, str], filename: str | None
    ) -> None:
        self._file = file
        # The open file's own path, so the bytes are those of the file whose facts are sent.
        super().__init__(
            path=f"/dev/fd/{file.fileno()}",
            stat_result=os.fstat(file.fileno()),
            media_type=media_type,
            headers=headers,
            filename=filename,
        )

    @override
    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        with self._file:
            await super().__call__(scope, receive, send)  # pragma: no mutate -- receive is unread


async def sandboxed_file_response(path: WorkspacePath, *, cache_control: str) -> OpenFileResponse:
    """Serve an owner's session file: known-safe types inline, active content sandboxed.

    Raises FileNotFoundError when there is no such file, ValueError when it is not the user's.
    """
    content_type = detect_content_type(path.name) or _DOWNLOAD_OCTET
    return OpenFileResponse(
        await asyncio.to_thread(path.open),
        media_type=content_type,
        headers={
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": cache_control,
            **(_SANDBOX_CSP if content_type in _ACTIVE_CONTENT_TYPES else {}),
        },
        # filename= emits an RFC-encoded Content-Disposition: attachment, so a
        # quoted/CR-LF filename can't inject the header.
        filename=None if content_type in _SAFE_INLINE_TYPES else path.name,
    )
