"""The root OAuth routes: metadata, resource metadata, registration, revocation and failures."""

import base64
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

from httpx import ASGITransport, AsyncClient
from mcp.server.auth.routes import build_metadata
from mcp.server.auth.settings import ClientRegistrationOptions, RevocationOptions
from mcp.shared.auth import OAuthMetadata
from pydantic import AnyHttpUrl
import pytest
from starlette.applications import Starlette
from starlette.routing import Route

from app.api import authorization_server
from app.api.authorization_server import authorization_server_routes
from app.config.connected_apps import AuthorizationServerAddresses
from app.config.settings import settings
from app.constants.connected_apps import (
    AUTHORIZATION_SERVER_PATHS,
    CONSENT_PAGE_PATH,
    CONSENT_REQUEST_PARAM,
)
from app.core.app_factory import create_app
from app.models.connected_app_models import (
    ConnectedAppAccess,
    ConnectedAppClientDocument,
    ConnectedAppCredentialDocument,
    ConnectedAppGrantDocument,
    ConnectedAppScope,
)
from app.services.connected_apps import access, clients, consent, grants
from app.services.connected_apps.access import AccessTokenRecord
from app.services.connected_apps.grants import HeldCredential
from app.services.refresh_credential import RetryRecordNotStored
from tests.connected_app_fakes import client_row, serving_at
from tests.helpers import last_await

pytestmark = pytest.mark.unit

HOST = settings.HOST
ADDRESSES = AuthorizationServerAddresses(
    issuer=AnyHttpUrl("https://api.example"),
    resource=AnyHttpUrl("https://api.example/mcp"),
    resource_metadata=AnyHttpUrl("https://api.example/.well-known/oauth-protected-resource/mcp"),
    consent_page="https://app.example/connected-apps/consent",
)
CLIENT = "7b4f2d3e-1a2b-4c5d-8e9f-0a1b2c3d4e5f"
GRANT_ID = "6812f0b3c9a14e2b7d5a9100"
CREDENTIAL_ID = "6812f0b3c9a14e2b7d5a9200"
ISSUER = "https://api.example"
METADATA = "/.well-known/oauth-authorization-server"
APP_ORIGIN = "https://claude.ai"
NOW = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)


def _device(client_id: str) -> HeldCredential:
    user_id = "507f1f77bcf86cd799439011"
    return HeldCredential(
        credential=ConnectedAppCredentialDocument(
            id=CREDENTIAL_ID,
            grant_id=GRANT_ID,
            user_id=user_id,
            scopes=[ConnectedAppScope.READ],
            refresh_token_hash="h",
            last_seen_at=NOW,
        ),
        grant=ConnectedAppGrantDocument(
            id=GRANT_ID,
            user_id=user_id,
            client_id=client_id,
            scopes=[ConnectedAppScope.READ],
            last_seen_at=NOW,
        ),
    )


DEVICE = _device(CLIENT)
PUBLIC_CLIENT = client_row(CLIENT, token_endpoint_auth_method="none", scope="gaia:read")
ACCESS_RECORD = AccessTokenRecord(
    grant_id=GRANT_ID,
    credential_id=CREDENTIAL_ID,
    client_id=CLIENT,
    ceiling=ConnectedAppAccess.READ,
    expires_at=1,
)


@asynccontextmanager
async def _served(routes: list[Route]) -> AsyncGenerator[AsyncClient]:
    transport = ASGITransport(app=Starlette(routes=routes), raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url=ISSUER) as http:
        yield http


@pytest.fixture
async def server() -> AsyncIterator[AsyncClient]:
    """Serve routes built in the test; the session app built its own before any test ran."""
    async with _served(authorization_server_routes(ADDRESSES)) as http:
        yield http


def _preflight(method: str) -> dict[str, str]:
    return {"Origin": APP_ORIGIN, "Access-Control-Request-Method": method}


