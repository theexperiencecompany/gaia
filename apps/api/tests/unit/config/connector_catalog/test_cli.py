"""The catalog's CLI connectors: each binary is pinned, checksummed and shipped for both CPUs."""

import pytest

from app.config.connector_catalog.cli import CLI_CONNECTORS
from app.config.connector_catalog.row import CatalogRow
from app.models.connector_models import (
    parse_connector_spec,
)
from app.models.connector_packages import (
    CpuArch,
    PackageManager,
)

_ROWS = {row.id: row for row in CLI_CONNECTORS}


@pytest.mark.parametrize("row", CLI_CONNECTORS, ids=list(_ROWS))
def test_every_binary_ships_for_both_cloud_and_arm_self_host(row: CatalogRow) -> None:
    binaries = [
        p for p in parse_connector_spec(row.spec).install if p.manager is PackageManager.BINARY
    ]
    if not binaries:
        pytest.skip("no binary package")

    by_name: dict[str, set[CpuArch | None]] = {}
    for package in binaries:
        by_name.setdefault(package.name, set()).add(package.arch)
    assert all(arches == {CpuArch.AMD64, CpuArch.ARM64} for arches in by_name.values())


@pytest.mark.parametrize("row", CLI_CONNECTORS, ids=list(_ROWS))
def test_each_binary_downloads_its_own_pinned_version_and_cpu(row: CatalogRow) -> None:
    for package in parse_connector_spec(row.spec).install:
        if package.manager is not PackageManager.BINARY:
            continue
        assert package.url is not None
        assert package.version in package.url
        arch_names = {
            CpuArch.AMD64: ("amd64", "x86_64", "linux-x64"),
            CpuArch.ARM64: ("arm64", "aarch64"),
        }
        assert package.arch is not None
        assert any(name in package.url for name in arch_names[package.arch])


def test_the_two_cpus_of_one_binary_never_share_a_checksum() -> None:
    for row in CLI_CONNECTORS:
        sums: dict[str, list[str | None]] = {}
        for package in parse_connector_spec(row.spec).install:
            if package.manager is PackageManager.BINARY:
                sums.setdefault(package.name, []).append(package.sha256)
        for name, checksums in sums.items():
            assert len(set(checksums)) == len(checksums), f"{row.id}: {name}"
