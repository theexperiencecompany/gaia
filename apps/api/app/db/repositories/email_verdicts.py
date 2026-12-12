"""Repository for the email_verdicts table: one JEV verdict per user and Gmail message.

Keyed by the business (user_id, message_id) pair (UNIQUE); a verdict expires 48h after it was
last asked (app/db/retention.py).
"""

from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.constants.desk_buckets import DeskBucket
from app.db.repositories.postgres_base import UserScopedPostgresRepository
from app.db.tables.briefings import EmailVerdictRow
from app.models.email_verdict_models import EmailVerdictDocument, EmailVerdictUpdate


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
        kept = {**fields, "created_at": func.now()}
        statement = pg_insert(EmailVerdictRow).values(
            user_id=verdict.user_id, message_id=verdict.message_id, **kept
        )
        await self._rowcount(
            statement.on_conflict_do_update(
                index_elements=[EmailVerdictRow.user_id, EmailVerdictRow.message_id], set_=kept
            )
        )

    async def count_by_bucket_since(
        self, user_id: str, *, since: datetime
    ) -> dict[DeskBucket, int]:
        """Return how many of the user's verdicts last asked at or after since (UTC) landed in each bucket."""
        # pragma: no mutate start — the count is read back through the label object, not its name
        count = func.count().label("count")
        # pragma: no mutate end
        rows = await self._rows(
            select(EmailVerdictRow.bucket, count)
            .where(
                EmailVerdictRow.user_id == user_id,
                EmailVerdictRow.created_at >= since,
                EmailVerdictRow.bucket.is_not(None),
            )
            .group_by(EmailVerdictRow.bucket)
        )
        return {DeskBucket(row[EmailVerdictRow.__table__.c.bucket]): row[count] for row in rows}


email_verdict_repository = EmailVerdictsRepository()
