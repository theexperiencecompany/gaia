"""A session's downloads: which are its own, what it may hold, and how the sandbox reads one."""

from __future__ import annotations

import base64
from collections.abc import Iterator
from pathlib import Path
from typing import cast

import pytest

from app.browser_host import downloads as downloads_module
from app.browser_host.cdp_mux import CdpFrame, CdpMux
from app.browser_host.cdp_policy import DOWNLOAD_BEGINS, DOWNLOAD_PROGRESS
from app.browser_host.downloads import (
    DOWNLOAD_MAX_BYTES,
    DOWNLOADS_PER_SESSION,
    SessionDownloads,
)
from app.browser_host.sandbox_wire import DownloadState
from tests._harness.waits import quiet
from tests.unit.browser_host.conftest import FakeMux

pytestmark = pytest.mark.unit


class _Chrome:
    """Chrome downloading for one session, and telling every connection of it."""

    def __init__(self) -> None:
        self.mux = FakeMux()
        self.downloads = SessionDownloads(cast(CdpMux, self.mux), "ctx-1")

    async def folder(self) -> Path:
        await self.downloads.allow()
        (allowed,) = self.mux.params_for("Browser.setDownloadBehavior")
        assert allowed is not None
        assert allowed == {
            "behavior": "allowAndName",
            "browserContextId": "ctx-1",
            "downloadPath": allowed["downloadPath"],
            "eventsEnabled": True,
        }
        return Path(allowed["downloadPath"])

    def says(self, method: str, **params: object) -> None:
        frame: CdpFrame = {"method": method, "params": params}
        self.mux.emit(frame)

    def begins(self, guid: str, name: str = "invoice.pdf") -> None:
        self.says(DOWNLOAD_BEGINS, guid=guid, suggestedFilename=name, url="https://a.test/x")

    def moves(self, guid: str, state: str = "completed", total: int = 0, received: int = 0) -> None:
        self.says(
            DOWNLOAD_PROGRESS, guid=guid, state=state, totalBytes=total, receivedBytes=received
        )


@pytest.fixture
def chrome() -> Iterator[_Chrome]:
    chrome = _Chrome()
    yield chrome
    chrome.downloads.drop()


async def test_a_finished_download_is_listed_by_the_site_s_name_and_read_in_parts(
    chrome: _Chrome, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(downloads_module, "DOWNLOAD_PART_BYTES", 4)
    folder = await chrome.folder()
    chrome.begins("g1")
    (folder / "g1").write_bytes(b"invoice")
    chrome.moves("g1")

    assert chrome.downloads.listed() == [
        {"id": "g1", "name": "invoice.pdf", "size": 7, "state": DownloadState.COMPLETED}
    ]
    parts = [base64.b64decode(chrome.downloads.part("g1", offset)) for offset in (0, 4, 8)]
    assert parts == [b"invo", b"ice", b""]


async def test_another_user_s_download_is_never_listed_read_or_stopped(chrome: _Chrome) -> None:
    """Chrome tells every connection of a browser about every session's downloads."""
    await chrome.folder()
    chrome.begins("theirs", name="salary.pdf")
    chrome.moves("theirs", total=DOWNLOAD_MAX_BYTES + 1)
    await quiet()

    assert chrome.downloads.listed() == []
    assert chrome.mux.params_for("Browser.cancelDownload") == []
    with pytest.raises(KeyError, match="theirs"):
        chrome.downloads.part("theirs", 0)


@pytest.mark.parametrize("size", [{"total": 1}, {"received": 1}], ids=["announced", "received"])
async def test_a_download_past_the_limit_is_stopped_and_says_why(
    chrome: _Chrome, size: dict[str, int]
) -> None:
    folder = await chrome.folder()
    chrome.begins("g1")
    (folder / "g1.crdownload").write_bytes(b"")
    chrome.moves("g1", "inProgress", **dict.fromkeys(size, DOWNLOAD_MAX_BYTES))
    assert chrome.downloads.listed()[0]["state"] is DownloadState.RUNNING

    chrome.moves("g1", "inProgress", **dict.fromkeys(size, DOWNLOAD_MAX_BYTES + 1))
    chrome.moves("g1", "canceled")
    await quiet()

    assert chrome.mux.params_for("Browser.cancelDownload") == [
        {"guid": "g1", "browserContextId": "ctx-1"}
    ]
    assert chrome.downloads.listed() == [
        {"id": "g1", "name": "invoice.pdf", "size": 0, "state": DownloadState.TOO_LARGE}
    ]


async def test_a_page_cannot_fill_the_disk_with_many_files(chrome: _Chrome) -> None:
    folder = await chrome.folder()
    for number in range(DOWNLOADS_PER_SESSION + 1):
        chrome.begins(f"g{number}x")
        (folder / f"g{number}x").write_bytes(b"x")
        chrome.moves(f"g{number}x")
    await quiet()

    states = [saved["state"] for saved in chrome.downloads.listed()]
    assert states == [DownloadState.COMPLETED] * DOWNLOADS_PER_SESSION + [DownloadState.TOO_MANY]


@pytest.mark.parametrize("state", ["inProgress", "canceled"])
async def test_an_unfinished_download_is_not_read(chrome: _Chrome, state: str) -> None:
    folder = await chrome.folder()
    chrome.begins("g1")
    (folder / "g1").write_bytes(b"half")
    chrome.moves("g1", state)

    with pytest.raises(KeyError):
        chrome.downloads.part("g1", 0)


@pytest.mark.parametrize(
    ("given", "name"), [("../../etc/passwd", "passwd"), ("", "download"), ("a b.csv", "a b.csv")]
)
async def test_a_site_s_name_never_names_a_folder(chrome: _Chrome, given: str, name: str) -> None:
    folder = await chrome.folder()
    chrome.begins("g1", name=given)
    (folder / "g1").write_bytes(b"x")
    chrome.moves("g1")

    assert chrome.downloads.listed()[0]["name"] == name


async def test_the_files_are_deleted_and_nothing_more_is_noted_once_the_session_ends(
    chrome: _Chrome,
) -> None:
    folder = await chrome.folder()
    # What a killed host leaves behind says whose it is.
    assert folder.name.startswith("gaia-downloads-")

    chrome.downloads.drop()
    chrome.begins("g1")

    assert not folder.exists()
    assert chrome.mux.sinks == []
