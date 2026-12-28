"""The MCP catalog: every row is a safe, distinct integration, and none costs anything before it is connected."""

from collections import Counter
from urllib.parse import urlsplit

import pytest

from app.agents.core.subagents.registry import get_subagent_by_id
from app.config.mcp_catalog import MCP_CATALOG_IDS
from app.config.oauth_config import OAUTH_INTEGRATIONS, get_integration_by_id
from app.constants.integrations import MANAGED_BY_MCP
from app.db.vector.tool_catalog import _subagent_pointer_docs
from app.models.oauth_models import OAuthIntegration

MCP_CATALOG = [i for i in OAUTH_INTEGRATIONS if i.id in MCP_CATALOG_IDS]
_IDS = [integration.id for integration in MCP_CATALOG]
# What a marketplace card fits without wrapping twice.
_DESCRIPTION_MAX_CHARS = 90


@pytest.mark.parametrize("integration", MCP_CATALOG, ids=_IDS)
def test_a_server_is_an_integration_the_user_signs_in_to(integration: OAuthIntegration) -> None:
    assert integration.managed_by == MANAGED_BY_MCP
    assert integration.mcp_config is not None
    assert integration.mcp_config.requires_auth
    assert urlsplit(integration.mcp_config.server_url).scheme == "https"
    assert len(integration.description) <= _DESCRIPTION_MAX_CHARS
    assert get_integration_by_id(integration.id) is integration
    assert get_subagent_by_id(integration.id) is not None


def test_no_server_shares_an_id_with_another_integration_or_a_composio_toolkit() -> None:
    assert [i for i, n in Counter(i.id for i in OAUTH_INTEGRATIONS).items() if n > 1] == []
    # No Composio slug has a hyphen, so a row can never take over a toolkit's connections.
    assert [i for i in _IDS if not i.endswith("-mcp")] == []


def test_a_server_is_not_listed_where_gaia_already_has_that_app_in_one_click() -> None:
    one_click = {i.name for i in OAUTH_INTEGRATIONS if i.managed_by in ("composio", "internal")}

    assert {i.name for i in MCP_CATALOG} & one_click == set()


def test_no_server_is_offered_in_tool_search_before_someone_connects_it() -> None:
    """Regression: search keeps the 15 nearest pointers before it drops the unconnected ones."""
    pointed_to = {str(doc.value["integration_id"]) for doc in _subagent_pointer_docs() if doc.value}

    assert "posthog" in pointed_to
    assert pointed_to & MCP_CATALOG_IDS == set()
