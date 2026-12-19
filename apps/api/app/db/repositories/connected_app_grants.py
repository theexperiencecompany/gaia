"""Repository for connected_app_grants: what a user has let each outside AI app do on their GAIA."""

from datetime import datetime
from typing import Final

from sqlalchemy import ColumnElement, SQLColumnExpression, func, literal, select, type_coerce

from app.db.repositories.postgres_base import DESCENDING, UserScopedPostgresRepository
from app.db.tables.connected_apps import ConnectedAppGrantRow
from app.models.connected_app_models import (
    ConnectedAppGrantDocument,
    ConnectedAppGrantRevocation,
    ConnectedAppGrantScopes,
    ConnectedAppGrantStatus,
    ConnectedAppRevokeReason,
    ConnectedAppScope,
)
from shared.py.ids import new_object_id

# A literal, not $1: under a cached generic plan Postgres cannot prove status = $1 implies the
# partial unique index's predicate, so that index stops serving the statement after five runs.
GRANT_IS_ACTIVE: Final = ConnectedAppGrantRow.status == literal(
    ConnectedAppGrantStatus.ACTIVE.value, literal_execute=True
)


def _scope_union(
    held: SQLColumnExpression[list[ConnectedAppScope]],
    consented: SQLColumnExpression[list[ConnectedAppScope]],
) -> ColumnElement[list[ConnectedAppScope]]:
    """Every scope of both arrays once, in sorted order, so a concurrent consent's scopes survive the conflict."""
    each = func.unnest(func.array_cat(held, consented)).table_valued("scope").render_derived()
    union = select(each.c.scope).distinct().order_by(each.c.scope)
    return type_coerce(func.array(union.scalar_subquery()), ConnectedAppGrantRow.scopes.type)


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

    async def revoke_idle_for_app(
        self, user_id: str, client_id: str, *, seen_before: datetime, at: datetime
    ) -> list[ConnectedAppGrantDocument]:
        """End the user's active grant to one app when it was last used before seen_before."""
        return await self._revoke(
            ConnectedAppRevokeReason.IDLE,
            at,
            ConnectedAppGrantRow.user_id == user_id,
            ConnectedAppGrantRow.client_id == client_id,
            ConnectedAppGrantRow.last_seen_at < seen_before,
        )

    async def revoke_if_idle(
        self, grant_id: str, *, seen_before: datetime, at: datetime
    ) -> ConnectedAppGrantDocument | None:
        """End an active grant last used before seen_before, as idle; None when it was live or already ended."""
        revoked = await self._revoke(
            ConnectedAppRevokeReason.IDLE,
            at,
            ConnectedAppGrantRow.id == grant_id,
            ConnectedAppGrantRow.last_seen_at < seen_before,
        )
        return revoked[0] if revoked else None

    async def revoke_live(
        self,
        grant_id: str,
        *,
        reason: ConnectedAppRevokeReason,
        seen_since: datetime,
        at: datetime,
        user_id: str | None = None,
    ) -> ConnectedAppGrantDocument | None:
        """End one active grant used since seen_since, pinned to user_id when given; None when none qualified."""
        owner = () if user_id is None else (ConnectedAppGrantRow.user_id == user_id,)
        revoked = await self._revoke(
            reason,
            at,
            ConnectedAppGrantRow.id == grant_id,
            ConnectedAppGrantRow.last_seen_at >= seen_since,
            *owner,
        )
        return revoked[0] if revoked else None

    async def revoke_on_replay(
        self, grant_id: str, *, at: datetime
    ) -> ConnectedAppGrantDocument | None:
        """End an active grant because one of its refresh tokens was replayed, idle or not."""
        revoked = await self._revoke(
            ConnectedAppRevokeReason.REFRESH_REUSE, at, ConnectedAppGrantRow.id == grant_id
        )
        return revoked[0] if revoked else None

    async def active_for_app_locked(
        self, user_id: str, client_id: str
    ) -> ConnectedAppGrantDocument | None:
        """Read and row-lock the user's active grant to one app, so a concurrent consent waits for it."""
        statement = (
            self._document_select()
            .where(
                ConnectedAppGrantRow.user_id == user_id,
                ConnectedAppGrantRow.client_id == client_id,
                GRANT_IS_ACTIVE,
            )
            .with_for_update()
        )
        return await self._one(statement)

    async def lock(self, grant_id: str) -> ConnectedAppGrantDocument | None:
        """Row-lock one grant by id, so a later statement sees every credential a racing consent committed."""
        return await self._one(
            self._document_select().where(ConnectedAppGrantRow.id == grant_id).with_for_update()
        )

    async def upsert_active(
        self, grant: ConnectedAppGrantDocument
    ) -> tuple[ConnectedAppGrantDocument, bool]:
        """Insert the active grant, or add its scopes to the existing one and move its last use; True when it inserted."""
        # Named here, not by the insert, so the returned row tells an insert from a widen.
        candidate = grant.model_copy(update={"id": grant.id or new_object_id()})
        insertion = self._insert_statement(candidate)
        statement = insertion.on_conflict_do_update(
            index_elements=[ConnectedAppGrantRow.user_id, ConnectedAppGrantRow.client_id],
            index_where=GRANT_IS_ACTIVE,
            set_={
                "scopes": _scope_union(ConnectedAppGrantRow.scopes, insertion.excluded.scopes),
                "last_seen_at": insertion.excluded.last_seen_at,
            },
        ).returning(*self._document_columns())
        stored = await self._one(statement)
        if stored is None:
            raise RuntimeError("connected_app_grants upsert returned no row")
        return stored, stored.id == candidate.id

    async def live_for_user(
        self,
        user_id: str,
        *,
        seen_since: datetime,
        grant_id: str | None = None,
        client_id: str | None = None,
    ) -> list[ConnectedAppGrantDocument]:
        """List the user's active grants used since seen_since, newest first, optionally for one grant or app."""
        where = [
            ConnectedAppGrantRow.user_id == user_id,
            GRANT_IS_ACTIVE,
            ConnectedAppGrantRow.last_seen_at >= seen_since,
        ]
        if grant_id is not None:
            where.append(ConnectedAppGrantRow.id == grant_id)
        if client_id is not None:
            where.append(ConnectedAppGrantRow.client_id == client_id)
        return await self._find(*where, sort=[("created_at", DESCENDING)])

    async def touch(self, grant_id: str, at: datetime) -> None:
        """Record a use of the grant, which the idle expiry reads."""
        await self._update_one(
            ConnectedAppGrantScopes(last_seen_at=at), ConnectedAppGrantRow.id == grant_id
        )

    async def set_scopes(
        self, grant_id: str, scopes: list[ConnectedAppScope]
    ) -> ConnectedAppGrantDocument | None:
        return await self._update_one(
            ConnectedAppGrantScopes(scopes=scopes),
            ConnectedAppGrantRow.id == grant_id,
            GRANT_IS_ACTIVE,
        )

    async def _revoke(
        self, reason: ConnectedAppRevokeReason, at: datetime, *where: ColumnElement[bool]
    ) -> list[ConnectedAppGrantDocument]:
        revocation = ConnectedAppGrantRevocation(
            status=ConnectedAppGrantStatus.REVOKED, revoked_at=at, revoke_reason=reason
        )
        return await self._all(self._update_statement(revocation, GRANT_IS_ACTIVE, *where))

    async def get_any(self, grant_id: str) -> ConnectedAppGrantDocument | None:
        """Read a grant by id with no user in scope: the token exchange presents only a credential."""
        return await self._read_entity(grant_id, None)


connected_app_grant_repository = ConnectedAppGrantsRepository()
