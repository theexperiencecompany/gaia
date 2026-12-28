"""The file a cell puts in a page's file field: collected on the host, shown to the user, then handed to Chrome.

The sandbox sends a file in parts (its harness takes 64 KiB a request) and then names the field.
What the user approves is read off the bytes held here, so the sandbox cannot misname a file.
Chrome reads a field's files from disk when the page asks for them, so each is kept for as long as its session.
"""

from __future__ import annotations

import base64
import binascii
from dataclasses import dataclass
import hashlib
from pathlib import Path
import shutil
import tempfile

from app.browser_host.sandbox_wire import ATTACH_MAX_BYTES

#: The names a field that takes several files holds now; none for one that takes a single file.
KEPT_FILES_FUNCTION = "function() { return this.multiple ? [...this.files].map(f => f.name) : []; }"
ATTACH_TOO_LARGE = (
    f"A file over {ATTACH_MAX_BYTES // 1_000_000} MB cannot be attached in this browser"
)
PART_UNREADABLE = "A part of the file did not arrive as sent; attach it again"
NAME_UNUSABLE = "This file's name cannot be used; rename it and attach it again"
#: The longest file name the host's disk takes.
_NAME_MAX_BYTES = 255


class FileRefused(Exception):
    """Raised with the reason a file cannot be attached."""


@dataclass(frozen=True, slots=True)
class HeldFile:
    """A file as the field will get it."""

    name: str
    data: bytes

    @property
    def summary(self) -> str:
        """Say what is attached in the user's words, the size as they know it."""
        kilobytes = max(1, round(len(self.data) / 1000))
        size = f"{kilobytes} KB" if kilobytes < 1000 else f"{kilobytes / 1000:.1f} MB"
        return f'Attach "{self.name}" ({size})'

    @property
    def digest(self) -> str:
        """Return what tells this file from any other: its name and every byte."""
        return hashlib.sha256(f"{self.name}\n".encode() + self.data).hexdigest()


class FileParts:
    """The parts of the one file a connection is sending."""

    def __init__(self) -> None:
        self._data = bytearray()

    def add(self, part: str) -> int:
        """Keep one more base64 part and return the bytes held; FileRefused, dropping them all, when it cannot be."""
        try:
            data = base64.b64decode(part, validate=True)
        except binascii.Error as exc:
            self._data.clear()
            raise FileRefused(PART_UNREADABLE) from exc
        if len(self._data) + len(data) > ATTACH_MAX_BYTES:
            self._data.clear()
            raise FileRefused(ATTACH_TOO_LARGE)
        self._data += data
        return len(self._data)

    def take(self, name: str) -> HeldFile:
        """Return the file the parts make up, named without any folder, and start the next one."""
        data, self._data = bytes(self._data), bytearray()
        bare = Path(name).name
        if bare in ("", "..") or "\0" in bare or len(bare.encode()) > _NAME_MAX_BYTES:
            raise FileRefused(NAME_UNUSABLE)
        return HeldFile(bare, data)


class SessionFiles:
    """The files attached in one browser session, on the disk Chrome reads them from."""

    def __init__(self) -> None:
        self._directory: Path | None = None
        self._paths: dict[str, Path] = {}

    def put(self, file: HeldFile) -> None:
        """Write a file under its own name; one attached earlier under that name keeps its own copy."""
        if self._directory is None:
            self._directory = Path(tempfile.mkdtemp(prefix="gaia-attached-"))
        path = Path(tempfile.mkdtemp(dir=self._directory)) / file.name
        path.write_bytes(file.data)
        self._paths[file.name] = path

    def paths(self, names: list[str]) -> list[str]:
        """Return where the named files are, leaving out any this session never attached."""
        return [str(self._paths[name]) for name in names if name in self._paths]

    def drop(self) -> None:
        """Delete every file: the session is over."""
        directory, self._directory = self._directory, None
        self._paths.clear()
        if directory is not None:
            shutil.rmtree(directory)
