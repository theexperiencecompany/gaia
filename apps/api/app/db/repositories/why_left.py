"""Repository for the user_why_left table: one answer link and one answer per user."""

import secrets

from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.db.repositories.errors import RepositoryError
from app.db.repositories.postgres_base import PostgresRepository
from app.db.tables.identity import UserWhyLeftRow
from app.models.nurture_models import WhyLeftDocument, WhyLeftUpdate
from shared.py.analytics.catalog.onboarding import WhyLeftReason

_Row = UserWhyLeftRow

#: 256 bits: the token is the only thing the public answer page checks.
_TOKEN_BYTES = 32  # pragma: no mutate — None means the same 32 to token_urlsafe


class WhyLeftRepository(PostgresRepository[WhyLeftDocument, WhyLeftUpdate]):
    table = UserWhyLeftRow
    document_model = WhyLeftDocument
    update_model = WhyLeftUpdate
    uses_object_id = False
    identity_field = "user_id"

    async def token_for(self, user_id: str) -> str:
        """Return the user's answer token, minting it on first use; repeats return the same one."""
        document = WhyLeftDocument(user_id=user_id, token=secrets.token_urlsafe(_TOKEN_BYTES))
        inserted = pg_insert(_Row).values(self._insert_values(document))
        # A no-op update, so RETURNING yields the stored row whether or not this call made it.
        statement = inserted.on_conflict_do_update(
            index_elements=[_Row.user_id], set_={"user_id": inserted.excluded.user_id}
        ).returning(*self._document_columns())
        stored = await self._one(statement)
        if stored is None:
            raise RepositoryError(f"no answer token for user {user_id!r}")
        return stored.token

    async def get_by_token(self, token: str) -> WhyLeftDocument | None:
        return await self._find_one(_Row.token == token)

    async def record_answer(self, token: str, reason: WhyLeftReason) -> str | None:
        """Write the first answer; return its user id, or None when the token is unknown or answered."""
        answered = await self._update_one(
            WhyLeftUpdate(reason=reason), _Row.token == token, _Row.reason.is_(None)
        )
        return None if answered is None else answered.user_id


why_left_repository = WhyLeftRepository()
