"""The checked-in dependency locks of the catalog's pip packages.

A catalog package's pin names only its top-level version; its transitive dependencies are
frozen here, each with an integrity hash, by mise connectors:lock. A package with no lock
for its exact version (a connector the agent drafted) installs by its version alone.
"""

from functools import cache
from pathlib import Path
import re

from app.models.connector_packages import (
    InstallPackage,
    PackageManager,
)

CONNECTOR_LOCK_DIR = Path(__file__).resolve().parents[2] / "config" / "connector_catalog" / "locks"
PIP_REQUIREMENTS = "requirements.txt"
# The Python the pip locks resolve for: the local sandbox image's, and E2B's base image's.
PIP_LOCK_PYTHON = "3.12"

_PIP_NAME_RUNS = re.compile(r"[-_.]+")


def lock_dir(package: InstallPackage) -> Path:
    """Return the directory a package's lock files live in."""
    return CONNECTOR_LOCK_DIR / package.manager.value / package.name.replace("/", "__")


def pip_pin_line(package: InstallPackage) -> str:
    """Return the requirements line that starts a package's hashed pin, as uv writes it."""
    return f"{_PIP_NAME_RUNS.sub('-', package.name).lower()}=={package.version}"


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
