"""The connector journeys' world: real Redis and Postgres, the real docker runner, the provider simulator.

Run: mise connectors:e2e [connector ids]. Opt-in (marker connector_e2e): the first call of each
connector builds its runner image, which downloads its CLI or SDK.
"""

from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.e2e.connectors.cases import CASES, DRAFTS
from tests.e2e.connectors.provider_sim import ProviderSim, build_runner_image, running_sim
from tests.integration.real.db_fixtures import make_user, pg_engine
from tests.integration.real.ledger_fixtures import edges

from app.config.settings import settings
from app.constants.chat import ConversationSource
from app.db.repositories.conversations import conversation_repository
from app.db.tables.integrations import IntegrationRow
from app.models.conversation_models import ConversationDocument
from app.models.integration_models import Integration
from app.services.connectors.docker_runner import DockerConnectorRunner
from app.services.connectors.service import load_connector
from app.services.integrations.custom_crud import insert_custom_integration

__all__ = ["edges", "make_user", "pg_engine"]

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
        patched.setattr(settings, "CONNECTOR_SIM_ADDRESS", running.address)
        yield running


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
    _, spec = await load_connector(
        user_id, params.get("connector_id") or request.module.CONNECTOR_ID
    )
    await build_runner_image(spec)
    sim.forget()
    with sim.impersonating():
        yield sim


@pytest.fixture
async def seeded_draft(
    request: pytest.FixtureRequest, user_id: str, pg_engine: AsyncEngine
) -> None:
    """Put the user's drafted connector in the database for the journey.

    A connector outlives its deleted author, so an earlier journey's copy is taken out first.
    """
    params = request.node.callspec.params if hasattr(request.node, "callspec") else {}
    case = CASES.get(params.get("connector_id", ""))
    if case is not None and case.draft is not None:
        async with pg_engine.begin() as connection:
            await connection.execute(
                delete(IntegrationRow).where(IntegrationRow.integration_id == case.connector_id)
            )
        await insert_custom_integration(
            user_id, Integration.model_validate({**DRAFTS[case.draft], "created_by": user_id})
        )


@pytest.fixture
async def user_id(pg_engine: AsyncEngine, make_user: Callable[[], Awaitable[str]]) -> str:
    """Seed a real users row; the connector, its link and its credential cascade away with it."""
    return await make_user()


@pytest.fixture
async def conversation_id(user_id: str) -> str:
    """Seed the conversation an approval belongs to; it cascades away with its user."""
    conv_id = f"conv_{user_id}"
    await conversation_repository.create(
        ConversationDocument(
            user_id=user_id, conversation_id=conv_id, source=ConversationSource.WEB
        )
    )
    return conv_id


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
