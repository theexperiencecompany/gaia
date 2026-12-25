"""A user's sealed connector credential: the one connection they hold to a catalog connector."""

from app.constants.log_tags import LogTag
from app.db.repositories.mcp_credentials import mcp_credentials_repository
from app.models.connector_credentials import (
    ConnectorCredential,
    dump_credential,
    load_credential,
)
from app.models.oauth_models import MCPAuthType, MCPCredentialStatus
from app.services.mcp.credential_cipher import CredentialColumn, CredentialPurpose
from app.services.mcp.credential_vault import CredentialVault
from shared.py.wide_events import log


class ConnectorCredentialStore:
    def __init__(self, user_id: str) -> None:
        self.user_id = user_id
        self._vault = CredentialVault(user_id)

    async def get(
        self, integration_id: str, purpose: CredentialPurpose
    ) -> ConnectorCredential | None:
        """Return the credential while its connection stands, else None."""
        cred = await mcp_credentials_repository.get_for_integration(self.user_id, integration_id)
        if (
            cred is None
            or cred.status != MCPCredentialStatus.CONNECTED
            or cred.auth_type != MCPAuthType.CONNECTOR
        ):
            return None
        stored = await self._vault.read(cred, CredentialColumn.CREDENTIAL, purpose)
        return None if stored is None else load_credential(stored)

    async def store(self, integration_id: str, credential: ConnectorCredential) -> None:
        """Store a credential as the user's one connection to the connector, replacing any before."""
        sealed = self._vault.seal(
            integration_id, CredentialColumn.CREDENTIAL, dump_credential(credential)
        )
        await mcp_credentials_repository.store_connector_credential(
            self.user_id, integration_id, sealed
        )
        log.info(f"{LogTag.MCP} Stored connector credential", integration_id=integration_id)
