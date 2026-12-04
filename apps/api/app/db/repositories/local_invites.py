"""Repository for the auth_invites table: single-use self-host invite links.

Global, not user-scoped: an invite is redeemed by someone who has no account yet. Redemption is
one conditional UPDATE on the token digest, so two signups presenting the same link cannot both
win it.
"""

from datetime import datetime

from sqlalchemy import ColumnElement

from app.db.repositories.postgres_base import DESCENDING, PostgresRepository
from app.db.tables.identity import LocalInviteRow
from app.models.auth_models import LocalInviteDocument, LocalInviteUpdate


def _live(now: datetime) -> list[ColumnElement[bool]]:
    return [
        LocalInviteRow.used_at.is_(None),
        LocalInviteRow.revoked_at.is_(None),
        LocalInviteRow.expires_at > now,
    ]


class LocalInvitesRepository(PostgresRepository[LocalInviteDocument, LocalInviteUpdate]):
    table = LocalInviteRow
    document_model = LocalInviteDocument
    update_model = LocalInviteUpdate
    uses_object_id = True

    async def list_pending(self, now: datetime) -> list[LocalInviteDocument]:
        """Invites that can still be redeemed, newest first."""
        return await self._find(*_live(now), sort=[("created_at", DESCENDING)])

    async def find_redeemable(self, token_hash: str, now: datetime) -> LocalInviteDocument | None:
        """Look up a live invite without spending it; None when unknown, used, revoked or expired."""
        return await self._find_one(LocalInviteRow.token_hash == token_hash, *_live(now))

    async def redeem(
        self, token_hash: str, now: datetime, used_by: str
    ) -> LocalInviteDocument | None:
        """Mark a live invite used by an account; None when unknown, used, revoked or expired."""
        return await self._update_one(
            LocalInviteUpdate(used_at=now, used_by=used_by),
            LocalInviteRow.token_hash == token_hash,
            *_live(now),
        )

    async def revoke(self, invite_id: str, now: datetime) -> bool:
        """Revoke an unused invite; False when it does not exist or was already used or revoked."""
        revoked = await self._update_one(
            LocalInviteUpdate(revoked_at=now),
            self._identity_is(invite_id),
            LocalInviteRow.used_at.is_(None),
            LocalInviteRow.revoked_at.is_(None),
        )
        return revoked is not None


local_invites_repository = LocalInvitesRepository()
