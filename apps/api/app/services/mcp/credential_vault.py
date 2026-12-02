"""The MCP credential row: which row, which column, and what a row that did not open becomes."""

from sqlalchemy import Select, select

from app.db.postgresql import get_db_session
from app.models.db_oauth import MCPCredential, MCPCredentialStatus
from app.services.envelope.cipher import (
    CredentialCell,
    CredentialColumn,
    CredentialPurpose,
    CredentialUnreadableError,
    UnreadableReason,
)
from app.services.envelope.sealing import audited_open, seal

# What a row whose credential did not open says; the reason is in the audit record and the log.
UNREADABLE_CREDENTIAL_MESSAGE = (
    "The stored credential could not be decrypted; reconnect to replace it"
)


def credential_row(user_id: str, integration_id: str) -> Select[tuple[MCPCredential]]:
    return select(MCPCredential).where(
        MCPCredential.user_id == user_id,
        MCPCredential.integration_id == integration_id,
    )


def stored_value(cred: MCPCredential, column: CredentialColumn) -> str | None:
    match column:
        case CredentialColumn.ACCESS_TOKEN:
            return cred.access_token
        case CredentialColumn.REFRESH_TOKEN:
            return cred.refresh_token
        case CredentialColumn.CREDENTIAL:
            return cred.credential
        case CredentialColumn.CLIENT_REGISTRATION:
            return cred.client_registration


def mark_errored(cred: MCPCredential) -> None:
    """Take a row out of use: every reader treats an errored row as no connection."""
    cred.status = MCPCredentialStatus.ERROR
    cred.error_message = UNREADABLE_CREDENTIAL_MESSAGE


def is_damaged(error: CredentialUnreadableError) -> bool:
    """Whether the stored value itself is bad; any other reason is the key setup or the row's binding."""
    return error.reason == UnreadableReason.MALFORMED


class CredentialVault:
    """One user's MCP credential cells: seal on write, audited open on read, mark a damaged value."""

    def __init__(self, user_id: str):
        self.user_id = user_id

    def cell(self, integration_id: str, column: CredentialColumn) -> CredentialCell:
        return CredentialCell(user_id=self.user_id, integration_id=integration_id, column=column)

    async def seal(self, integration_id: str, column: CredentialColumn, plaintext: str) -> str:
        return await seal(self.cell(integration_id, column), plaintext)

    async def read(
        self, cred: MCPCredential, column: CredentialColumn, purpose: CredentialPurpose
    ) -> str | None:
        """Open one column of a row; a damaged value marks the row errored, any unreadable one raises."""
        stored = stored_value(cred, column)
        if not stored:
            return None
        cell = self.cell(cred.integration_id, column)
        try:
            return await audited_open(cell, stored, purpose)
        except CredentialUnreadableError as e:
            if is_damaged(e):
                await self.mark_unreadable(cell, stored)
            raise

    async def mark_unreadable(self, cell: CredentialCell, stored: str) -> None:
        async with get_db_session() as session:
            cred = (
                await session.execute(credential_row(self.user_id, cell.integration_id))
            ).scalar_one_or_none()
            # A save since the read replaced the value, and the new one is not in question.
            if cred is None or stored_value(cred, cell.column) != stored:
                return
            mark_errored(cred)
            await session.commit()
