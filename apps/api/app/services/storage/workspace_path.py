"""The one way to a file in a user's workspace folder.

A WorkspacePath joins like a Path and has the same verbs, but it has no host path to hand out.
Every verb resolves the user's own links, refuses what lies outside the user's folder, then
walks down from that folder one open folder at a time, following nothing.
"""

from __future__ import annotations

from collections.abc import Generator, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
import errno
import os
from pathlib import Path, PurePosixPath
import posixpath
import shutil
import stat
from typing import BinaryIO

# O_PATH, where there is one, only passes through a folder: the filesystem is not asked to open it.
_THROUGH = getattr(os, "O_PATH", os.O_RDONLY) | os.O_DIRECTORY | os.O_NOFOLLOW
_LIST = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
# O_NONBLOCK: a named pipe must not hold the caller.
_READ = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
_WRITE = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW | os.O_NONBLOCK
_NOT_THERE = (errno.ENOENT, errno.ENOTDIR, errno.ELOOP)


@dataclass(frozen=True, slots=True)
class WorkspacePath:
    """A place in one user's folder, named by its path below that folder."""

    _root: Path = field(repr=False)
    rel: PurePosixPath = field(default_factory=PurePosixPath)

    def __truediv__(self, below: str) -> WorkspacePath:
        """Join a path that stays below this one; ValueError when it is absolute or climbs out."""
        tidy = posixpath.normpath(below)
        if tidy.startswith("/") or tidy.split("/")[0] == "..":
            raise ValueError(f"path {below} escapes the workspace root")
        return WorkspacePath(self._root, self.rel / tidy)

    @property
    def name(self) -> str:
        return self.rel.name

    @property
    def parent(self) -> WorkspacePath:
        return WorkspacePath(self._root, self.rel.parent)

    @contextmanager
    def _located(self, *, follow: bool = True, make: bool = False) -> Generator[tuple[int, str]]:
        """Yield the open folder this path is in and its name there; follow=False keeps a last link as it is."""
        root = Path(os.path.realpath(self._root))
        here = root / self.rel
        if follow or here == root:
            real = Path(os.path.realpath(here))
        else:
            real = Path(os.path.realpath(here.parent)) / here.name
        if not real.is_relative_to(root):
            raise ValueError(f"path {self.rel} escapes the workspace root")
        # From the folder above the user's, which is ours alone.
        *folders, name = real.relative_to(root.parent).parts
        at = os.open(root.parent, _THROUGH)
        try:
            for folder in folders:
                inner = _enter(at, folder, make=make)
                os.close(at)
                at = inner
            yield at, name
        except OSError as error:
            if error.errno in _NOT_THERE and not make:
                raise FileNotFoundError(
                    errno.ENOENT, os.strerror(errno.ENOENT), str(self.rel)
                ) from error
            raise
        finally:
            os.close(at)

    def _mode(self, *, follow: bool = True) -> int:
        """Return the mode bits, 0 when nothing is there or it lies outside the user's folder."""
        try:
            with self._located(follow=follow) as (folder, name):
                mode = os.stat(name, dir_fd=folder, follow_symlinks=False).st_mode
        except (FileNotFoundError, ValueError):
            return 0
        # A link that is still one after it was followed goes in circles.
        return 0 if follow and stat.S_ISLNK(mode) else mode

    def exists(self) -> bool:
        return self._mode() != 0

    def is_file(self) -> bool:
        return stat.S_ISREG(self._mode())

    def is_dir(self) -> bool:
        return stat.S_ISDIR(self._mode())

    def is_symlink(self) -> bool:
        return stat.S_ISLNK(self._mode(follow=False))

    def stat(self) -> os.stat_result:
        with self._located() as (folder, name):
            return os.stat(name, dir_fd=folder, follow_symlinks=False)

    def open(self) -> BinaryIO:
        """Open the file for reading; anything but a regular file counts as missing."""
        with self._located() as (folder, name):
            opened = os.open(name, _READ, dir_fd=folder)
        if not stat.S_ISREG(os.fstat(opened).st_mode):
            os.close(opened)
            raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), str(self.rel))
        return os.fdopen(opened, "rb")

    def read_bytes(self) -> bytes:
        with self.open() as file:
            return file.read()

    def read_text(self) -> str:
        return self.read_bytes().decode("utf-8")

    @contextmanager
    def _writing(self) -> Generator[BinaryIO]:
        with self._located() as (folder, name):
            opened = os.open(name, _WRITE, 0o666, dir_fd=folder)
        with os.fdopen(opened, "wb") as file:
            yield file

    def write_bytes(self, data: bytes, *, durable: bool = False) -> None:
        """Replace the file's content; durable waits until the volume has it."""
        with self._writing() as file:
            file.write(data)
            if durable:
                file.flush()
                os.fsync(file.fileno())

    def write_text(self, text: str) -> None:
        self.write_bytes(text.encode("utf-8"))

    def copy_from(self, source: BinaryIO) -> None:
        """Replace the file with an open one: its content, mode and times."""
        with self._writing() as file:
            shutil.copyfileobj(source, file)
        facts = os.fstat(source.fileno())
        self.chmod(stat.S_IMODE(facts.st_mode))
        # Last, as closing a written file stamps it on JuiceFS.
        with self._located() as (folder, name):
            times = (facts.st_atime_ns, facts.st_mtime_ns)
            os.utime(name, ns=times, dir_fd=folder, follow_symlinks=False)

    def chmod(self, mode: int) -> None:
        with self._located() as (folder, name):
            opened = os.open(name, _READ, dir_fd=folder)
        try:
            os.fchmod(opened, mode)
        finally:
            os.close(opened)

    def mkdir(self) -> None:
        """Make the folder, and those above it, where they are missing."""
        self._root.mkdir(parents=True, exist_ok=True)
        with self._located(make=True) as (folder, name):
            os.close(_enter(folder, name, make=True))

    def symlink_to(self, target: str) -> None:
        with self._located(follow=False) as (folder, name):
            os.symlink(target, name, dir_fd=folder)

    def readlink(self) -> str:
        with self._located(follow=False) as (folder, name):
            return os.readlink(name, dir_fd=folder)

    def unlink(self) -> None:
        """Remove the file, or the link itself, if it is there and in the user's folder."""
        with (
            suppress(FileNotFoundError, ValueError),
            self._located(follow=False) as (folder, name),
        ):
            os.unlink(name, dir_fd=folder)

    def rmdir(self) -> None:
        with self._located(follow=False) as (folder, name):
            os.rmdir(name, dir_fd=folder)

    @contextmanager
    def scan(self) -> Generator[Iterator[os.DirEntry[str]]]:
        """List the folder while it is open; ask an entry what it is with follow_symlinks=False."""
        with self._located() as (folder, name):
            opened = os.open(name, _LIST, dir_fd=folder)
        try:
            with os.scandir(opened) as entries:
                yield entries
        finally:
            os.close(opened)

    def iterdir(self) -> list[WorkspacePath]:
        with self.scan() as entries:
            return [self / entry.name for entry in entries]

    def below(self, *, only_folders: bool = False) -> list[WorkspacePath]:
        """All that is in the folder and its folders, each after the folder it is in; a link is not entered."""
        found: list[WorkspacePath] = []
        folders: list[WorkspacePath] = [self]
        while folders:
            folder = folders.pop()
            with folder.scan() as entries:
                for entry in entries:
                    is_folder = entry.is_dir(follow_symlinks=False)
                    if is_folder:
                        folders.append(folder / entry.name)
                    if is_folder or not only_folders:
                        found.append(folder / entry.name)
        return found

    def remove_tree(self, *, ignore_errors: bool = False) -> None:
        """Remove the folder and all in it; a link to a folder is refused, like shutil.rmtree does."""
        with self._located(follow=False) as (folder, name):
            shutil.rmtree(name, ignore_errors=ignore_errors, dir_fd=folder)


def _enter(folder: int, name: str, *, make: bool) -> int:
    """Open a folder inside an open one without following a link, making it first if asked to."""
    try:
        return os.open(name, _THROUGH, dir_fd=folder)
    except FileNotFoundError:
        if not make:
            raise
    with suppress(FileExistsError):
        os.mkdir(name, dir_fd=folder)
    return os.open(name, _THROUGH, dir_fd=folder)
