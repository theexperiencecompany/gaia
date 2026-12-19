"""Repository for the processed_webhooks table: webhook idempotency.

Global, addressed by the business webhook_id, which is UNIQUE. A delivery is claimed by
inserting its row before any handler runs, so two deliveries of the same id can never both act.
The claim is part of the caller's unit of work: it commits with the handler's writes, or rolls
back with them, so a crash between claim and write leaves nothing claimed.
"""

from datetime import UTC, datetime

from sqlalchemy import select, update as sql_update

from app.constants.payments import CLAIMED_STATUS
from app.db.repositories.postgres_base import PostgresRepository
from app.db.tables.billing import ProcessedWebhookRow
from app.db.tables.identity import UserRow
from app.models.payment_models import ProcessedWebhookDocument, ProcessedWebhookUpdate


class ProcessedWebhooksRepository(
    PostgresRepository[ProcessedWebhookDocument, ProcessedWebhookUpdate]
):
    table = ProcessedWebhookRow
    document_model = ProcessedWebhookDocument
    update_model = ProcessedWebhookUpdate
    uses_object_id = True
    identity_field = "webhook_id"

    async def claim(self, webhook_id: str, *, event_type: str) -> bool:
        """Take ownership of a delivery before handling it; False when another delivery already owns it.

        INSERT ... ON CONFLICT DO NOTHING RETURNING: a racing claim of the same id waits on the
        first one's transaction, then sees its row (False) if it committed, or inserts (True)
        if it rolled back.
        """
        document = ProcessedWebhookDocument(
            webhook_id=webhook_id,
            event_type=event_type,
            status=CLAIMED_STATUS,
            processed_at=datetime.now(UTC),
        )
        # pragma: no mutate start — webhook_id is the only unique key, so the conflict target is implied
        statement = (
            self._insert_statement(document)
            .on_conflict_do_nothing(index_elements=[ProcessedWebhookRow.webhook_id])
            .returning(*self._document_columns())
        )
        # pragma: no mutate end
        return await self._one(statement) is not None

    async def record_outcome(self, webhook_id: str, outcome: ProcessedWebhookUpdate) -> None:
        """Write the handler's result onto the claim.

        The paying user is kept only while their account exists: a payer deleted before the
        delivery landed must not turn a recorded payment into a foreign-key failure.
        """
        values = self._set_values(outcome)
        if outcome.user_id is not None:
            values["user_id"] = (
                select(UserRow.id).where(UserRow.id == outcome.user_id).scalar_subquery()
            )
        await self._rowcount(
            sql_update(ProcessedWebhookRow)
            .where(ProcessedWebhookRow.webhook_id == webhook_id)
            .values(values)
        )


processed_webhook_repository = ProcessedWebhooksRepository()
