"""A user's stored connector credential: read only under an approving connect, kept current after a CLI rewrites it."""

from unittest.mock import AsyncMock, patch

from app.constants.integrations import IntegrationStatus
from app.models.connector_auth import ConnectorCredential, KeyCredential, dump_credential
from app.models.integration_models import UserIntegrationDocument
from app.services.connectors.credentials import approved_credential
from tests.connector_factories import make_connector_spec

SECRET = "re_live_9f8e7d6c5b4a3210fedcba"  # pragma: allowlist secret
MODULE = "app.services.connectors.credentials"
OWNER = "507f1f77bcf86cd799439011"
OTHER_USER = "507f1f77bcf86cd799439012"
CONNECTOR_ID = "c0ffee00-0000-4000-8000-000000000009"
CREDENTIAL = KeyCredential(values={"token": SECRET})


class _KeyStore:
    """MCPTokenStore keyed by the user it is opened for, as the real one is."""

    def __init__(self, user_id: str) -> None:
        self.user_id = user_id

    async def get_bearer_token(self, integration_id: str) -> str | None:
        stored = {(OWNER, CONNECTOR_ID): dump_credential(CREDENTIAL)}
        return stored.get((self.user_id, integration_id))


async def _approved_credential_for(
    user_id: str, approved_fingerprint: str
) -> ConnectorCredential | None:
    records = {
        (OWNER, CONNECTOR_ID): UserIntegrationDocument(
            user_id=OWNER,
            integration_id=CONNECTOR_ID,
            status=IntegrationStatus.CONNECTED,
            connector_fingerprint=approved_fingerprint,
        )
    }
    with (
        patch(
            f"{MODULE}.user_integration_repository.get_for_user",
            AsyncMock(side_effect=lambda user, connector: records.get((user, connector))),
        ),
        patch(f"{MODULE}.MCPTokenStore", _KeyStore),
    ):
        return await approved_credential(user_id, CONNECTOR_ID, make_connector_spec("cli"))


async def test_the_credential_comes_back_only_for_the_user_whose_connect_approved_this_spec() -> (
    None
):
    fingerprint = make_connector_spec("cli").trust_fingerprint()

    assert await _approved_credential_for(OWNER, fingerprint) == CREDENTIAL
    assert await _approved_credential_for(OTHER_USER, fingerprint) is None
    assert await _approved_credential_for(OWNER, "fingerprint-of-an-older-spec") is None
