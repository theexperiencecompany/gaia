"""Every catalog npm and pip package installs from a checked-in, integrity-hashed lock that matches its pin."""

import json
import subprocess

import pytest

from app.config.connector_catalog import CONNECTOR_CATALOG
from app.models.connector_packages import (
    InstallPackage,
    PackageManager,
)
from app.services.connectors.install import install_script
from app.services.connectors.locks import lock_dir, npm_lock, pip_lock, pip_pin_line

_LOCKED = (PackageManager.NPM, PackageManager.PIP)
_CATALOG_PACKAGES = [
    package
    for entry in CONNECTOR_CATALOG
    if entry.connector_config
    for package in entry.connector_config.install
    if package.manager in _LOCKED
]
_NPM_PACKAGES = [p for p in _CATALOG_PACKAGES if p.manager is PackageManager.NPM]
_PIP_PACKAGES = [p for p in _CATALOG_PACKAGES if p.manager is PackageManager.PIP]
_IDS = [f"{p.manager.value}-{p.name}" for p in _CATALOG_PACKAGES]


def _stale(package: InstallPackage) -> InstallPackage:
    return package.model_copy(update={"version": "0.0.1"})


def test_the_catalog_has_npm_and_pip_packages_to_lock() -> None:
    assert {p.manager for p in _CATALOG_PACKAGES} == set(_LOCKED)


@pytest.mark.parametrize("package", _CATALOG_PACKAGES, ids=_IDS)
def test_a_catalog_package_has_a_lock_for_exactly_its_pin(package: InstallPackage) -> None:
    lock = npm_lock(package) if package.manager is PackageManager.NPM else pip_lock(package)

    assert lock is not None, (
        f"run mise connectors:lock: no lock for {package.name}=={package.version}"
    )


@pytest.mark.parametrize("package", _CATALOG_PACKAGES, ids=_IDS)
def test_a_lock_for_another_version_is_not_used(package: InstallPackage) -> None:
    stale = _stale(package)

    assert (npm_lock(stale) if package.manager is PackageManager.NPM else pip_lock(stale)) is None


@pytest.mark.parametrize("package", _NPM_PACKAGES, ids=lambda p: p.name)
def test_an_npm_lock_pins_the_package_and_hashes_everything_it_installs(
    package: InstallPackage,
) -> None:
    directory = lock_dir(package)
    manifest = json.loads((directory / "package.json").read_text())
    entries = json.loads((directory / "package-lock.json").read_text())["packages"]

    assert manifest["dependencies"] == {package.name: package.version}
    # A bundled dependency ships inside its parent's tarball, which the parent's hash covers.
    unhashed = [
        path
        for path, entry in entries.items()
        if path and not entry.get("inBundle") and "integrity" not in entry
    ]
    assert unhashed == []


@pytest.mark.parametrize("package", _PIP_PACKAGES, ids=lambda p: p.name)
def test_a_pip_lock_hashes_every_requirement(package: InstallPackage) -> None:
    requirements = pip_lock(package)

    assert requirements is not None
    pins = [line for line in requirements.splitlines() if line and not line.startswith((" ", "#"))]
    assert any(pin.startswith(pip_pin_line(package)) for pin in pins)
    assert requirements.count("--hash=sha256:") >= len(pins)
    assert all(line.endswith("\\") for line in pins)


@pytest.mark.parametrize("package", _CATALOG_PACKAGES, ids=_IDS)
def test_a_catalog_package_installs_from_its_lock(package: InstallPackage) -> None:
    script = install_script([package])

    if package.manager is PackageManager.NPM:
        assert "npm ci --prefix" in script
        assert "npm install -g" not in script
    else:
        assert "--require-hashes --no-deps" in script


@pytest.mark.parametrize("package", _CATALOG_PACKAGES, ids=_IDS)
def test_a_drafted_package_with_no_lock_installs_by_its_version_alone(
    package: InstallPackage,
) -> None:
    script = install_script([_stale(package)])

    assert "npm ci" not in script
    assert "--require-hashes" not in script
    assert f"{package.name}{'@' if package.manager is PackageManager.NPM else '=='}0.0.1" in script


def test_the_whole_catalog_install_script_is_valid_bash() -> None:
    script = install_script(
        [p for e in CONNECTOR_CATALOG if e.connector_config for p in e.connector_config.install]
    )

    subprocess.run(["bash", "-n"], input=script.encode(), check=True)
