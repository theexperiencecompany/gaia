"""Freeze every catalog npm and pip package's dependency tree, with integrity hashes.

Run: mise connectors:lock [package names ...]. For each catalog package it resolves the pinned
version's whole tree on the registry (npm install --package-lock-only; uv pip compile
--generate-hashes for the runners' Python) and writes the result next to the catalog, where
install.py reads it. Re-run it whenever a catalog pin changes; the lock test fails until you do.
"""

import argparse
import json
from pathlib import Path
import subprocess
import tempfile

from app.config.connector_catalog import CONNECTOR_CATALOG
from app.constants.connectors import CONNECTOR_NODE_VERSION
from app.models.connector_packages import (
    InstallPackage,
    PackageManager,
)
from app.services.connectors.locks import (
    NPM_PACKAGE_JSON,
    NPM_PACKAGE_LOCK,
    PIP_LOCK_PYTHON,
    PIP_REQUIREMENTS,
    lock_dir,
    pip_pin_line,
)

# Resolved with the npm the runners get from their pinned Node, so npm ci reads what it wrote.
_NPM_RESOLVE = (
    "mise",
    "exec",
    f"node@{CONNECTOR_NODE_VERSION}",
    "--",
    "npm",
    "install",
    "--package-lock-only",
    "--ignore-scripts",
    "--no-audit",
    "--no-fund",
)

# Patched versions of what a CLI pins to a vulnerable one, by npm override selector: the scan job
# reads these locks. Drop an entry once every CLI's own tree is past it, and run the CLIs
# (mise connectors:conformance) after adding one that crosses a major version.
_NPM_OVERRIDES = {
    "js-yaml@4": "^4.3.2",
    "minimatch@10": "^10.2.3",
    "path-to-regexp@6": "^6.3.0",
    "path-to-regexp@8": "^8.4.0",
    "smol-toml@1": "^1.7.1",
    "tar@7": "^8.0.2",
    "undici@5": "^6.29.1",
    "ws@8": "^8.23.0",
}
# The locks install with --no-deps, so a CLI's own cap on one of these does not refuse it.
_PIP_OVERRIDES = ("docutils>=0.23.1",)


def _npm_lock_files(package: InstallPackage, work: Path) -> dict[str, str]:
    manifest = {
        "name": "gaia-connector-lock",
        "version": "0.0.0",
        "private": True,
        "dependencies": {package.name: package.version},
        "overrides": _NPM_OVERRIDES,
    }
    (work / NPM_PACKAGE_JSON).write_text(json.dumps(manifest, indent=2) + "\n")
    subprocess.run(_NPM_RESOLVE, cwd=work, check=True)
    return {
        NPM_PACKAGE_JSON: (work / NPM_PACKAGE_JSON).read_text(),
        NPM_PACKAGE_LOCK: (work / NPM_PACKAGE_LOCK).read_text(),
    }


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
    resolve = _npm_lock_files if package.manager is PackageManager.NPM else _pip_lock_files
    with tempfile.TemporaryDirectory() as work:
        files = resolve(package, Path(work))
    directory = lock_dir(package)
    directory.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        (directory / name).write_text(text)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("names", nargs="*", help="catalog package names; none locks them all")
    args = parser.parse_args()
    names = {name for name in args.names if name}
    lockable = (PackageManager.NPM, PackageManager.PIP)
    packages = [
        p for i in CONNECTOR_CATALOG if i.connector_config for p in i.connector_config.install
    ]
    for package in packages:
        if package.manager in lockable and (not names or package.name in names):
            print(f"  {package.manager.value} {package.name}=={package.version}")
            lock_package(package)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