class TestMetadata:
    async def test_the_app_serves_the_routes_at_its_own_host(self, client: AsyncClient) -> None:
        metadata = (await client.get(METADATA)).json()
        resource = (await client.get("/.well-known/oauth-protected-resource/mcp")).json()

        assert metadata["issuer"] == f"{HOST}/"
        assert metadata["revocation_endpoint"] == f"{HOST}/revoke"
        assert resource["resource"] == f"{HOST}/mcp"

    async def test_the_server_describes_itself_with_public_clients_and_metadata_documents(
        self, server: AsyncClient
    ) -> None:
        response = await server.get(METADATA)

        assert response.status_code == 200
        metadata = response.json()
        assert metadata["issuer"] == f"{ISSUER}/"
        assert metadata["authorization_endpoint"] == f"{ISSUER}/authorize"
        assert metadata["token_endpoint"] == f"{ISSUER}/token"
        assert metadata["registration_endpoint"] == f"{ISSUER}/register"
        assert metadata["revocation_endpoint"] == f"{ISSUER}/revoke"
        assert metadata["scopes_supported"] == ["gaia:read", "gaia:write"]
        assert metadata["code_challenge_methods_supported"] == ["S256"]
        assert metadata["client_id_metadata_document_supported"] is True
        assert "none" in metadata["token_endpoint_auth_methods_supported"]
        assert "none" in metadata["revocation_endpoint_auth_methods_supported"]

    async def test_a_library_that_already_takes_public_clients_lists_none_once(self) -> None:
        def offering_none(
            issuer: AnyHttpUrl,
            documentation: AnyHttpUrl | None,
            registration: ClientRegistrationOptions,
            revocation: RevocationOptions,
        ) -> OAuthMetadata:
            metadata = build_metadata(issuer, documentation, registration, revocation)
            metadata.token_endpoint_auth_methods_supported = ["none"]
            metadata.revocation_endpoint_auth_methods_supported = ["none"]
            return metadata

        with patch.object(authorization_server, "build_metadata", offering_none):
            routes = authorization_server_routes(ADDRESSES)
        async with _served(routes) as http:
            metadata = (await http.get(METADATA)).json()

        assert metadata["token_endpoint_auth_methods_supported"] == ["none"]
        assert metadata["revocation_endpoint_auth_methods_supported"] == ["none"]

    async def test_the_resource_names_this_server_as_its_authorization_server(
        self, server: AsyncClient
    ) -> None:
        response = await server.get("/.well-known/oauth-protected-resource/mcp")

        assert response.status_code == 200
        assert response.json() == {
            "resource": f"{ISSUER}/mcp",
            "authorization_servers": [f"{ISSUER}/"],
            "scopes_supported": ["gaia:read", "gaia:write"],
            "bearer_methods_supported": ["header"],
            "resource_name": "GAIA",
        }

    async def test_a_browser_app_may_read_the_metadata_cross_origin_but_not_post_to_it(
        self, server: AsyncClient
    ) -> None:
        preflight = await server.options(METADATA, headers=_preflight("GET"))

        assert preflight.status_code == 200
        assert preflight.headers["access-control-allow-methods"] == "GET, OPTIONS"
        assert (await server.post(METADATA)).status_code == 405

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
            pytest.raises(RuntimeError, match="differ from AUTHORIZATION_SERVER_PATHS"),
        ):
            authorization_server_routes(ADDRESSES)


class TestMounting:
    @pytest.mark.parametrize(
        ("host", "status"), [("https://api.example", 200), ("http://gaia.lan:8000", 404)]
    )
    async def test_the_app_serves_the_oauth_routes_only_on_a_host_clients_accept_as_issuer(
        self, host: str, status: int
    ) -> None:
        with serving_at(host):
            async with AsyncClient(
                transport=ASGITransport(app=create_app()), base_url=host
            ) as http:
                response = await http.get(METADATA)

        assert response.status_code == status


class TestRegistration:
    async def test_an_app_that_names_no_scope_is_registered_for_every_scope(
        self, server: AsyncClient
    ) -> None:
        with patch.object(clients, "register_dcr_client", AsyncMock()) as stored:
            response = await server.post(
                "/register",
                json={
                    "redirect_uris": ["https://claude.ai/api/mcp/auth_callback"],
                    "token_endpoint_auth_method": "none",
                },
            )

        assert response.status_code == 201
        assert response.json()["scope"] == "gaia:read gaia:write"
        assert stored.await_args is not None
        assert last_await(stored).args[0].scope == "gaia:read gaia:write"

    async def test_an_app_that_registers_no_redirect_uri_is_refused_not_a_server_error(
        self, server: AsyncClient
    ) -> None:
        response = await server.post("/register", json={"redirect_uris": None})

        assert response.status_code == 400
        assert response.json() == {
            "error": "invalid_redirect_uri",
            "error_description": (
                "a redirect URI must be https, loopback http, or an app's own scheme"
            ),
        }


