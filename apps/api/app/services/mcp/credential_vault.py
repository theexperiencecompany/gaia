"""Audited open, seal and mark of the sealed columns of MCP credential rows."""

from typing import Protocol

from app.config.settings import settings
from app.constants.log_tags import LogTag
from app.db.repositories.mcp_credentials import mcp_credentials_repository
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


def _key_ring() -> KeyRing:
    return KeyRing.from_settings(
        settings.MCP_ENCRYPTION_KEY, settings.MCP_ENCRYPTION_KEYS, settings.MCP_ENCRYPTION_KEY_ID
    )


def check_key_ring() -> None:
    """Refuse a malformed key, or a current key id that names none, at boot rather than on a user's connect."""
    if settings.MCP_ENCRYPTION_KEY or settings.MCP_ENCRYPTION_KEYS:
        _key_ring()


class SealedRow(Protocol):
    """A stored credential's sealed columns, as the ORM row and the repository document both hold them."""

    @property
    def integration_id(self) -> str: ...
    @property
    def access_token(self) -> str | None: ...
    @property
    def refresh_token(self) -> str | None: ...
    @property
    def credential(self) -> str | None: ...
    @property
    def client_registration(self) -> str | None: ...


def stored_value(cred: SealedRow, column: CredentialColumn) -> str | None:
    match column:
        case CredentialColumn.ACCESS_TOKEN:
            return cred.access_token
        case CredentialColumn.REFRESH_TOKEN:
            return cred.refresh_token
        case CredentialColumn.CREDENTIAL:
            return cred.credential
        case CredentialColumn.CLIENT_REGISTRATION:
            return cred.client_registration


def is_damaged(error: CredentialUnreadableError) -> bool:
    """Whether the stored value itself is bad; any other reason is the key setup or the row's binding."""
    return error.reason == UnreadableReason.MALFORMED


class CredentialVault:
    """One user's credential cells: seal on write, audited open on read, mark a damaged value."""

    def __init__(self, user_id: str) -> None:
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
        self, cred: SealedRow, column: CredentialColumn, purpose: CredentialPurpose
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
        await mcp_credentials_repository.mark_unreadable(
            self.user_id, cell.integration_id, cell.column.value, stored
        )
