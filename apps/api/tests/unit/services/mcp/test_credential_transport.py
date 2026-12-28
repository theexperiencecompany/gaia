"""An OAuth or bearer token never goes to an MCP server over plain http outside the local network.

Each test drives one place a token is attached or a sign-in is started: the session
config, the OAuth authorization URL, a reconnect and adding a custom server.
"""

from unittest.mock import AsyncMock, MagicMock, patch

from mcp.shared.auth import OAuthMetadata
import pytest

from app.constants.log_tags import LogTag
from app.models.integration_models import (
    CreateCustomIntegrationRequest,
    Integration,
    UpdateCustomIntegrationRequest,
)
from app.models.mcp_config import MCPConfig, OAuthDiscovery
from app.services.integrations.custom_crud import (
    create_and_connect_custom_integration,
    update_custom_integration,
)
from app.services.integrations.integration_connection_service import connect_mcp_integration
from app.services.mcp.mcp_client import MCPClient
from app.services.mcp.mcp_oauth import build_oauth_auth_url
from app.services.mcp.token_management import revoke_tokens, try_refresh_token
from app.utils.url_safety import CredentialsNeedHttpsError
from tests.helpers import last_await

INTEGRATION_ID = "custom-mcp-1"
USER_ID = "507f1f77bcf86cd799439011"
PUBLIC_HTTP = "http://93.184.216.34/mcp"
LAN_HTTP = "http://192.168.1.20/mcp"
REFUSAL = "has to start with https://"

_CONNECT = "app.services.integrations.integration_connection_service"
_CRUD = "app.services.integrations.custom_crud"


def _session_config(url: str, auth: str | None) -> dict[str, object]:
    return {"mcpServers": {INTEGRATION_ID: {"url": url, "auth": auth}}}