class TestTokenEndpointFailures:
    async def test_a_browser_app_may_post_to_the_token_endpoint_cross_origin_but_not_get(
        self, server: AsyncClient
    ) -> None:
        preflight = await server.options("/token", headers=_preflight("POST"))

        assert preflight.status_code == 200
        assert preflight.headers["access-control-allow-methods"] == "POST, OPTIONS"
        assert (await server.get("/token")).status_code == 405

    async def test_a_rotation_whose_retry_record_was_not_stored_is_a_server_error_not_invalid_grant(
        self, client: AsyncClient
    ) -> None:
        """An invalid_grant would make the app discard a refresh token that still works."""
        with (
            patch.object(clients, "get_client", AsyncMock(return_value=PUBLIC_CLIENT)),
            patch.object(grants, "credential_for_refresh_token", AsyncMock(return_value=DEVICE)),
            patch.object(grants, "rotate", AsyncMock(side_effect=RetryRecordNotStored)),
            patch.object(grants, "revoke_credential_by_app", AsyncMock()) as revoke,
        ):
            response = await client.post(
                "/token",
                data={"grant_type": "refresh_token", "refresh_token": "r", "client_id": CLIENT},
            )

        assert response.status_code == 500
        revoke.assert_not_awaited()


SECRET = "s3:cret"  # pragma: allowlist secret


def _confidential(auth_method: str) -> ConnectedAppClientDocument:
    row = client_row(CLIENT, token_endpoint_auth_method=auth_method, scope="gaia:read")
    row.client_secret_hash = clients.hash_client_secret(SECRET)
    return row


def _basic(credentials: bytes) -> dict[str, str]:
    return {"Authorization": f"Basic {base64.b64encode(credentials).decode()}"}


REFRESH = {"grant_type": "refresh_token", "refresh_token": "r"}


class TestClientAuthentication:
    """What an app reads in the 401 when /token refuses its client credentials."""

    @pytest.mark.parametrize(
        ("auth_method", "form", "headers", "refusal"),
        [
            ("none", {}, {}, "Missing client_id"),
            ("none", {"client_id": ""}, {}, "Missing client_id"),
            ("client_secret_post", {"client_id": CLIENT}, {}, "Client secret is required"),
            (
                "client_secret_post",
                {"client_id": CLIENT, "client_secret": "wrong"},
                {},
                "Invalid client_secret",
            ),
            (
                "client_secret_basic",
                {"client_id": CLIENT},
                {},
                "Missing or invalid Basic authentication in Authorization header",
            ),
            (
                "client_secret_basic",
                {"client_id": CLIENT},
                {"Authorization": f"Bearer {SECRET}"},
                "Missing or invalid Basic authentication in Authorization header",
            ),
            (
                "client_secret_basic",
                {"client_id": CLIENT},
                {"Authorization": "Basic abc"},
                "Invalid Basic authentication header",
            ),
            (
                "client_secret_basic",
                {"client_id": CLIENT},
                _basic(b"\xff\xfe"),
                "Invalid Basic authentication header",
            ),
            (
                "client_secret_basic",
                {"client_id": CLIENT},
                _basic(CLIENT.encode()),
                "Invalid Basic authentication header",
            ),
            (
                "client_secret_basic",
                {"client_id": CLIENT},
                _basic(f"someone-else:{SECRET}".encode()),
                "Client ID mismatch in Basic auth",
            ),
            (
                "client_secret_basic",
                {"client_id": CLIENT},
                _basic(f"{CLIENT}:wrong".encode()),
                "Invalid client_secret",
            ),
            (
                "private_key_jwt",
                {"client_id": CLIENT},
                {},
                "Unsupported auth method: private_key_jwt",
            ),
        ],
    )
    async def test_each_refusal_names_its_reason(
        self,
        server: AsyncClient,
        auth_method: str,
        form: dict[str, str],
        headers: dict[str, str],
        refusal: str,
    ) -> None:
        with patch.object(
            clients, "get_client", AsyncMock(return_value=_confidential(auth_method))
        ):
            response = await server.post("/token", data=REFRESH | form, headers=headers)

        assert response.status_code == 401
        assert response.json() == {"error": "unauthorized_client", "error_description": refusal}

    async def test_an_unknown_app_is_refused_by_its_client_id(self, server: AsyncClient) -> None:
        with patch.object(clients, "get_client", AsyncMock(return_value=None)):
            response = await server.post("/token", data=REFRESH | {"client_id": CLIENT})

        assert response.status_code == 401
        assert response.json() == {
            "error": "unauthorized_client",
            "error_description": "Invalid client_id",
        }

    @pytest.mark.parametrize(
        ("basic_id", "basic_secret"),
        [(CLIENT, SECRET), (CLIENT.replace("-", "%2D"), SECRET.replace(":", "%3A"))],
    )
    async def test_a_basic_secret_may_hold_a_colon_and_both_halves_may_be_percent_encoded(
        self, server: AsyncClient, basic_id: str, basic_secret: str
    ) -> None:
        with (
            patch.object(
                clients, "get_client", AsyncMock(return_value=_confidential("client_secret_basic"))
            ),
            patch.object(grants, "credential_for_refresh_token", AsyncMock(return_value=None)),
        ):
            response = await server.post(
                "/token",
                data=REFRESH | {"client_id": CLIENT},
                headers=_basic(f"{basic_id}:{basic_secret}".encode()),
            )

        assert response.status_code == 400
        assert response.json()["error"] == "invalid_grant"

    async def test_a_browser_app_may_send_the_mcp_protocol_version_header(
        self, server: AsyncClient
    ) -> None:
        for path in ("/token", "/revoke"):
            preflight = await server.options(
                path,
                headers=_preflight("POST")
                | {"Access-Control-Request-Headers": "mcp-protocol-version"},
            )

            assert preflight.status_code == 200
            assert (
                "mcp-protocol-version" in preflight.headers["access-control-allow-headers"].lower()
            )


