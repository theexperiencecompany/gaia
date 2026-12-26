"""Freeze every catalog pip package's dependency tree, with integrity hashes.

Run: mise connectors:lock [package names ...]. For each catalog package it resolves the pinned
version's whole tree on the registry (uv pip compile --generate-hashes for the runners'
Python) and writes the result next to the catalog, where install.py reads it. Re-run it whenever a catalog pin changes; the lock test fails until you do.
"""

import argparse
from pathlib import Path
import subprocess
import tempfile

from app.config.connector_catalog import CONNECTOR_CATALOG
from app.models.connector_packages import (
    InstallPackage,
    PackageManager,
)
from app.services.connectors.locks import (
    PIP_LOCK_PYTHON,
    PIP_REQUIREMENTS,
    lock_dir,
    pip_pin_line,
)

# The locks install with --no-deps, so a CLI's own cap on one of these does not refuse it.
_PIP_OVERRIDES = ("docutils>=0.23.1",)


def _pip_lock_files(package: InstallPackage, work: Path) -> dict[str, str]:
    requirements_in = work / "requirements.in"
    requirements_in.write_text(pip_pin_line(package) + "\n")
    overrides = work / "overrides.txt"
    overrides.write_text("\n".join(_PIP_OVERRIDES) + "\n")
    compiled = subprocess.run(
        (
            "uv",
            "pip",
            "compile",
            str(requirements_in),
            "--override",
            str(overrides),
            "--generate-hashes",
            "--universal",
            "--python-version",
            PIP_LOCK_PYTHON,
            "--no-header",
            "--no-annotate",
            "--quiet",
            "--no-config",
        ),
        check=True,
        capture_output=True,
        text=True,
    )
    return {PIP_REQUIREMENTS: compiled.stdout}


def lock_package(package: InstallPackage) -> None:
    """Resolve one catalog package and replace its lock files."""
    with tempfile.TemporaryDirectory() as work:
        files = _pip_lock_files(package, Path(work))
    directory = lock_dir(package)
    directory.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        (directory / name).write_text(text)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("names", nargs="*", help="catalog package names; none locks them all")
    args = parser.parse_args()
    names = {name for name in args.names if name}
    packages = [
        p for i in CONNECTOR_CATALOG if i.connector_config for p in i.connector_config.install
    ]
    for package in packages:
        if package.manager is PackageManager.PIP and (not names or package.name in names):
            print(f"  {package.name}=={package.version}")
            lock_package(package)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