@pytest.mark.unit
class TestSessionAttach:
    """_build_config is where a stored token joins the session config."""

    @pytest.mark.parametrize(
        ("bearer", "oauth"), [("user-api-key", None), (None, "oauth-tok")], ids=["bearer", "oauth"]
    )
    async def test_a_token_is_never_attached_for_public_plain_http(
        self, monkeypatch: pytest.MonkeyPatch, bearer: str | None, oauth: str | None
    ) -> None:
        client = MCPClient(user_id=USER_ID)
        monkeypatch.setattr(client.token_store, "get_bearer_token", AsyncMock(return_value=bearer))
        monkeypatch.setattr(client.token_store, "get_oauth_token", AsyncMock(return_value=oauth))

        with pytest.raises(CredentialsNeedHttpsError, match=REFUSAL):
            await client._build_config(
                INTEGRATION_ID, MCPConfig(server_url=PUBLIC_HTTP, requires_auth=True)
            )

    @pytest.mark.parametrize("url", [LAN_HTTP, "https://mcp.example.com/mcp"])
    async def test_a_token_is_attached_over_https_or_the_lan(
        self, monkeypatch: pytest.MonkeyPatch, url: str
    ) -> None:
        client = MCPClient(user_id=USER_ID)
        monkeypatch.setattr(
            client.token_store, "get_bearer_token", AsyncMock(return_value="user-api-key")
        )

        config = await client._build_config(INTEGRATION_ID, MCPConfig(server_url=url))

        assert config["mcpServers"][INTEGRATION_ID]["auth"] == "user-api-key"

    async def test_a_server_without_a_token_connects_over_public_plain_http(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        client = MCPClient(user_id=USER_ID)
        monkeypatch.setattr(client.token_store, "get_bearer_token", AsyncMock(return_value=None))

        config = await client._build_config(INTEGRATION_ID, MCPConfig(server_url=PUBLIC_HTTP))

        assert config["mcpServers"][INTEGRATION_ID]["auth"] is None


@pytest.mark.unit
async def test_an_oauth_sign_in_never_starts_for_public_plain_http() -> None:
    resolved = MagicMock()
    resolved.mcp_config = MCPConfig(server_url=PUBLIC_HTTP, requires_auth=True)
    with (
        patch(
            "app.services.mcp.mcp_oauth.IntegrationResolver.resolve",
            AsyncMock(return_value=resolved),
        ),
        patch("app.services.mcp.mcp_oauth.discover_oauth_config", AsyncMock()) as discover,
        pytest.raises(CredentialsNeedHttpsError, match=REFUSAL),
    ):
        await build_oauth_auth_url(AsyncMock(), INTEGRATION_ID, "https://gaia.test/callback")

    discover.assert_not_awaited()


@pytest.mark.unit
class TestReconnect:
    @pytest.mark.parametrize(
        ("requires_auth", "bearer_token"),
        [(True, None), (False, "user-api-key")],
        ids=["oauth", "bearer"],
    )
    async def test_a_reconnect_to_public_plain_http_is_refused_with_the_https_message(
        self, requires_auth: bool, bearer_token: str | None
    ) -> None:
        mcp_client = AsyncMock()
        with (
            patch(f"{_CONNECT}.get_mcp_client", AsyncMock(return_value=mcp_client)),
            patch(f"{_CONNECT}.MCPTokenStore") as token_store,
            patch(f"{_CONNECT}.build_oauth_auth_url", AsyncMock()) as oauth_url,
        ):
            result = await connect_mcp_integration(
                user_id=USER_ID,
                integration_id=INTEGRATION_ID,
                integration_name="Mine",
                requires_auth=requires_auth,
                redirect_path="/integrations",
                server_url=PUBLIC_HTTP,
                bearer_token=bearer_token,
            )

        assert result.status == "error"
        assert result.error == str(CredentialsNeedHttpsError())
        assert result.message == "This server needs an https:// URL to sign in."
        token_store.assert_not_called()
        oauth_url.assert_not_awaited()
        mcp_client.connect.assert_not_awaited()

    async def test_a_reconnect_to_a_lan_server_signs_in(self) -> None:
        with (
            patch(f"{_CONNECT}.get_mcp_client", AsyncMock(return_value=AsyncMock())),
            patch(f"{_CONNECT}.update_user_integration_status", AsyncMock()),
            patch(
                f"{_CONNECT}.build_oauth_auth_url", AsyncMock(return_value="https://as/authorize")
            ),
        ):
            result = await connect_mcp_integration(
                user_id=USER_ID,
                integration_id=INTEGRATION_ID,
                integration_name="Mine",
                requires_auth=True,
                redirect_path="/integrations",
                server_url=LAN_HTTP,
            )

        assert (result.status, result.redirect_url) == ("redirect", "https://as/authorize")


@pytest.mark.unit
class TestAddCustomServer:
    @pytest.mark.parametrize(
        ("requires_auth", "bearer_token"),
        [(True, None), (False, "user-api-key")],
        ids=["oauth", "bearer"],
    )
    async def test_adding_a_signed_in_server_on_public_plain_http_is_refused_before_it_is_saved(
        self, requires_auth: bool, bearer_token: str | None
    ) -> None:
        request = CreateCustomIntegrationRequest(
            name="Mine",
            server_url=PUBLIC_HTTP,
            requires_auth=requires_auth,
            bearer_token=bearer_token,
        )
        with (
            patch(f"{_CRUD}.create_custom_integration", AsyncMock()) as create,
            pytest.raises(CredentialsNeedHttpsError, match=REFUSAL),
        ):
            await create_and_connect_custom_integration(USER_ID, request, AsyncMock())

        create.assert_not_awaited()

    async def test_a_server_found_to_need_oauth_on_public_plain_http_answers_the_https_message(
        self,
    ) -> None:
        integration = MagicMock()
        integration.integration_id = INTEGRATION_ID
        mcp_client = AsyncMock()
        mcp_client.probe_connection = AsyncMock(
            return_value={"requires_auth": True, "auth_type": "oauth"}
        )
        request = CreateCustomIntegrationRequest(name="Mine", server_url=PUBLIC_HTTP)
        with (
            patch(f"{_CRUD}.fetch_favicon_from_url", AsyncMock(return_value=None)),
            patch(f"{_CRUD}.create_custom_integration", AsyncMock(return_value=integration)),
            patch(
                f"{_CRUD}.build_oauth_auth_url",
                AsyncMock(side_effect=CredentialsNeedHttpsError()),
            ),
            patch(f"{_CRUD}.log") as log,
        ):
            _, result = await create_and_connect_custom_integration(USER_ID, request, mcp_client)

        assert result.status == "failed"
        assert result.error == str(CredentialsNeedHttpsError())
        log.warning.assert_called_once_with(
            f"{LogTag.INTEGRATION} Custom integration connect failed",
            error=str(CredentialsNeedHttpsError()),
            error_type="CredentialsNeedHttpsError",
            integration_id=INTEGRATION_ID,
        )


def _custom_doc(server_url: str, *, requires_auth: bool) -> Integration:
    return Integration.model_validate(
        {
            "integration_id": INTEGRATION_ID,
            "name": "Mine",
            "description": "Mine",
            "category": "custom",
            "managed_by": "mcp",
            "created_by": USER_ID,
            "mcp_config": MCPConfig(server_url=server_url, requires_auth=requires_auth),
        }
    )


@pytest.mark.unit
class TestEditCustomServer:
    @pytest.mark.parametrize(
        ("stored", "edit"),
        [
            (
                _custom_doc("https://mcp.example.com/mcp", requires_auth=True),
                UpdateCustomIntegrationRequest.model_validate({"server_url": PUBLIC_HTTP}),
            ),
            (
                _custom_doc(PUBLIC_HTTP, requires_auth=False),
                UpdateCustomIntegrationRequest.model_validate(
                    {"requires_auth": True, "auth_type": "oauth"}
                ),
            ),
        ],
        ids=["url-to-public-http", "sign-in-turned-on-for-public-http"],
    )
    async def test_an_edit_that_puts_a_sign_in_on_public_plain_http_is_refused_before_saving(
        self, stored: Integration, edit: UpdateCustomIntegrationRequest
    ) -> None:
        repository = MagicMock()
        repository.get_custom_for_user = AsyncMock(return_value=stored)
        repository.update = AsyncMock()
        with (
            patch(f"{_CRUD}.integration_repository", repository),
            patch(f"{_CRUD}.cleanup_integration_catalog", AsyncMock()) as cleanup,
            pytest.raises(CredentialsNeedHttpsError, match=REFUSAL),
        ):
            await update_custom_integration(USER_ID, INTEGRATION_ID, edit)

        repository.update.assert_not_awaited()
        cleanup.assert_not_awaited()

    @pytest.mark.parametrize(
        ("stored", "edit"),
        [
            (
                _custom_doc("https://mcp.example.com/mcp", requires_auth=True),
                UpdateCustomIntegrationRequest.model_validate({"server_url": LAN_HTTP}),
            ),
            (
                _custom_doc("https://mcp.example.com/mcp", requires_auth=False),
                UpdateCustomIntegrationRequest.model_validate({"server_url": PUBLIC_HTTP}),
            ),
        ],
        ids=["signed-in-to-lan-http", "no-sign-in-to-public-http"],
    )
    async def test_an_edit_that_keeps_tokens_off_public_plain_http_is_saved(
        self, stored: Integration, edit: UpdateCustomIntegrationRequest
    ) -> None:
        repository = MagicMock()
        repository.get_custom_for_user = AsyncMock(return_value=stored)
        repository.update = AsyncMock(return_value=stored)
        with (
            patch(f"{_CRUD}.integration_repository", repository),
            patch(f"{_CRUD}._move_to_new_server", AsyncMock(return_value=stored)) as move,
            patch(
                f"{_CRUD}.user_integration_repository.user_ids_with_integration",
                AsyncMock(return_value=[]),
            ),
        ):
            await update_custom_integration(USER_ID, INTEGRATION_ID, edit)

        saved = last_await(move).args[3]
        assert saved.mcp_config is not None
        assert saved.mcp_config.server_url == edit.server_url


def _discovery_with_endpoints(base: str) -> OAuthDiscovery:
    return OAuthDiscovery(
        as_metadata=OAuthMetadata.model_validate(
            {
                "issuer": base,
                "authorization_endpoint": f"{base}/authorize",
                "token_endpoint": f"{base}/token",
                "revocation_endpoint": f"{base}/revoke",
            }
        ),
        resource=PUBLIC_HTTP,
    )


@pytest.mark.unit
class TestAuthorizationServerEndpoints:
    """A refresh token or a token to revoke goes to the authorization server, under the same rule."""

    async def test_a_refresh_never_posts_to_a_public_plain_http_token_endpoint(self) -> None:
        store = AsyncMock()
        store.get_refresh_token = AsyncMock(return_value="refresh-tok")
        with patch("app.services.mcp.token_management.mcp_http_client") as http:
            refreshed = await try_refresh_token(
                store,
                INTEGRATION_ID,
                MCPConfig(server_url=PUBLIC_HTTP, client_id="cid"),
                _discovery_with_endpoints("http://93.184.216.34"),
            )

        assert refreshed is False
        http.assert_not_called()
        store.store_oauth_tokens.assert_not_awaited()

    async def test_a_revocation_never_posts_to_a_public_plain_http_endpoint(self) -> None:
        store = AsyncMock()
        store.get_refresh_token = AsyncMock(return_value="refresh-tok")
        store.get_oauth_token = AsyncMock(return_value="access-tok")
        with patch("app.services.mcp.token_management.mcp_http_client") as http:
            await revoke_tokens(
                store,
                INTEGRATION_ID,
                MCPConfig(server_url=PUBLIC_HTTP, client_id="cid"),
                _discovery_with_endpoints("http://93.184.216.34"),
            )

        http.assert_not_called()

    async def test_a_refresh_posts_to_a_lan_token_endpoint(self) -> None:
        store = AsyncMock()
        store.get_refresh_token = AsyncMock(return_value="refresh-tok")
        response = MagicMock(status_code=200)
        response.json.return_value = {"access_token": "new", "token_type": "Bearer"}
        with patch("app.services.mcp.token_management.mcp_http_client") as http:
            client = AsyncMock()
            client.post = AsyncMock(return_value=response)
            http.return_value.__aenter__ = AsyncMock(return_value=client)
            http.return_value.__aexit__ = AsyncMock(return_value=False)
            refreshed = await try_refresh_token(
                store,
                INTEGRATION_ID,
                MCPConfig(server_url=LAN_HTTP, client_id="cid"),
                _discovery_with_endpoints("http://192.168.1.20"),
            )

        assert refreshed is True
        assert last_await(client.post).args[0] == "http://192.168.1.20/token"

    async def _refresh_warning(self, outcome: object) -> tuple[dict[str, object], str]:
        """Run a refresh that fails with outcome; return its one warning's fields and full text."""
        store = AsyncMock()
        store.get_refresh_token = AsyncMock(return_value="refresh-tok")
        with (
            patch("app.services.mcp.token_management.mcp_http_client") as http,
            patch("app.services.mcp.token_management.log.warning") as warning,
        ):
            client = AsyncMock()
            client.post = AsyncMock(side_effect=[outcome])
            http.return_value.__aenter__ = AsyncMock(return_value=client)
            http.return_value.__aexit__ = AsyncMock(return_value=False)
            refreshed = await try_refresh_token(
                store,
                INTEGRATION_ID,
                MCPConfig(server_url=LAN_HTTP, client_id="cid"),
                _discovery_with_endpoints("http://192.168.1.20"),
            )
        assert refreshed is False
        (logged,) = warning.call_args_list
        return dict(logged.kwargs), repr(logged)

    async def test_a_malformed_refresh_response_logs_its_fields_but_never_its_tokens(
        self,
    ) -> None:
        # A validation error quotes its input: this one would carry the new refresh token.
        response = MagicMock(status_code=200)
        response.json.return_value = {
            "refresh_token": "rt-must-not-leak",
            "token_type": "Bearer",
            "expires_in": "soon",
        }

        fields, text = await self._refresh_warning(response)

        assert "rt-must-not-leak" not in text
        assert (fields["error_type"], fields["error"]) == (
            "ValidationError",
            '[{"type":"missing","loc":["access_token"],"msg":"Field required"},'
            '{"type":"int_parsing","loc":["expires_in"],'
            '"msg":"Input should be a valid integer, unable to parse string as an integer"}]',
        )

    async def test_any_other_refresh_failure_logs_its_message(self) -> None:
        fields, _ = await self._refresh_warning(RuntimeError("greenlet_spawn has not been called"))

        assert (fields["error_type"], fields["error"]) == (
            "RuntimeError",
            "greenlet_spawn has not been called",
        )
