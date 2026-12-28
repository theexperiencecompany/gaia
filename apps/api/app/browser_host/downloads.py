"""The files a session's pages download: kept on the host for GAIA to take, never opened.

Chrome tells every connection of a browser about every session's downloads, the names and
addresses included. So only a file that landed in this session's own directory counts as its
own, and the proxy keeps the events themselves from the sandbox.
"""

from __future__ import annotations

import base64
from collections.abc import Callable
from pathlib import Path
import shutil
import tempfile

from app.browser_host.cdp_mux import CdpFrame, CdpMux, cdp_call
from app.browser_host.cdp_policy import DOWNLOAD_BEGINS, DOWNLOAD_PROGRESS
from app.browser_host.cdp_shapes import (
    DownloadBeginsEvent,
    DownloadProgress,
    DownloadProgressEvent,
    EventHead,
)
from app.browser_host.sandbox_wire import DownloadState, SavedDownload
from app.utils.background_tasks import IfCut, spawn_background_task

#: The largest file a page may download, and how many one session may hold.
DOWNLOAD_MAX_BYTES = 25_000_000
DOWNLOADS_PER_SESSION = 10
#: The bytes one read hands the sandbox.
DOWNLOAD_PART_BYTES = 1_000_000
_REFUSED = frozenset({DownloadState.TOO_LARGE, DownloadState.TOO_MANY})


class SessionDownloads:
    """One session's downloads, newest last."""

    def __init__(self, mux: CdpMux, context_id: str) -> None:
        self._mux = mux
        self._context_id = context_id
        self._directory = Path(tempfile.mkdtemp(prefix="gaia-downloads-"))
        # Every session's, by Chrome's id for it: only the ids in _own are this one's.
        self._names: dict[str, str] = {}
        self._own: dict[str, DownloadState] = {}
        self._unsubscribe: Callable[[], None] = mux.subscribe(self._note)

    async def allow(self) -> None:
        """Let the session's pages download, into its own directory alone."""
        await cdp_call(
            self._mux,
            "Browser.setDownloadBehavior",
            {
                "behavior": "allowAndName",
                "browserContextId": self._context_id,
                "downloadPath": str(self._directory),
                "eventsEnabled": True,
            },
        )

    def _note(self, frame: CdpFrame) -> None:
        method = EventHead.model_validate(frame).method
        if method == DOWNLOAD_BEGINS:
            begun = DownloadBeginsEvent.model_validate(frame).params
            self._names[begun.guid] = Path(begun.suggested_filename).name or "download"
        elif method == DOWNLOAD_PROGRESS:
            self._note_progress(DownloadProgressEvent.model_validate(frame).params)

    def _note_progress(self, progress: DownloadProgress) -> None:
        guid = progress.guid
        if guid not in self._own and not any(self._directory.glob(f"{guid}*")):
            return
        if self._own.get(guid) in _REFUSED:
            # The engine reports the cancel too, which says less than why.
            return
        self._own[guid] = progress.state
        if max(progress.total_bytes, progress.received_bytes) > DOWNLOAD_MAX_BYTES:
            self._refuse(guid, DownloadState.TOO_LARGE)
        elif len(self._own) > DOWNLOADS_PER_SESSION:
            self._refuse(guid, DownloadState.TOO_MANY)

    def _refuse(self, guid: str, why: DownloadState) -> None:
        self._own[guid] = why
        params = {"guid": guid, "browserContextId": self._context_id}
        spawn_background_task(
            cdp_call(self._mux, "Browser.cancelDownload", params), if_cut=IfCut.LOST
        )

    def listed(self) -> list[SavedDownload]:
        """Return the session's own downloads, oldest first; the paths stay on the host."""
        return [
            SavedDownload(id=guid, name=self._names[guid], size=self._size(guid), state=state)
            for guid, state in self._own.items()
        ]

    def _size(self, guid: str) -> int:
        path = self._directory / guid
        return path.stat().st_size if path.exists() else 0

    def part(self, guid: str, offset: int) -> str:
        """Return the next part of a finished download as base64, "" past its end; KeyError when it is not the session's."""
        if self._own.get(guid) is not DownloadState.COMPLETED:
            raise KeyError(guid)
        with (self._directory / guid).open("rb") as file:
            file.seek(offset)
            return base64.b64encode(file.read(DOWNLOAD_PART_BYTES)).decode()

    def drop(self) -> None:
        """Forget and delete every download: the session is over."""
        self._unsubscribe()
        shutil.rmtree(self._directory, ignore_errors=True)
