"""Every catalog pip package installs from a checked-in, integrity-hashed lock that matches its pin."""

import subprocess

import pytest

from app.config.connector_catalog import CONNECTOR_CATALOG
from app.models.connector_packages import (
    InstallPackage,
    PackageManager,
)
from app.services.connectors.install import install_script
from app.services.connectors.locks import pip_lock, pip_pin_line

_CATALOG_PACKAGES = [
    package
    for entry in CONNECTOR_CATALOG
    if entry.connector_config
    for package in entry.connector_config.install
    if package.manager is PackageManager.PIP
]
_IDS = [p.name for p in _CATALOG_PACKAGES]


def _stale(package: InstallPackage) -> InstallPackage:
    return package.model_copy(update={"version": "0.0.1"})


@pytest.mark.parametrize("package", _CATALOG_PACKAGES, ids=_IDS)
def test_a_catalog_package_has_a_lock_for_exactly_its_pin(package: InstallPackage) -> None:
    assert pip_lock(package) is not None, (
        f"run mise connectors:lock: no lock for {package.name}=={package.version}"
    )


@pytest.mark.parametrize("package", _CATALOG_PACKAGES, ids=_IDS)
def test_a_lock_for_another_version_is_not_used(package: InstallPackage) -> None:
    assert pip_lock(_stale(package)) is None


@pytest.mark.parametrize("package", _CATALOG_PACKAGES, ids=_IDS)
def test_a_pip_lock_hashes_every_requirement(package: InstallPackage) -> None:
    requirements = pip_lock(package)

    assert requirements is not None
    pins = [line for line in requirements.splitlines() if line and not line.startswith((" ", "#"))]
    assert any(pin.startswith(pip_pin_line(package)) for pin in pins)
    assert requirements.count("--hash=sha256:") >= len(pins)
    assert all(line.endswith("\\") for line in pins)


@pytest.mark.parametrize("package", _CATALOG_PACKAGES, ids=_IDS)
def test_a_catalog_package_installs_from_its_lock(package: InstallPackage) -> None:
    assert "--require-hashes --no-deps" in install_script([package])


@pytest.mark.parametrize("package", _CATALOG_PACKAGES, ids=_IDS)
def test_a_drafted_package_with_no_lock_installs_by_its_version_alone(
    package: InstallPackage,
) -> None:
    script = install_script([_stale(package)])

    assert "--require-hashes" not in script
    assert f"{package.name}==0.0.1" in script


def test_the_whole_catalog_install_script_is_valid_bash() -> None:
    script = install_script(
        [p for e in CONNECTOR_CATALOG if e.connector_config for p in e.connector_config.install]
    )

    subprocess.run(["bash", "-n"], input=script.encode(), check=True)
