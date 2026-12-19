"""Repository for connected_app_grants: what a user has let each outside AI app do on their GAIA."""

from datetime import datetime
from typing import Final

from sqlalchemy import ColumnElement, literal

from app.db.repositories.postgres_base import UserScopedPostgresRepository
from app.db.tables.connected_apps import ConnectedAppGrantRow
from app.models.connected_app_models import (
    ConnectedAppGrantDocument,
    ConnectedAppGrantRevocation,
    ConnectedAppGrantStatus,
    ConnectedAppRevokeReason,
)

# A literal, not $1: under a cached generic plan Postgres cannot prove status = $1 implies the
# partial unique index's predicate, so that index stops serving the statement after five runs.
_IS_ACTIVE: Final = ConnectedAppGrantRow.status == literal(
    ConnectedAppGrantStatus.ACTIVE.value, literal_execute=True
)


class ConnectedAppGrantsRepository(
    UserScopedPostgresRepository[ConnectedAppGrantDocument, ConnectedAppGrantRevocation]
):
    table = ConnectedAppGrantRow
    document_model = ConnectedAppGrantDocument
    update_model = ConnectedAppGrantRevocation
    uses_object_id = True

    async def revoke_seen_since(
        self,
        user_id: str,
        *,
        seen_since: datetime,
        reason: ConnectedAppRevokeReason,
        at: datetime,
    ) -> list[ConnectedAppGrantDocument]:
        """End every active grant of the user used since seen_since; returns the grants it ended."""
        return await self._revoke(
            reason,
            at,
            ConnectedAppGrantRow.user_id == user_id,
            ConnectedAppGrantRow.last_seen_at >= seen_since,
        )

    async def _revoke(
        self, reason: ConnectedAppRevokeReason, at: datetime, *where: ColumnElement[bool]
    ) -> list[ConnectedAppGrantDocument]:
        revocation = ConnectedAppGrantRevocation(
            status=ConnectedAppGrantStatus.REVOKED, revoked_at=at, revoke_reason=reason
        )
        return await self._all(self._update_statement(revocation, _IS_ACTIVE, *where))


connected_app_grant_repository = ConnectedAppGrantsRepository()
