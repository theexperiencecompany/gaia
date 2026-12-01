"""Seal under the owner's data key, and open with an audit record: for MCP credential rows and vault items."""

from sqlalchemy import Select, select

from app.config.settings import settings
from app.constants.log_tags import LogTag
from app.db.postgresql import get_db_session
from app.models.db_oauth import MCPCredential, MCPCredentialStatus
from app.services.envelope.data_keys import data_key
from app.services.mcp.credential_cipher import (
    CredentialCell,
    CredentialColumn,
    CredentialPurpose,
    CredentialUnreadableError,
    KeyRing,
    Opened,
    SealedCell,
    UnreadableReason,
    is_sealed,
)
from app.services.mcp.credential_legacy import open_legacy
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


async def seal(cell: SealedCell, plaintext: str) -> str:
    """Seal plaintext to its cell under the owner's data key."""
    return (await data_key(cell.user_id)).seal(cell, plaintext)


async def _open(cell: SealedCell, stored: str) -> Opened:
    if is_sealed(stored):
        return (await data_key(cell.user_id)).open(cell, stored)
    if isinstance(cell, CredentialCell):
        return open_legacy(_key_ring(), cell, stored)
    raise CredentialUnreadableError(cell, UnreadableReason.MALFORMED)


async def audited_open(
    cell: SealedCell, stored: str, purpose: CredentialPurpose, **context: str
) -> str:
    """Open a stored value and audit the read (who, what, why, plus context); an unreadable one raises."""
    fields = {**cell.audit_fields(), **context}
    try:
        opened = await _open(cell, stored)
    except CredentialUnreadableError as e:
        log.audit(
            CREDENTIAL_OPENED_AUDIT,
            actor=cell.user_id,
            purpose=purpose,
            outcome=e.reason,
            **fields,
        )
        log.error(
            f"{LogTag.MCP} Stored credential did not open",
            reason=e.reason,
            error_type=type(e).__name__,
            **fields,
        )
        raise
    log.audit(
        CREDENTIAL_OPENED_AUDIT,
        actor=cell.user_id,
        purpose=purpose,
        outcome=CREDENTIAL_OPENED_OK,
        format=opened.format,
        key_id=opened.key_id,
        **fields,
    )
    return opened.plaintext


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
