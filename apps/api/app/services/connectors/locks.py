"""The checked-in dependency locks of the catalog's npm and pip packages.

A catalog package's pin names only its top-level version; its transitive dependencies are
frozen here, each with an integrity hash, by mise connectors:lock. A package with no lock
for its exact version (a connector the agent drafted) installs by its version alone.
"""

from dataclasses import dataclass
from functools import cache
from pathlib import Path
import posixpath
import re

from pydantic import BaseModel

from app.models.connector_packages import (
    InstallPackage,
    PackageManager,
)

CONNECTOR_LOCK_DIR = Path(__file__).resolve().parents[2] / "config" / "connector_catalog" / "locks"
NPM_PACKAGE_JSON = "package.json"
NPM_PACKAGE_LOCK = "package-lock.json"
PIP_REQUIREMENTS = "requirements.txt"
# The Python the pip locks resolve for: the local sandbox image's, and E2B's base image's.
PIP_LOCK_PYTHON = "3.12"

_PIP_NAME_RUNS = re.compile(r"[-_.]+")


class _LockEntry(BaseModel):
    version: str = ""
    bin: str | dict[str, str] = {}


class _NpmLockfile(BaseModel):
    packages: dict[str, _LockEntry]


@dataclass(frozen=True)
class NpmLock:
    """A locked npm package: the files npm ci installs from, and the executables it provides."""

    package_json: str
    package_lock: str
    bins: dict[str, str]


def lock_dir(package: InstallPackage) -> Path:
    """Return the directory a package's lock files live in."""
    return CONNECTOR_LOCK_DIR / package.manager.value / package.name.replace("/", "__")


def pip_pin_line(package: InstallPackage) -> str:
    """Return the requirements line that starts a package's hashed pin, as uv writes it."""
    return f"{_PIP_NAME_RUNS.sub('-', package.name).lower()}=={package.version}"


def npm_lock_entry(package: InstallPackage, package_lock: str) -> _LockEntry:
    """Return the lock's own entry for the package: its version and executables."""
    return _NpmLockfile.model_validate_json(package_lock).packages[f"node_modules/{package.name}"]


def _npm_bins(package: InstallPackage, entry: _LockEntry) -> dict[str, str]:
    if isinstance(entry.bin, str):
        return {posixpath.basename(package.name): entry.bin}
    return entry.bin


def npm_lock(package: InstallPackage) -> NpmLock | None:
    """Return the lock for exactly this npm package and version, or None when it has none."""
    return _npm_lock(package.name, package.version)


@cache
def _npm_lock(name: str, version: str) -> NpmLock | None:
    package = InstallPackage(manager=PackageManager.NPM, name=name, version=version)
    directory = lock_dir(package)
    lock_file = directory / NPM_PACKAGE_LOCK
    if not lock_file.exists():
        return None
    package_lock = lock_file.read_text()
    entry = npm_lock_entry(package, package_lock)
    if entry.version != package.version:
        return None
    return NpmLock(
        package_json=(directory / NPM_PACKAGE_JSON).read_text(),
        package_lock=package_lock,
        bins=_npm_bins(package, entry),
    )


def pip_lock(package: InstallPackage) -> str | None:
    """Return the hashed requirements for exactly this pip package and version, or None."""
    return _pip_lock(package.name, package.version)


@cache
def _pip_lock(name: str, version: str) -> str | None:
    package = InstallPackage(manager=PackageManager.PIP, name=name, version=version)
    requirements = lock_dir(package) / PIP_REQUIREMENTS
    if not requirements.exists():
        return None
    text = requirements.read_text()
    if not any(line.startswith(pip_pin_line(package)) for line in text.splitlines()):
        return None
    return text
