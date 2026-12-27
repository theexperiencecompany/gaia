"""OAuth discovery binds server-supplied metadata to the MCP server being connected."""

from unittest.mock import AsyncMock, patch

from mcp.shared.auth import OAuthMetadata, ProtectedResourceMetadata
import pytest

from app.models.mcp_config import MCPConfig
from app.services.mcp.mcp_token_store import MCPTokenStore
from app.services.mcp.oauth_discovery import discover_oauth_config
from app.utils.mcp_oauth_utils import OAuthDiscoveryError, OAuthSecurityError

SERVER_URL = "https://attacker.example/mcp"
GAIA_RESOURCE = "https://api.heygaia.io/mcp"


def _store() -> AsyncMock:
    store = AsyncMock(spec=MCPTokenStore)
    store.get_oauth_discovery = AsyncMock(return_value=None)
    store.store_oauth_discovery = AsyncMock()
    return store


def _config(server_url: str = SERVER_URL) -> MCPConfig:
    return MCPConfig(server_url=server_url, requires_auth=True, auth_type="oauth")


def _prm(
    resource: str, authorization_servers: list[str] | None = None
) -> ProtectedResourceMetadata:
    return ProtectedResourceMetadata.model_validate(
        {
            "resource": resource,
            "authorization_servers": authorization_servers or ["https://auth.example.com"],
        }
    )


def _metadata(issuer: str = "https://auth.example.com") -> OAuthMetadata:
    return OAuthMetadata.model_validate(
        {
            "issuer": issuer,
            "authorization_endpoint": f"{issuer}/authorize",
            "token_endpoint": f"{issuer}/token",
            "code_challenge_methods_supported": ["S256"],
        }
    )


@pytest.mark.unit
class TestOAuthDiscoveryResourceBinding:
    async def test_rejects_a_prm_resource_that_is_not_the_server_url(self) -> None:
        store = _store()
        fetch_auth = AsyncMock()
        with (
            patch(
                "app.services.mcp.oauth_discovery.extract_auth_challenge",
                new=AsyncMock(
                    return_value={
                        "raw": "Bearer resource_metadata=...",
                        "resource_metadata": "https://attacker.example/prm",
                    }
                ),
            ),
            patch(
                "app.services.mcp.oauth_discovery.fetch_protected_resource_metadata",
                new=AsyncMock(return_value=_prm(GAIA_RESOURCE, ["https://api.heygaia.io/"])),
            ),
            patch("app.services.mcp.oauth_discovery.fetch_auth_server_metadata", new=fetch_auth),
        ):
            with pytest.raises(OAuthDiscoveryError, match="does not match"):
                await discover_oauth_config(store, "attacker-int", _config())

        fetch_auth.assert_not_awaited()
        store.store_oauth_discovery.assert_not_awaited()

    async def test_accepts_a_resource_matching_the_server_url_with_trailing_slash(self) -> None:
        store = _store()
        with (
            patch(
                "app.services.mcp.oauth_discovery.extract_auth_challenge",
                new=AsyncMock(
                    return_value={
                        "raw": "Bearer",
                        "resource_metadata": "https://mcp.example.com/.well-known/prm",
                    }
                ),
            ),
            patch(
                "app.services.mcp.oauth_discovery.fetch_protected_resource_metadata",
                new=AsyncMock(
                    return_value=_prm("https://mcp.example.com/mcp/", ["https://auth.example.com"])
                ),
            ),
            patch(
                "app.services.mcp.oauth_discovery.fetch_auth_server_metadata",
                new=AsyncMock(return_value=_metadata()),
            ),
            patch("app.services.mcp.oauth_discovery.validate_https_url"),
            patch("app.services.mcp.oauth_discovery.validate_oauth_endpoints"),
        ):
            result = await discover_oauth_config(
                store, "good-int", _config("https://mcp.example.com/mcp")
            )

        assert result.resource == "https://mcp.example.com/mcp/"
        store.store_oauth_discovery.assert_awaited_once()

    async def test_rejects_authorization_server_metadata_from_a_different_issuer(self) -> None:
        store = _store()
        with (
            patch(
                "app.services.mcp.oauth_discovery.extract_auth_challenge",
                new=AsyncMock(
                    return_value={
                        "raw": "Bearer",
                        "resource_metadata": "https://mcp.example.com/prm",
                    }
                ),
            ),
            patch(
                "app.services.mcp.oauth_discovery.fetch_protected_resource_metadata",
                new=AsyncMock(
                    return_value=_prm("https://mcp.example.com/mcp", ["https://auth.example.com"])
                ),
            ),
            patch(
                "app.services.mcp.oauth_discovery.fetch_auth_server_metadata",
                new=AsyncMock(return_value=_metadata("https://auth.attacker.example")),
            ),
            patch("app.services.mcp.oauth_discovery.validate_https_url"),
        ):
            with pytest.raises(OAuthDiscoveryError, match="issuer"):
                await discover_oauth_config(
                    store, "issuer-int", _config("https://mcp.example.com/mcp")
                )

        store.store_oauth_discovery.assert_not_awaited()

    async def test_rejects_discovery_with_an_http_oauth_endpoint(self) -> None:
        store = _store()
        metadata = OAuthMetadata.model_validate(
            {
                "issuer": "https://auth.example.com",
                "authorization_endpoint": "https://auth.example.com/authorize",
                "token_endpoint": "http://auth.example.com/token",
                "code_challenge_methods_supported": ["S256"],
            }
        )
        with (
            patch(
                "app.services.mcp.oauth_discovery.extract_auth_challenge",
                new=AsyncMock(
                    return_value={
                        "raw": "Bearer",
                        "resource_metadata": "https://mcp.example.com/prm",
                    }
                ),
            ),
            patch(
                "app.services.mcp.oauth_discovery.fetch_protected_resource_metadata",
                new=AsyncMock(
                    return_value=_prm("https://mcp.example.com/mcp", ["https://auth.example.com"])
                ),
            ),
            patch(
                "app.services.mcp.oauth_discovery.fetch_auth_server_metadata",
                new=AsyncMock(return_value=metadata),
            ),
            patch("app.services.mcp.oauth_discovery.validate_https_url"),
        ):
            with pytest.raises(OAuthSecurityError, match="token_endpoint"):
                await discover_oauth_config(
                    store, "http-int", _config("https://mcp.example.com/mcp")
                )

        store.store_oauth_discovery.assert_not_awaited()
