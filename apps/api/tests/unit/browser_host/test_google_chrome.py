"""A host told to run Google Chrome installs exactly the pinned one, once, or does not start."""

from __future__ import annotations

from collections.abc import Callable
import hashlib
from pathlib import Path
import platform
import shutil
import subprocess
import tempfile

import httpx
import pytest

from app.browser_host import engine as engine_mod, google_chrome
from app.browser_host.engine import ChromiumBinary
from app.browser_host.google_chrome import GoogleChromeInstallError, install_google_chrome
from app.config.browser_host_settings import browser_host_settings
from app.constants.google_chrome import GOOGLE_CHROME_BINARY, GOOGLE_CHROME_VERSION

pytestmark = pytest.mark.unit

_needs_dpkg = pytest.mark.skipif(shutil.which("dpkg-deb") is None, reason="dpkg-deb is Debian's")


class _Google:
    """Google's download server: answers with a package, counting how often it is asked."""

    def __init__(self) -> None:
        self.package = b"not a package"
        self.status = 200
        self.asked: list[str] = []

    def answer(self, request: httpx.Request) -> httpx.Response:
        self.asked.append(str(request.url))
        return httpx.Response(self.status, content=self.package)


@pytest.fixture
def google(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _Google:
    server = _Google()
    client = httpx.Client(transport=httpx.MockTransport(server.answer))
    monkeypatch.setattr(google_chrome.httpx, "stream", client.stream)
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    monkeypatch.setattr(platform, "system", lambda: "Linux")
    monkeypatch.setattr(platform, "machine", lambda: "x86_64")
    return server


@pytest.fixture
def pinned(google: _Google, monkeypatch: pytest.MonkeyPatch) -> Callable[[bytes], None]:
    def pin(package: bytes) -> None:
        digest = hashlib.sha256(package).hexdigest()
        monkeypatch.setitem(google_chrome.GOOGLE_CHROME_SHA256, "amd64", digest)

    return pin


def _package(root: Path) -> bytes:
    source = root / "source"
    binary = source / GOOGLE_CHROME_BINARY
    binary.parent.mkdir(parents=True)
    binary.write_text("#!/bin/sh\necho chrome\n")
    binary.chmod(0o755)
    control = source / "DEBIAN/control"
    control.parent.mkdir()
    control.write_text(
        "Package: chrome\nVersion: 1\nArchitecture: all\nMaintainer: t <t@t.test>\nDescription: t\n"
    )
    subprocess.run(["dpkg-deb", "-b", str(source), str(root / "c.deb")], check=True)
    return (root / "c.deb").read_bytes()


@_needs_dpkg
def test_the_pinned_chrome_is_downloaded_once_and_runs(
    google: _Google, pinned: Callable[[bytes], None], tmp_path_factory: pytest.TempPathFactory
) -> None:
    google.package = _package(tmp_path_factory.mktemp("deb"))
    pinned(google.package)

    binary = install_google_chrome()

    assert subprocess.run([str(binary)], check=True, capture_output=True).stdout == b"chrome\n"
    assert install_google_chrome() == binary
    [url] = google.asked
    assert url.startswith("https://dl.google.com/")
    assert url.endswith(f"_{GOOGLE_CHROME_VERSION}-1_amd64.deb")


def test_any_other_bytes_are_refused_and_nothing_is_left_behind(
    google: _Google, tmp_path: Path
) -> None:
    with pytest.raises(GoogleChromeInstallError, match="hash differs"):
        install_google_chrome()

    assert list(tmp_path.iterdir()) == []


def test_a_download_google_refuses_says_which(google: _Google) -> None:
    google.status = 404

    with pytest.raises(GoogleChromeInstallError, match=r"could not download https://dl\.google"):
        install_google_chrome()


def test_a_machine_google_ships_nothing_for_is_told_so_without_a_download(
    google: _Google, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(platform, "machine", lambda: "riscv64")

    with pytest.raises(GoogleChromeInstallError, match="riscv64"):
        install_google_chrome()
    assert google.asked == []


def test_a_host_told_to_run_google_chrome_launches_it_as_a_desktop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(browser_host_settings, "BROWSER_HOST_GOOGLE_CHROME", True)
    monkeypatch.setattr(engine_mod, "install_google_chrome", lambda: Path("/installed/chrome"))

    assert engine_mod.resolve_chromium_binary() == ChromiumBinary(
        path="/installed/chrome", fortress=False, desktop=True
    )
