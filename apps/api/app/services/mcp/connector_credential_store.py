"""A user's sealed connector credential: the one connection they hold to a catalog connector."""

from datetime import UTC, datetime

from app.constants.log_tags import LogTag
from app.db.postgresql import get_db_session
from app.models.connector_credentials import (
    ConnectorCredential,
    dump_credential,
    load_credential,
)
from app.models.db_oauth import MCPAuthType, MCPCredential, MCPCredentialStatus
from app.services.envelope.cipher import CredentialColumn, CredentialPurpose
from app.services.mcp.credential_vault import CredentialVault, credential_row
from shared.py.wide_events import log


class ConnectorCredentialStore:
    def __init__(self, user_id: str):
        self.user_id = user_id
        self._vault = CredentialVault(user_id)

    async def get(
        self, integration_id: str, purpose: CredentialPurpose
    ) -> ConnectorCredential | None:
        """Return the credential while its connection stands, else None."""
        async with get_db_session() as session:
            cred = (
                await session.execute(credential_row(self.user_id, integration_id))
            ).scalar_one_or_none()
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
        sealed = await self._vault.seal(
            integration_id, CredentialColumn.CREDENTIAL, dump_credential(credential)
        )
        async with get_db_session() as session:
            cred = (
                await session.execute(credential_row(self.user_id, integration_id))
            ).scalar_one_or_none()
            if cred is None:
                cred = MCPCredential(user_id=self.user_id, integration_id=integration_id)
            cred.auth_type = MCPAuthType.CONNECTOR
            cred.credential = sealed
            cred.access_token = None
            cred.refresh_token = None
            cred.token_expires_at = None
            cred.status = MCPCredentialStatus.CONNECTED
            cred.connected_at = datetime.now(UTC)
            cred.error_message = None
            session.add(cred)
            await session.commit()
        log.info(f"{LogTag.MCP} Stored connector credential", integration_id=integration_id)
