"""Live, opt-in proof that every Composio-hosted MCP server in the catalog answers GAIA's key.

A Composio MCP server id belongs to one Composio project, and the catalog holds
production's ids, as it does for auth config ids. So this needs production's
COMPOSIO_KEY; any other project's key answers 401 by design. Read-only: one
initialize per server. Run: COMPOSIO_KEY=<production key> mise test:one
tests/composio/test_catalog_mcp_servers_live.py -m composio
"""

import os

import httpx
import pytest

from app.config.oauth_config import OAUTH_INTEGRATIONS
from app.utils.mcp_oauth_utils import is_composio_mcp_url

COMPOSIO_KEY = os.environ.get("COMPOSIO_KEY", "")

pytestmark = pytest.mark.skipif(not COMPOSIO_KEY, reason="COMPOSIO_KEY is not set")

_COMPOSIO_HOSTED = [
    pytest.param(i.mcp_config.server_url, id=i.id)
    for i in OAUTH_INTEGRATIONS
    if i.mcp_config and is_composio_mcp_url(i.mcp_config.server_url)
]

_INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "gaia-catalog-live-test", "version": "0"},
    },
}


@pytest.mark.parametrize("server_url", _COMPOSIO_HOSTED)
def test_a_catalog_composio_mcp_server_initializes_with_the_key(server_url: str) -> None:
    response = httpx.post(
        server_url,
        json=_INITIALIZE,
        headers={
            "x-api-key": COMPOSIO_KEY,
            "Accept": "application/json, text/event-stream",
        },
        timeout=30,
    )

    assert response.status_code == 200, response.text
    assert '"protocolVersion"' in response.text
