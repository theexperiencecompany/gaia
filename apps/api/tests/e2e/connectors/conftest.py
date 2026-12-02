"""The connector journeys' world: real Mongo, Redis and Postgres, the real docker runner, the provider simulator.

Run: mise connectors:e2e [connector ids]. Opt-in (marker connector_e2e): the first call of each
connector builds its runner image, which downloads its CLI or SDK.
"""

from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from bson import ObjectId
from motor.motor_asyncio import AsyncIOMotorDatabase
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.e2e.connectors.cases import CASES, DRAFTS
from tests.e2e.connectors.provider_sim import ProviderSim, running_sim
from tests.integration.real.db_fixtures import pg_engine
from tests.integration.real.ledger_fixtures import edges

from app.config.settings import settings
from app.services.connectors.docker_runner import DockerConnectorRunner
from app.services.connectors.install import install_hosts
from app.services.connectors.runner import RunOutcome, RunRequest
from app.services.connectors.service import load_connector

__all__ = ["edges", "pg_engine"]

_TIER = Path(__file__).parent


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Mark this tier by path so the default run deselects it."""
    for item in items:
        if _TIER in Path(str(item.fspath)).parents:
            item.add_marker(pytest.mark.connector_e2e)


@pytest.fixture(scope="session")
def sim() -> Iterator[ProviderSim]:
    """One simulator for the whole run; call containers trust its CA while it lives."""
    with running_sim() as running, pytest.MonkeyPatch.context() as patched:
        patched.setattr(settings, "CONNECTOR_SIM_CA_PATH", running.ca_path)
        yield running


async def _build_image(user_id: str, connector_id: str) -> None:
    """Build the connector's runner image before the simulator takes the provider names."""
    _, spec = await load_connector(user_id, connector_id)
    request = RunRequest(
        install=tuple(spec.install),
        install_hosts=install_hosts(spec.install),
        call_hosts=(),
        argv=("true",),
        timeout_seconds=60,
    )
    result = await DockerConnectorRunner().run(request)
    assert result.outcome is RunOutcome.OK, f"image build for {connector_id}: {result.stderr}"


# A documentation address (TEST-NET-3 is not global, so one beside it): what the simulated
# names "resolve" to for the API's own check. Only inside docker do they resolve at all.
SIM_PUBLIC_ADDRESS = "203.0.114.7"


@pytest.fixture
def sim_dns() -> Iterator[dict[str, list[str]]]:
    """Answer the API's DNS check of a user's own host; a test re-points a name by editing the map."""
    overrides: dict[str, list[str]] = {}

    def resolve(host: str, port: int) -> list[str]:
        return overrides.get(host, [SIM_PUBLIC_ADDRESS])

    with patch("app.utils.url_safety._resolve", resolve):
        yield overrides


@pytest.fixture
async def journey_sim(
    sim: ProviderSim,
    request: pytest.FixtureRequest,
    user_id: str,
    seeded_draft: None,
    sim_dns: dict[str, list[str]],
) -> AsyncIterator[ProviderSim]:
    params = request.node.callspec.params if hasattr(request.node, "callspec") else {}
    await _build_image(user_id, params.get("connector_id") or request.module.CONNECTOR_ID)
    sim.forget()
    with sim.impersonating():
        yield sim


@pytest.fixture
async def seeded_draft(
    request: pytest.FixtureRequest, mongo_db: AsyncIOMotorDatabase, user_id: str
) -> AsyncIterator[None]:
    """Put the user's drafted connector in the database for the journey, and take it out after."""
    params = request.node.callspec.params if hasattr(request.node, "callspec") else {}
    case = CASES.get(params.get("connector_id", ""))
    if case is None or case.draft is None:
        yield
        return
    integration_id = DRAFTS[case.draft]["integration_id"]
    await mongo_db["integrations"].delete_many({"integration_id": integration_id})
    await mongo_db["integrations"].insert_one({**DRAFTS[case.draft], "created_by": user_id})
    yield
    await mongo_db["integrations"].delete_many({"created_by": user_id})


@pytest.fixture
async def user_id(pg_engine: AsyncEngine) -> AsyncIterator[str]:
    uid = str(ObjectId())
    yield uid
    async with pg_engine.begin() as conn:
        await conn.execute(text("DELETE FROM mcp_credentials WHERE user_id = :u"), {"u": uid})


@pytest.fixture
def docker_runner() -> Iterator[DockerConnectorRunner]:
    """Pick the real runner in the one place a call chooses its runner."""
    runner = DockerConnectorRunner()
    chosen = AsyncMock(return_value=runner)
    with (
        patch("app.services.connectors.service.get_connector_runner", chosen),
        patch("app.services.connectors.cli_login.get_connector_runner", chosen),
    ):
        yield runner


@pytest.fixture
def delivery_edges() -> Iterator[None]:
    """Record what leaves the process (the live push, analytics) instead of sending it."""
    with (
        patch("app.services.connectors.connect.publish_connected", AsyncMock()),
        patch("app.services.connectors.connect.capture", MagicMock()),
        patch("app.agents.tools.connector_tools.capture", MagicMock()),
    ):
        yield
