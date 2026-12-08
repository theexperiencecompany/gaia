"""The root OAuth routes on the real app: metadata, resource metadata, and how a failure answers."""

from unittest.mock import AsyncMock, patch

from httpx import AsyncClient
from pydantic import AnyUrl
import pytest

from app.api import authorization_server
from app.api.authorization_server import authorization_server_routes
from app.config.connected_apps import AuthorizationServerAddresses
from app.config.settings import settings
from app.constants.connected_apps import AUTHORIZATION_SERVER_PATHS
from app.models.connected_app import ConnectedAppGrant, ConnectedAppScope
from app.services.connected_apps import clients, consent, grants
from app.services.refresh_credential import RetryRecordNotStored
from tests.unit.services.connected_apps.conftest import client_row

pytestmark = pytest.mark.unit

HOST = settings.HOST
ADDRESSES = AuthorizationServerAddresses(
    issuer=AnyUrl("https://api.example"),
    resource=AnyUrl("https://api.example/mcp"),
    resource_metadata=AnyUrl("https://api.example/.well-known/oauth-protected-resource/mcp"),
    consent_page="https://app.example/connected-apps/consent",
)
CLIENT = "7b4f2d3e-1a2b-4c5d-8e9f-0a1b2c3d4e5f"


class TestMetadata:
    async def test_the_server_describes_itself_with_public_clients_and_metadata_documents(
        self, client: AsyncClient
    ) -> None:
        response = await client.get("/.well-known/oauth-authorization-server")

        assert response.status_code == 200
        metadata = response.json()
        assert metadata["issuer"] == f"{HOST}/"
        assert metadata["authorization_endpoint"] == f"{HOST}/authorize"
        assert metadata["token_endpoint"] == f"{HOST}/token"
        assert metadata["registration_endpoint"] == f"{HOST}/register"
        assert metadata["revocation_endpoint"] == f"{HOST}/revoke"
        assert metadata["scopes_supported"] == ["gaia:read", "gaia:write"]
        assert metadata["code_challenge_methods_supported"] == ["S256"]
        assert metadata["client_id_metadata_document_supported"] is True
        assert "none" in metadata["token_endpoint_auth_methods_supported"]
        assert "none" in metadata["revocation_endpoint_auth_methods_supported"]

    async def test_the_resource_names_this_server_as_its_authorization_server(
        self, client: AsyncClient
    ) -> None:
        response = await client.get("/.well-known/oauth-protected-resource/mcp")

        assert response.status_code == 200
        assert response.json() == {
            "resource": f"{HOST}/mcp",
            "authorization_servers": [f"{HOST}/"],
            "scopes_supported": ["gaia:read", "gaia:write"],
            "bearer_methods_supported": ["header"],
            "resource_name": "GAIA",
        }

    def test_the_routes_are_exactly_the_paths_auth_and_the_paywall_exempt(self) -> None:
        routes = authorization_server_routes(ADDRESSES)

        assert {route.path for route in routes} == AUTHORIZATION_SERVER_PATHS

    def test_a_library_that_moves_a_path_fails_the_boot_instead_of_escaping_the_exemptions(
        self,
    ) -> None:
        with (
            patch.object(
                authorization_server, "AUTHORIZATION_SERVER_PATHS", frozenset({"/authorize"})
            ),
            pytest.raises(RuntimeError),
        ):
            authorization_server_routes(ADDRESSES)


class TestTokenEndpointFailures:
    async def test_a_rotation_whose_retry_record_was_not_stored_is_a_server_error_not_invalid_grant(
        self, client: AsyncClient
    ) -> None:
        """An invalid_grant would make the app discard a refresh token that still works."""
        grant = ConnectedAppGrant(
            id="grant-1",
            user_id="507f1f77bcf86cd799439011",
            client_id=CLIENT,
            scopes=[ConnectedAppScope.READ],
            refresh_token_hash="h",
        )
        row = client_row(CLIENT, token_endpoint_auth_method="none", scope="gaia:read")
        with (
            patch.object(clients, "get_client", AsyncMock(return_value=row)),
            patch.object(grants, "grant_for_refresh_token", AsyncMock(return_value=grant)),
            patch.object(grants, "rotate", AsyncMock(side_effect=RetryRecordNotStored)),
            patch.object(grants, "revoke_grant_by_app", AsyncMock()) as revoke,
        ):
            response = await client.post(
                "/token",
                data={"grant_type": "refresh_token", "refresh_token": "r", "client_id": CLIENT},
            )

        assert response.status_code == 500
        revoke.assert_not_awaited()


