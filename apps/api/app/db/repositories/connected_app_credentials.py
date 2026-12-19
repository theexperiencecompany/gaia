"""Repository for connected_app_credentials: each device's rotating refresh credential under a grant.

Global, since a token exchange presents only the credential and no user is in scope. Every
finder filters on an indexed hash column, the primary key or the grant key.
"""

from datetime import datetime
from typing import Final

from app.db.repositories.postgres_base import PostgresRepository
from app.db.tables.connected_apps import ConnectedAppCredentialRow
from app.models.connected_app_models import (
    ConnectedAppCredentialDocument,
    ConnectedAppCredentialUpdate,
    ConnectedAppGrantStatus,
    ConnectedAppScope,
)

_ACTIVE: Final = ConnectedAppCredentialRow.status == ConnectedAppGrantStatus.ACTIVE.value


class ConnectedAppCredentialsRepository(
    PostgresRepository[ConnectedAppCredentialDocument, ConnectedAppCredentialUpdate]
):
    table = ConnectedAppCredentialRow
    document_model = ConnectedAppCredentialDocument
    update_model = ConnectedAppCredentialUpdate
    uses_object_id = True

    async def rotate(
        self, current_hash: str, new_hash: str, *, at: datetime
    ) -> ConnectedAppCredentialDocument | None:
        """Swap an active credential's current hash for new_hash in one guarded UPDATE; None when none qualified.

        The row lock makes a concurrent rotation of the same hash wait for this one's commit
        and then match nothing.
        """
        return await self._update_one(
            ConnectedAppCredentialUpdate(
                previous_refresh_token_hash=current_hash,
                refresh_token_hash=new_hash,
                last_seen_at=at,
            ),
            ConnectedAppCredentialRow.refresh_token_hash == current_hash,
            _ACTIVE,
        )

    async def find_by_refresh_hash(self, token_hash: str) -> ConnectedAppCredentialDocument | None:
        return await self._find_one(ConnectedAppCredentialRow.refresh_token_hash == token_hash)

    async def find_by_previous_hash(self, token_hash: str) -> ConnectedAppCredentialDocument | None:
        return await self._find_one(
            ConnectedAppCredentialRow.previous_refresh_token_hash == token_hash
        )

    async def revoke(self, credential_id: str) -> ConnectedAppCredentialDocument | None:
        """End one active credential; None when it was not active."""
        return await self._apply_update(
            credential_id,
            ConnectedAppCredentialUpdate(status=ConnectedAppGrantStatus.REVOKED),
            _ACTIVE,
        )

    async def has_active_under(self, grant_id: str) -> bool:
        return await self._exists(ConnectedAppCredentialRow.grant_id == grant_id, _ACTIVE)

    async def narrow_all_under(self, grant_id: str, scopes: list[ConnectedAppScope]) -> int:
        """Set every credential of the grant to scopes, so no device keeps write after Settings drops it."""
        return await self._rowcount(
            self._update_statement(
                ConnectedAppCredentialUpdate(scopes=scopes),
                ConnectedAppCredentialRow.grant_id == grant_id,
            )
        )


connected_app_credential_repository = ConnectedAppCredentialsRepository()
