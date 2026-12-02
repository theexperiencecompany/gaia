"""Audited open, seal and mark of the sealed columns of MCP credential rows."""

from sqlalchemy import Select, select

from app.config.settings import settings
from app.constants.log_tags import LogTag
from app.db.postgresql import get_db_session
from app.models.db_oauth import MCPCredential, MCPCredentialStatus
from app.services.mcp.credential_cipher import (
    CredentialCell,
    CredentialColumn,
    CredentialPurpose,
    CredentialUnreadableError,
    KeyRing,
    UnreadableReason,
)
from shared.py.wide_events import log

# One message per opened credential, so the audit trail is one query: outcome names the result.
CREDENTIAL_OPENED_AUDIT = "stored credential opened"
CREDENTIAL_OPENED_OK = "ok"
# What a row whose credential did not open says; the reason is in the audit record and the log.
UNREADABLE_CREDENTIAL_MESSAGE = (
    "The stored credential could not be decrypted; reconnect to replace it"
)


def credential_row(user_id: str, integration_id: str) -> Select[tuple[MCPCredential]]:
    return select(MCPCredential).where(
        MCPCredential.user_id == user_id,
        MCPCredential.integration_id == integration_id,
    )


def _key_ring() -> KeyRing:
    return KeyRing.from_settings(
        settings.MCP_ENCRYPTION_KEY, settings.MCP_ENCRYPTION_KEYS, settings.MCP_ENCRYPTION_KEY_ID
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
    """One user's credential cells: seal on write, audited open on read, mark a damaged value."""

    def __init__(self, user_id: str):
        self.user_id = user_id

    def cell(self, integration_id: str, column: CredentialColumn) -> CredentialCell:
        return CredentialCell(user_id=self.user_id, integration_id=integration_id, column=column)

    def seal(self, integration_id: str, column: CredentialColumn, plaintext: str) -> str:
        return _key_ring().seal(self.cell(integration_id, column), plaintext)

    def open(self, cell: CredentialCell, stored: str, purpose: CredentialPurpose) -> str:
        """Open a stored value and audit the read; an unreadable one is audited, then raises."""
        try:
            opened = _key_ring().open(cell, stored)
        except CredentialUnreadableError as e:
            log.audit(
                CREDENTIAL_OPENED_AUDIT,
                actor=self.user_id,
                integration_id=cell.integration_id,
                column=cell.column,
                purpose=purpose,
                outcome=e.reason,
            )
            log.error(
                f"{LogTag.MCP} Stored credential did not open",
                integration_id=cell.integration_id,
                column=cell.column,
                reason=e.reason,
                error_type=type(e).__name__,
            )
            raise
        log.audit(
            CREDENTIAL_OPENED_AUDIT,
            actor=self.user_id,
            integration_id=cell.integration_id,
            column=cell.column,
            purpose=purpose,
            outcome=CREDENTIAL_OPENED_OK,
            format=opened.format,
            key_id=opened.key_id,
        )
        return opened.plaintext

    async def read(
        self, cred: MCPCredential, column: CredentialColumn, purpose: CredentialPurpose
    ) -> str | None:
        """Open one column of a row; a damaged value marks the row errored, any unreadable one raises."""
        stored = stored_value(cred, column)
        if not stored:
            return None
        cell = self.cell(cred.integration_id, column)
        try:
            return self.open(cell, stored, purpose)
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
