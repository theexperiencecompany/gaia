"""The file a cell attaches, as the host collects it and words it for the user."""

from __future__ import annotations

import base64
from pathlib import Path

import pytest

from app.browser_host.attaching import (
    ATTACH_TOO_LARGE,
    NAME_UNUSABLE,
    PART_UNREADABLE,
    FileParts,
    FileRefused,
    HeldFile,
    SessionFiles,
)
from app.browser_host.sandbox_wire import ATTACH_MAX_BYTES, FILE_PART_BYTES

pytestmark = pytest.mark.unit

#: The most one request to browser-harness's daemon may be, its JSON around the part included.
_HARNESS_REQUEST_BYTES = 64 * 1024


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def test_the_parts_come_out_as_the_one_file_and_the_next_file_starts_empty() -> None:
    parts = FileParts()
    parts.add(_b64(b"ab"))
    parts.add(_b64(b"c"))

    assert parts.take("/home/user/a.txt") == HeldFile("a.txt", b"abc")
    assert parts.take("a.txt").data == b""


@pytest.mark.parametrize(
    ("part", "why"),
    [
        pytest.param("not base64!", PART_UNREADABLE, id="damaged"),
        pytest.param(_b64(b"x" * ATTACH_MAX_BYTES), ATTACH_TOO_LARGE, id="past the limit"),
    ],
)
def test_a_part_that_cannot_be_kept_drops_the_whole_file(part: str, why: str) -> None:
    """Kept, the parts before it would come out as the start of the next file."""
    parts = FileParts()
    parts.add(_b64(b"old"))

    with pytest.raises(FileRefused, match=f"^{why}$"):
        parts.add(part)

    assert parts.take("a").data == b""


def test_a_file_exactly_at_the_limit_is_kept() -> None:
    assert FileParts().add(_b64(b"x" * ATTACH_MAX_BYTES)) == ATTACH_MAX_BYTES


def test_a_part_fits_the_harness_s_request() -> None:
    """A whole CV in one request was refused by browser-harness, which caps one at 64 KiB."""
    assert len(_b64(b"x" * FILE_PART_BYTES)) < _HARNESS_REQUEST_BYTES - 1024


@pytest.mark.parametrize(
    ("size", "said"),
    [
        (0, "1 KB"),
        (212_400, "212 KB"),
        (999_499, "999 KB"),
        (999_501, "1.0 MB"),
        (2_340_000, "2.3 MB"),
    ],
)
def test_a_size_is_said_as_people_know_it(size: int, said: str) -> None:
    assert HeldFile("cv.pdf", b"x" * size).summary == f'Attach "cv.pdf" ({said})'


@pytest.mark.parametrize(
    "other", [HeldFile("b.pdf", b"x"), HeldFile("a.pdf", b"y")], ids=["name", "bytes"]
)
def test_any_difference_makes_another_file(other: HeldFile) -> None:
    assert HeldFile("a.pdf", b"x").digest != other.digest
    assert HeldFile("a.pdf", b"x").digest == HeldFile("a.pdf", b"x").digest


@pytest.mark.parametrize("name", ["", "..", "/", "a\0b", "é" * 128], ids=repr)
def test_a_name_the_disk_cannot_take_is_refused(name: str) -> None:
    with pytest.raises(FileRefused, match=f"^{NAME_UNUSABLE}$"):
        FileParts().take(name)


def test_a_session_s_files_are_gone_with_it() -> None:
    files = SessionFiles()
    files.put(HeldFile("a.txt", b"1"))
    first = Path(*files.paths(["a.txt"]))
    files.put(HeldFile("a.txt", b"2"))
    second = Path(*files.paths(["a.txt", "unknown"]))
    # A page may still read the first one: Chrome opens a file only when asked for it.
    assert (first.read_bytes(), second.read_bytes()) == (b"1", b"2")

    files.drop()

    assert not first.exists() and not second.exists()
    assert files.paths(["a.txt"]) == []
    files.drop()