class TestRevocation:
    @pytest.mark.regression
    async def test_a_public_client_revokes_its_refresh_token_without_a_client_secret(
        self, client: AsyncClient
    ) -> None:
        """RFC 7009's form from a public client carries token and client_id only."""
        grant = ConnectedAppGrant(
            id="grant-1",
            user_id="507f1f77bcf86cd799439011",
            client_id=CLIENT,
            scopes=[ConnectedAppScope.READ],
            refresh_token_hash="h",
        )
        row = client_row(CLIENT, token_endpoint_auth_method="none", scope="gaia:read")
        with (
            patch.object(clients, "get_client", AsyncMock(return_value=row)),
            patch.object(grants, "grant_for_refresh_token", AsyncMock(return_value=grant)),
            patch.object(grants, "revoke_grant_by_app", AsyncMock(return_value=True)) as revoke,
        ):
            response = await client.post(
                "/revoke",
                data={"token": "r", "token_type_hint": "refresh_token", "client_id": CLIENT},
            )

        assert response.status_code == 200
        revoke.assert_awaited_once_with("grant-1")

    async def test_a_request_without_a_token_is_invalid(self, client: AsyncClient) -> None:
        row = client_row(CLIENT, token_endpoint_auth_method="none", scope="gaia:read")
        with patch.object(clients, "get_client", AsyncMock(return_value=row)):
            response = await client.post("/revoke", data={"client_id": CLIENT})

        assert response.status_code == 400
        assert response.json()["error"] == "invalid_request"


CLAUDE_CODE = "https://claude.ai/oauth/claude-code-client-metadata"
#: Claude Code's metadata document registers its loopback callbacks without a port.
CLAUDE_CODE_REDIRECTS = ["http://localhost/callback", "http://127.0.0.1/callback"]


class TestLoopbackRedirects:
    """RFC 8252 section 7.3: a loopback redirect matches its registration at any port."""

    async def _authorize(
        self, client: AsyncClient, redirect_uri: str, registered: list[str]
    ) -> int:
        row = client_row(
            CLAUDE_CODE,
            redirect_uris=registered,
            token_endpoint_auth_method="none",
            scope="gaia:read gaia:write",
        )
        with (
            patch.object(clients, "get_client", AsyncMock(return_value=row)),
            patch.object(consent, "open_consent", AsyncMock(return_value="request-1")),
        ):
            response = await client.get(
                "/authorize",
                params={
                    "response_type": "code",
                    "client_id": CLAUDE_CODE,
                    "redirect_uri": redirect_uri,
                    "code_challenge": "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM",
                    "code_challenge_method": "S256",
                    "state": "s",
                },
            )
        return response.status_code

    @pytest.mark.regression
    @pytest.mark.parametrize(
        "redirect_uri",
        ["http://localhost:52644/callback", "http://127.0.0.1:8123/callback"],
    )
    async def test_a_runtime_port_on_a_portless_loopback_registration_is_accepted(
        self, client: AsyncClient, redirect_uri: str
    ) -> None:
        assert await self._authorize(client, redirect_uri, CLAUDE_CODE_REDIRECTS) == 302

    @pytest.mark.parametrize(
        "redirect_uri",
        [
            "http://localhost:52644/other",
            "http://evil.example:52644/callback",
            "https://localhost:52644/callback",
            "http://127.0.0.2:52644/callback",
        ],
    )
    async def test_another_host_path_or_scheme_is_refused(
        self, client: AsyncClient, redirect_uri: str
    ) -> None:
        assert await self._authorize(client, redirect_uri, CLAUDE_CODE_REDIRECTS) == 400

    async def test_a_registered_ipv6_loopback_matches_at_any_port(
        self, client: AsyncClient
    ) -> None:
        assert await self._authorize(client, "http://[::1]:7000/cb", ["http://[::1]/cb"]) == 302

    async def test_a_non_loopback_redirect_must_match_exactly(self, client: AsyncClient) -> None:
        registered = ["https://claude.ai/api/mcp/auth_callback"]

        assert (
            await self._authorize(
                client, "https://claude.ai:8443/api/mcp/auth_callback", registered
            )
            == 400
        )
        assert await self._authorize(client, registered[0], registered) == 302
