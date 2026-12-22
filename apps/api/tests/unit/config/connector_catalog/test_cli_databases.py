"""The database CLIs: what asks first, and that each CPU gets its own pinned, checksummed binary."""

import pytest

from app.config.connector_catalog.cli_databases import DATABASE_CLI_CONNECTORS
from app.models.connector_models import ConnectorSpec, parse_connector_spec
from app.models.connector_packages import CpuArch, PackageManager
from app.services.connectors.commands import plan_call

_SPECS: dict[str, ConnectorSpec] = {
    row.id: parse_connector_spec(row.spec) for row in DATABASE_CLI_CONNECTORS
}


@pytest.mark.parametrize(
    ("connector_id", "command", "asks"),
    [
        ("planetscale-cli", "database list --org acme", False),
        ("planetscale-cli", "branch schema shop main --org acme", False),
        ("planetscale-cli", "api organizations", False),
        ("planetscale-cli", "database delete shop --org acme", True),
        ("planetscale-cli", "deploy-request deploy shop 4 --org acme", True),
        ("planetscale-cli", "sql shop main --org acme", True),
        ("planetscale-cli", "api organizations/acme/databases/shop -X DELETE", True),
        ("neon-cli", "projects list", False),
        ("neon-cli", "api /projects", False),
        ("neon-cli", "projects delete cold-sea-1", True),
        ("neon-cli", "branches restore main ^parent", True),
        ("neon-cli", "api /projects --method POST", True),
        ("neon-cli", "api /projects -d {}", True),
    ],
)
def test_reading_a_database_runs_and_changing_one_asks(
    connector_id: str, command: str, asks: bool
) -> None:
    assert plan_call(_SPECS[connector_id], command.split()).is_write is asks


def test_each_cpu_downloads_its_own_pinned_pscale_binary() -> None:
    binaries = [p for p in _SPECS["planetscale-cli"].install if p.manager is PackageManager.BINARY]

    assert {p.arch for p in binaries} == {CpuArch.AMD64, CpuArch.ARM64}
    assert len({p.sha256 for p in binaries}) == len(binaries)
    for package in binaries:
        assert package.url is not None
        assert package.arch is not None
        assert package.url.endswith(f"pscale_{package.version}_linux_{package.arch.value}.tar.gz")


@pytest.mark.parametrize(
    ("connector_id", "variables"),
    [
        ("planetscale-cli", {"PLANETSCALE_SERVICE_TOKEN_ID", "PLANETSCALE_SERVICE_TOKEN"}),
        ("neon-cli", {"NEON_API_KEY"}),
    ],
)
def test_a_key_reaches_the_cli_in_the_variables_it_reads(
    connector_id: str, variables: set[str]
) -> None:
    key = _SPECS[connector_id].key

    assert key is not None
    assert {name for name, value in key.env.items() if "{" in value} == variables