class TestRevocation:
    async def test_a_public_client_revokes_its_refresh_token_without_a_client_secret(
        self, server: AsyncClient
    ) -> None:
        """RFC 7009's form from a public client carries token and client_id only."""
        with (
            patch.object(clients, "get_client", AsyncMock(return_value=PUBLIC_CLIENT)),
            patch.object(grants, "credential_for_refresh_token", AsyncMock(return_value=DEVICE)),
            patch.object(
                grants, "revoke_credential_by_app", AsyncMock(return_value=True)
            ) as revoke,
        ):
            response = await server.post(
                "/revoke",
                data={"token": "r", "token_type_hint": "refresh_token", "client_id": CLIENT},
            )

        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["pragma"] == "no-cache"
        revoke.assert_awaited_once_with(CREDENTIAL_ID)

    async def test_revoking_an_access_token_forgets_it_and_keeps_the_connection(
        self, server: AsyncClient
    ) -> None:
        with (
            patch.object(clients, "get_client", AsyncMock(return_value=PUBLIC_CLIENT)),
            patch.object(access, "load_access_token", AsyncMock(return_value=ACCESS_RECORD)),
            patch.object(access, "forget_access_token", AsyncMock()) as forget,
            patch.object(grants, "revoke_credential_by_app", AsyncMock()) as revoke,
        ):
            response = await server.post("/revoke", data={"token": "a", "client_id": CLIENT})

        assert response.status_code == 200
        forget.assert_awaited_once_with("a")
        revoke.assert_not_awaited()

    @pytest.mark.parametrize(
        ("hint", "forgotten", "revoked"),
        [
            ("refresh_token", [], [CREDENTIAL_ID]),
            ("access_token", ["t"], []),
            (None, ["t"], []),
            pytest.param("device_code", ["t"], []),
        ],
    )
    async def test_the_hint_names_the_kind_of_token_looked_up_first(
        self,
        server: AsyncClient,
        hint: str | None,
        forgotten: list[str],
        revoked: list[str],
    ) -> None:
        form = {"token": "t", "client_id": CLIENT} | (
            {} if hint is None else {"token_type_hint": hint}
        )
        with (
            patch.object(clients, "get_client", AsyncMock(return_value=PUBLIC_CLIENT)),
            patch.object(access, "load_access_token", AsyncMock(return_value=ACCESS_RECORD)),
            patch.object(grants, "credential_for_refresh_token", AsyncMock(return_value=DEVICE)),
            patch.object(access, "forget_access_token", AsyncMock()) as forget,
            patch.object(grants, "revoke_credential_by_app", AsyncMock()) as revoke,
        ):
            response = await server.post("/revoke", data=form)

        assert response.status_code == 200
        assert [call.args[0] for call in forget.await_args_list] == forgotten
        assert [call.args[0] for call in revoke.await_args_list] == revoked

    @pytest.mark.parametrize("hint", ["refresh_token", "access_token"])
    async def test_another_apps_token_is_answered_but_left_alone(
        self, server: AsyncClient, hint: str
    ) -> None:
        theirs = "https://cursor.com/.well-known/oauth-client"
        with (
            patch.object(clients, "get_client", AsyncMock(return_value=PUBLIC_CLIENT)),
            patch.object(
                access,
                "load_access_token",
                AsyncMock(return_value=ACCESS_RECORD.model_copy(update={"client_id": theirs})),
            ),
            patch.object(
                grants,
                "credential_for_refresh_token",
                AsyncMock(return_value=_device(theirs)),
            ),
            patch.object(access, "forget_access_token", AsyncMock()) as forget,
            patch.object(grants, "revoke_credential_by_app", AsyncMock()) as revoke,
        ):
            response = await server.post(
                "/revoke", data={"token": "t", "token_type_hint": hint, "client_id": CLIENT}
            )

        assert response.status_code == 200
        forget.assert_not_awaited()
        revoke.assert_not_awaited()

    async def test_an_unknown_token_is_answered_and_revokes_nothing(
        self, server: AsyncClient
    ) -> None:
        with (
            patch.object(clients, "get_client", AsyncMock(return_value=PUBLIC_CLIENT)),
            patch.object(access, "load_access_token", AsyncMock(return_value=None)),
            patch.object(grants, "credential_for_refresh_token", AsyncMock(return_value=None)),
            patch.object(access, "forget_access_token", AsyncMock()) as forget,
            patch.object(grants, "revoke_credential_by_app", AsyncMock()) as revoke,
        ):
            response = await server.post("/revoke", data={"token": "t", "client_id": CLIENT})

        assert response.status_code == 200
        forget.assert_not_awaited()
        revoke.assert_not_awaited()

    async def test_an_unknown_app_is_unauthorized(self, server: AsyncClient) -> None:
        with patch.object(clients, "get_client", AsyncMock(return_value=None)):
            response = await server.post("/revoke", data={"token": "t", "client_id": CLIENT})

        assert response.status_code == 401
        assert response.json() == {
            "error": "unauthorized_client",
            "error_description": "Invalid client_id",
        }

    async def test_a_request_without_a_token_is_invalid(self, server: AsyncClient) -> None:
        with patch.object(clients, "get_client", AsyncMock(return_value=PUBLIC_CLIENT)):
            response = await server.post("/revoke", data={"client_id": CLIENT})

        assert response.status_code == 400
        assert response.json() == {
            "error": "invalid_request",
            "error_description": "token: Field required",
        }

    async def test_a_browser_app_may_post_cross_origin_but_not_get(
        self, server: AsyncClient
    ) -> None:
        preflight = await server.options("/revoke", headers=_preflight("POST"))

        assert preflight.status_code == 200
        assert preflight.headers["access-control-allow-methods"] == "POST, OPTIONS"
        assert (await server.get("/revoke")).status_code == 405


CLAUDE_CODE = "https://claude.ai/oauth/claude-code-client-metadata"
#: Claude Code's metadata document registers its loopback callbacks without a port.
CLAUDE_CODE_REDIRECTS = ["http://localhost/callback", "http://127.0.0.1/callback"]


class TestLoopbackRedirects:
    """RFC 8252 section 7.3: a loopback redirect matches its registration at any port."""

    async def _authorize(
        self, client: AsyncClient, redirect_uri: str, registered: list[str]
    ) -> int:
        """Ask /authorize; an accepted redirect must reach the consent page, never the app's callback."""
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
        if response.status_code == 302:
            assert response.headers["location"] == (
                f"{settings.FRONTEND_URL}{CONSENT_PAGE_PATH}?{CONSENT_REQUEST_PARAM}=request-1"
            )
        return response.status_code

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
