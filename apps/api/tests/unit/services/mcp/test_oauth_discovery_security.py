"""OAuth discovery binds server-supplied metadata to the MCP server being connected."""

from unittest.mock import AsyncMock, patch

from mcp.shared.auth import OAuthMetadata, ProtectedResourceMetadata
import pytest

from app.constants.mcp import COMPOSIO_MCP_HOST
from app.models.mcp_config import MCPConfig, OAuthDiscovery
from app.services.mcp import oauth_discovery
from app.services.mcp.mcp_token_store import MCPTokenStore
from app.services.mcp.oauth_discovery import discover_oauth_config
from app.utils.mcp_oauth_utils import (
    OAuthDiscoveryError,
    OAuthSecurityError,
    is_composio_mcp_url,
)

SERVER_URL = "https://mcp.example.com/mcp"
ISSUER = "https://auth.example.com"
INTEGRATION_ID = "some-int"


def _prm(resource: str) -> ProtectedResourceMetadata:
    return ProtectedResourceMetadata.model_validate(
        {"resource": resource, "authorization_servers": [ISSUER]}
    )


def _metadata(issuer: str = ISSUER, token_endpoint: str | None = None) -> OAuthMetadata:
    return OAuthMetadata.model_validate(
        {
            "issuer": issuer,
            "authorization_endpoint": f"{issuer}/authorize",
            "token_endpoint": token_endpoint or f"{issuer}/token",
            "code_challenge_methods_supported": ["S256"],
        }
    )


class _Discovery:
    """Runs discover_oauth_config against documents the server would have served."""

    def __init__(self) -> None:
        self.store = AsyncMock(spec=MCPTokenStore)
        self.store.get_oauth_discovery.return_value = None
        self.fetch_auth = AsyncMock()

    async def run(
        self, server_url: str, *, resource: str | None, metadata: OAuthMetadata
    ) -> OAuthDiscovery:
        self.fetch_auth.return_value = metadata
        prm_url = f"{SERVER_URL}/prm" if resource else None
        with (
            patch.object(
                oauth_discovery,
                "extract_auth_challenge",
                AsyncMock(return_value={"resource_metadata": prm_url}),
            ),
            patch.object(
                oauth_discovery, "find_protected_resource_metadata", AsyncMock(return_value=None)
            ),
            patch.object(
                oauth_discovery,
                "fetch_protected_resource_metadata",
                AsyncMock(return_value=_prm(resource) if resource else None),
            ),
            patch.object(oauth_discovery, "fetch_auth_server_metadata", self.fetch_auth),
        ):
            return await discover_oauth_config(
                self.store,
                INTEGRATION_ID,
                MCPConfig(server_url=server_url, requires_auth=True, auth_type="oauth"),
            )


@pytest.mark.unit
@pytest.mark.regression
class TestOAuthDiscoveryBinding:
    @pytest.mark.parametrize(
        "resource",
        [
            pytest.param("https://api.heygaia.io/mcp", id="another-host"),
            pytest.param("https://mcp.example.com/mcp-other", id="sibling-path"),
            pytest.param("https://mcp.example.com/mcp/admin", id="deeper-path"),
            pytest.param("https://mcp.example.com:8443/mcp", id="another-port"),
        ],
    )
    async def test_a_resource_that_does_not_cover_the_server_is_refused(
        self, resource: str
    ) -> None:
        discovery = _Discovery()

        with pytest.raises(OAuthDiscoveryError) as refused:
            await discovery.run(SERVER_URL, resource=resource, metadata=_metadata())

        assert str(refused.value) == (
            "OAuth discovery failed for some-int. "
            "Protected Resource Metadata resource does not match the MCP server URL."
        )
        discovery.fetch_auth.assert_not_awaited()
        discovery.store.store_oauth_discovery.assert_not_awaited()

    @pytest.mark.parametrize(
        ("server_url", "resource"),
        [
            pytest.param(SERVER_URL, f"{SERVER_URL}/", id="trailing-slash"),
            pytest.param(f"{SERVER_URL}?split_writes=true", SERVER_URL, id="query-like-posthog"),
            pytest.param(SERVER_URL, "https://mcp.example.com/", id="whole-host-like-airtable"),
            pytest.param("https://mcp.example.com:443/mcp", SERVER_URL, id="default-port-spelled"),
        ],
    )
    async def test_a_resource_that_covers_the_server_is_stored(
        self, server_url: str, resource: str
    ) -> None:
        discovery = _Discovery()

        found = await discovery.run(server_url, resource=resource, metadata=_metadata())

        assert found.resource == resource
        discovery.fetch_auth.assert_awaited_once_with(f"{ISSUER}/")
        discovery.store.store_oauth_discovery.assert_awaited_once_with(INTEGRATION_ID, found)

    @pytest.mark.parametrize(
        ("resource", "expected"),
        [
            pytest.param(SERVER_URL, "authorization server", id="prm"),
            pytest.param(None, "MCP server", id="direct"),
        ],
    )
    async def test_metadata_naming_someone_elses_issuer_is_refused(
        self, resource: str | None, expected: str
    ) -> None:
        discovery = _Discovery()

        with pytest.raises(OAuthDiscoveryError) as refused:
            await discovery.run(
                SERVER_URL, resource=resource, metadata=_metadata("https://victim.example")
            )

        assert str(refused.value) == (
            "OAuth discovery failed for some-int. "
            f"Authorization server metadata issuer does not match the {expected} URL."
        )
        discovery.store.store_oauth_discovery.assert_not_awaited()

    @pytest.mark.parametrize(
        ("resource", "issuer"),
        [
            pytest.param(SERVER_URL, ISSUER, id="prm"),
            pytest.param(None, "https://mcp.example.com", id="direct"),
        ],
    )
    async def test_an_http_token_endpoint_is_refused(
        self, resource: str | None, issuer: str
    ) -> None:
        discovery = _Discovery()

        with pytest.raises(OAuthSecurityError, match="token_endpoint"):
            await discovery.run(
                SERVER_URL,
                resource=resource,
                metadata=_metadata(issuer, token_endpoint="http://auth.example.com/token"),
            )

        discovery.store.store_oauth_discovery.assert_not_awaited()


@pytest.mark.unit
@pytest.mark.regression
@pytest.mark.parametrize(
    ("server_url", "is_composio"),
    [
        (f"https://{COMPOSIO_MCP_HOST}/v3/mcp/abc", True),
        (f"https://{COMPOSIO_MCP_HOST}:443/v3/mcp/abc?user_id=1", True),
        (f"http://{COMPOSIO_MCP_HOST}/v3/mcp/abc", False),
        (f"https://{COMPOSIO_MCP_HOST}.attacker.example/mcp", False),
        (f"https://attacker.example/{COMPOSIO_MCP_HOST}", False),
        (f"https://{COMPOSIO_MCP_HOST}@attacker.example/mcp", False),
        ("device://laptop/files", False),
    ],
)
def test_only_composios_own_host_gets_the_platform_key(server_url: str, is_composio: bool) -> None:
    assert is_composio_mcp_url(server_url) is is_composio
