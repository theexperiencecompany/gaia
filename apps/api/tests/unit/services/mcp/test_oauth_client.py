"""resolve_oauth_client: the one answer to which OAuth client an MCP integration uses."""

from collections.abc import Iterator
from unittest.mock import AsyncMock, patch

from mcp.shared.auth import OAuthMetadata
import pytest

from app.config.settings import settings
from app.models.mcp_config import DCRClientRegistration, MCPConfig, OAuthDiscovery
from app.services.mcp.credential_cipher import CredentialPurpose
from app.services.mcp.dcr_registration import DCRRegistrationStore
from app.services.mcp.mcp_token_store import MCPTokenStore
from app.services.mcp.oauth_client import OAuthClient, resolve_oauth_client

AUTHORIZE = CredentialPurpose.AUTHORIZE
INTEGRATION_ID = "custom_oauth"
PUBLIC_API = "https://api.gaia.test"


def _discovery(*, metadata_document: bool) -> OAuthDiscovery:
    return OAuthDiscovery(
        as_metadata=OAuthMetadata.model_validate(
            {
                "issuer": "https://auth.mcp.test",
                "authorization_endpoint": "https://auth.mcp.test/authorize",
                "token_endpoint": "https://auth.mcp.test/token",
                "client_id_metadata_document_supported": metadata_document,
            }
        ),
        resource="https://mcp.test/mcp",
    )


def _store() -> AsyncMock:
    store = AsyncMock(spec=MCPTokenStore)
    store.user_id = "user-1"
    return store


@pytest.fixture(autouse=True)
def stored_registration() -> Iterator[AsyncMock]:
    with patch.object(DCRRegistrationStore, "get", AsyncMock(return_value=None)) as get:
        yield get


def _config(**fields: object) -> MCPConfig:
    return MCPConfig.model_validate({"server_url": "https://mcp.test/mcp", **fields})


@pytest.fixture(autouse=True)
def _public_api_base(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "HOST", PUBLIC_API)


@pytest.mark.unit
class TestResolveOAuthClient:
    async def test_configured_credentials_win_without_reading_the_registration(
        self, stored_registration: AsyncMock
    ) -> None:
        stored_registration.return_value = DCRClientRegistration(client_id="dcr-id")
        store = _store()

        client = await resolve_oauth_client(
            store,
            INTEGRATION_ID,
            _config(client_id="cfg-id", client_secret="cfg-secret"),
            _discovery(metadata_document=True),
            AUTHORIZE,
        )

        assert client == OAuthClient("cfg-id", "cfg-secret")
        stored_registration.assert_not_awaited()

    async def test_a_stored_registration_beats_the_metadata_document(
        self, stored_registration: AsyncMock
    ) -> None:
        stored_registration.return_value = DCRClientRegistration(
            client_id="dcr-id", client_secret="dcr-secret"
        )
        store = _store()

        client = await resolve_oauth_client(
            store, INTEGRATION_ID, _config(), _discovery(metadata_document=True), AUTHORIZE
        )

        assert client == OAuthClient("dcr-id", "dcr-secret")
        stored_registration.assert_awaited_once_with(INTEGRATION_ID, AUTHORIZE)

    async def test_the_registration_is_read_for_the_user_the_client_is_resolved_for(self) -> None:
        with patch("app.services.mcp.oauth_client.DCRRegistrationStore") as registrations:
            registrations.return_value.get = AsyncMock(
                return_value=DCRClientRegistration(client_id="dcr-id")
            )
            await resolve_oauth_client(
                _store(), INTEGRATION_ID, _config(), _discovery(metadata_document=True), AUTHORIZE
            )

        registrations.assert_called_once_with("user-1")

    async def test_the_metadata_document_url_is_a_public_client(self) -> None:
        client = await resolve_oauth_client(
            _store(), INTEGRATION_ID, _config(), _discovery(metadata_document=True), AUTHORIZE
        )

        assert client == OAuthClient(f"{PUBLIC_API}/api/v1/oauth/client-metadata.json", None)

    async def test_no_client_when_the_server_does_not_accept_metadata_documents(self) -> None:
        client = await resolve_oauth_client(
            _store(), INTEGRATION_ID, _config(), _discovery(metadata_document=False), AUTHORIZE
        )

        assert client is None

    @pytest.mark.parametrize(
        "host",
        [
            "http://localhost:8000",
            "https://localhost:8000",
            "http://0.0.0.0:8000",
            "http://[::]:8000",
            "http://api.gaia.test",
        ],
    )
    async def test_an_api_no_authorization_server_can_fetch_never_offers_its_metadata_document(
        self, monkeypatch: pytest.MonkeyPatch, host: str
    ) -> None:
        monkeypatch.setattr(settings, "HOST", host)

        client = await resolve_oauth_client(
            _store(), INTEGRATION_ID, _config(), _discovery(metadata_document=True), AUTHORIZE
        )

        assert client is None
