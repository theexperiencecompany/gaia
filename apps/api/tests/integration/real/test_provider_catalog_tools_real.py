"""The provider catalog stores each toolkit's tools under its integration id, on real Postgres.

Cal.com's Composio toolkit is CAL while its integration id is calcom. Keying the stored
tools by the toolkit wrote integration_id "cal", which has no integrations row; the
deferred foreign key then rolled back the whole batch, so no platform integration had
stored tools. Only Composio and the vector indexing are stand-ins.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.agents.tools.core.registry import ToolRegistry
from app.config.oauth_config import get_integration_by_id
from app.db.repositories.integrations import integration_repository
from app.models.oauth_models import OAuthIntegration

pytestmark = pytest.mark.service


def _integration(integration_id: str) -> OAuthIntegration:
    integration = get_integration_by_id(integration_id)
    assert integration is not None
    return integration


async def test_catalog_tools_are_stored_under_the_integration_id_not_the_toolkit() -> None:
    calcom, gmail = _integration("calcom"), _integration("gmail")
    await integration_repository.register_platform([calcom, gmail])
    composio = MagicMock()
    composio.get_raw_tools_metadata = AsyncMock(
        side_effect=lambda tool_kit, specific_tools: [
            SimpleNamespace(slug=f"{tool_kit}_LIST", description=f"List {tool_kit}")
        ]
    )

    with (
        patch("app.agents.tools.core.registry.get_composio_service", return_value=composio),
        patch("app.db.vector.tool_catalog.index_tools_to_store", AsyncMock()),
    ):
        await ToolRegistry().populate_provider_catalog(only=[calcom, gmail])

    assert [tool.name for tool in await integration_repository.get_tools("calcom")] == ["CAL_LIST"]
    assert [tool.name for tool in await integration_repository.get_tools("gmail")] == ["GMAIL_LIST"]
