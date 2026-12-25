"""Installs the pinned Google Chrome on the host itself, straight from Google.

GAIA's images are public and Chrome is not ours to pass on, so none carries it: a host
that is told to run it fetches it once at startup and refuses any other bytes.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
import platform
import subprocess
import tempfile

import httpx

from app.constants.google_chrome import (
    GOOGLE_CHROME_BINARY,
    GOOGLE_CHROME_POOL,
    GOOGLE_CHROME_SHA256,
    GOOGLE_CHROME_VERSION,
)
from app.constants.log_tags import LogTag
from shared.py.wide_events import log

_DEBIAN_ARCH = {"x86_64": "amd64", "aarch64": "arm64"}
_DOWNLOAD_TIMEOUT_SECONDS = 60.0


class GoogleChromeInstallError(RuntimeError):
    """The pinned Google Chrome could not be installed on this host."""


def install_google_chrome() -> Path:
    """Return the pinned Chrome's binary, downloading and unpacking it first unless this machine has it. Blocks."""
    installed = Path(tempfile.gettempdir()) / f"gaia-google-chrome-{GOOGLE_CHROME_VERSION}"
    binary = installed / GOOGLE_CHROME_BINARY
    if binary.is_file():
        return binary
    arch = _DEBIAN_ARCH.get(platform.machine())
    if platform.system() != "Linux" or arch is None:
        raise GoogleChromeInstallError(
            f"Google ships no Linux Chrome for {platform.system()} {platform.machine()}"
        )
    with tempfile.TemporaryDirectory(prefix="gaia-google-chrome-") as scratch:
        package = Path(scratch) / "chrome.deb"
        _download(arch, package)
        unpacked = Path(scratch) / "unpacked"
        subprocess.run(  # nosec B603 B607 -- a fixed command on a package whose hash was just checked
            ["dpkg-deb", "-x", str(package), str(unpacked)], check=True
        )
        # Moved into place whole, so a host killed midway never finds half a browser.
        unpacked.rename(installed)
    log.info(f"{LogTag.BROWSER} Google Chrome installed", version=GOOGLE_CHROME_VERSION)
    return binary


def _download(arch: str, package: Path) -> None:
    url = GOOGLE_CHROME_POOL.format(version=GOOGLE_CHROME_VERSION, arch=arch)
    digest = hashlib.sha256()
    try:
        with (
            httpx.stream("GET", url, timeout=_DOWNLOAD_TIMEOUT_SECONDS) as response,
            package.open("wb") as file,
        ):
            response.raise_for_status()
            for chunk in response.iter_bytes():
                digest.update(chunk)
                file.write(chunk)
    except httpx.HTTPError as exc:
        raise GoogleChromeInstallError(f"could not download {url}: {exc}") from exc
    if digest.hexdigest() != GOOGLE_CHROME_SHA256[arch]:
        raise GoogleChromeInstallError(f"{url} is not the Chrome this host pins: its hash differs")
