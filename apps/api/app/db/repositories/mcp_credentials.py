"""Repository for mcp_credentials: one sealed credential per user and integration.

Every value arrives and leaves sealed (services/mcp/credential_vault.py). The OAuth grant's own
reads and writes are still in services/mcp/mcp_token_store.py; everything else goes through here,
so it joins the caller's unit_of_work.
"""

from datetime import UTC, datetime

from sqlalchemy import ColumnElement, Select, select, update as sql_update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.db.repositories.postgres_base import UserScopedPostgresRepository
from app.db.tables.oauth import MCPCredential
from app.models.oauth_models import (
    MCPAuthType,
    MCPCredentialDocument,
    MCPCredentialStatus,
    MCPCredentialUpdate,
)

#: What a row whose sealed value did not open says; the reason is in the audit record and the log.
UNREADABLE_CREDENTIAL_MESSAGE = (
    "The stored credential could not be decrypted; reconnect to replace it"
)


def _row_is(user_id: str, integration_id: str) -> tuple[ColumnElement[bool], ColumnElement[bool]]:
    return (MCPCredential.user_id == user_id, MCPCredential.integration_id == integration_id)


def credential_row(user_id: str, integration_id: str) -> Select[tuple[MCPCredential]]:
    return select(MCPCredential).where(*_row_is(user_id, integration_id))


def mark_errored(cred: MCPCredential) -> None:
    """Take a row out of use: every reader treats an errored row as no connection."""
    cred.status = MCPCredentialStatus.ERROR
    cred.error_message = UNREADABLE_CREDENTIAL_MESSAGE


class MCPCredentialsRepository(
    UserScopedPostgresRepository[MCPCredentialDocument, MCPCredentialUpdate]
):
    table = MCPCredential
    document_model = MCPCredentialDocument
    update_model = MCPCredentialUpdate
    uses_object_id = False

    async def get_for_integration(
        self, user_id: str, integration_id: str
    ) -> MCPCredentialDocument | None:
        return await self._find_one(*_row_is(user_id, integration_id))

    async def mark_unreadable(
        self, user_id: str, integration_id: str, column: str, stored: str, *, drop: bool = False
    ) -> None:
        """Take the row out of use while column still holds stored; drop clears the value too.

        A save since the read replaced the value, and the new one is not in question.
        """
        changed: dict[str, object] = {
            "status": MCPCredentialStatus.ERROR,
            "error_message": UNREADABLE_CREDENTIAL_MESSAGE,
        }
        if drop:
            changed[column] = None
        await self._rowcount(
            sql_update(MCPCredential)
            .where(*_row_is(user_id, integration_id), self._column(column) == stored)
            .values(changed)
        )

    async def store_connector_credential(
        self, user_id: str, integration_id: str, sealed: str
    ) -> None:
        """Make sealed the user's one connection to the connector, replacing any credential before."""
        await self._upsert(
            user_id,
            integration_id,
            {
                "auth_type": MCPAuthType.CONNECTOR,
                "status": MCPCredentialStatus.CONNECTED,
                "credential": sealed,
                "access_token": None,  # nosec B105 -- clears the column
                "refresh_token": None,  # nosec B105 -- clears the column
                "token_expires_at": None,  # nosec B105 -- clears the column
                "client_registration": None,
                "error_message": None,
                "connected_at": datetime.now(UTC),
            },
        )

    async def store_registration(self, user_id: str, integration_id: str, sealed: str) -> None:
        """Store a sealed DCR registration, on a pending OAuth row when the user has none yet."""
        await self._upsert(
            user_id,
            integration_id,
            {"client_registration": sealed},
            when_new={"auth_type": MCPAuthType.OAUTH, "status": MCPCredentialStatus.PENDING},
        )

    async def clear_registration(self, user_id: str, integration_id: str) -> bool:
        """Clear the row's DCR registration; False when there was none."""
        cleared = await self._rowcount(
            sql_update(MCPCredential)
            .where(
                *_row_is(user_id, integration_id), MCPCredential.client_registration.is_not(None)
            )
            .values(client_registration=None)
        )
        return cleared > 0

    async def delete_for_integration(self, user_id: str, integration_id: str) -> bool:
        """Delete the user's credential; False when none was stored."""
        return await self._delete_where(*_row_is(user_id, integration_id)) > 0

    async def _upsert(
        self,
        user_id: str,
        integration_id: str,
        values: dict[str, object],
        when_new: dict[str, object] | None = None,
    ) -> None:
        """Set values on the user's row, creating it with when_new too when absent."""
        await self._rowcount(
            pg_insert(MCPCredential)
            .values(user_id=user_id, integration_id=integration_id, **(when_new or {}), **values)
            .on_conflict_do_update(
                index_elements=[MCPCredential.user_id, MCPCredential.integration_id], set_=values
            )
        )


mcp_credentials_repository = MCPCredentialsRepository()
