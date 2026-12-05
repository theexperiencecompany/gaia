"""Repository for the email_verdicts table: one JEV verdict per user and Gmail message.

Keyed by the business (user_id, message_id) pair (UNIQUE); a verdict expires 48h after it was
last asked (app/db/retention.py).
"""

from datetime import UTC, datetime

from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.db.repositories.postgres_base import UserScopedPostgresRepository
from app.db.tables.briefings import EmailVerdictRow
from app.models.email_verdict_models import EmailVerdictDocument, EmailVerdictUpdate
from shared.py.ids import new_object_id


class EmailVerdictsRepository(
    UserScopedPostgresRepository[EmailVerdictDocument, EmailVerdictUpdate]
):
    table = EmailVerdictRow
    document_model = EmailVerdictDocument
    update_model = EmailVerdictUpdate
    uses_object_id = True
    identity_field = "message_id"

    async def keep(self, verdict: EmailVerdictDocument) -> None:
        """Store a verdict, replacing any kept for the same message; its 48h start again."""
        fields = self._dump(
            EmailVerdictUpdate(
                answers=verdict.answers, bucket=verdict.bucket, urgency=verdict.urgency
            )
        )
        kept = {**fields, "created_at": datetime.now(UTC)}
        statement = pg_insert(EmailVerdictRow).values(
            id=new_object_id(), user_id=verdict.user_id, message_id=verdict.message_id, **kept
        )
        await self._rowcount(
            statement.on_conflict_do_update(
                index_elements=[EmailVerdictRow.user_id, EmailVerdictRow.message_id], set_=kept
            )
        )

    async def list_since(self, user_id: str, *, since: datetime) -> list[EmailVerdictDocument]:
        """Return the user's verdicts last asked at or after since (UTC)."""
        return await self._find(
            EmailVerdictRow.user_id == user_id, EmailVerdictRow.created_at >= since
        )


email_verdict_repository = EmailVerdictsRepository()
