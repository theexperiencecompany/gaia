"""Repository for the processed_webhooks table: webhook idempotency.

Global, addressed by the business webhook_id, which is UNIQUE. A delivery is claimed by
inserting its row before any handler runs, so two deliveries of the same id can never both act.
The claim is part of the caller's unit of work: it commits with the handler's writes, or rolls
back with them, so a crash between claim and write leaves nothing claimed.
"""

from datetime import UTC, datetime

from app.constants.payments import CLAIMED_STATUS
from app.db.repositories.postgres_base import PostgresRepository
from app.db.tables.billing import ProcessedWebhookRow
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
        statement = (
            self._insert_statement(document)
            .on_conflict_do_nothing(index_elements=[ProcessedWebhookRow.webhook_id])
            .returning(*self._document_columns())
        )
        return await self._one(statement) is not None

    async def record_outcome(self, webhook_id: str, outcome: ProcessedWebhookUpdate) -> None:
        """Write the handler's result onto the claim."""
        await self.update(webhook_id, outcome)


processed_webhook_repository = ProcessedWebhooksRepository()
