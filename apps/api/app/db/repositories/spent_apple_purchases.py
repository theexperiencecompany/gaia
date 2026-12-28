"""Repository for spent_apple_purchases: the Apple purchases no account may be given Pro for again."""

from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import Insert, insert as pg_insert

from app.constants.db import APPLE_PURCHASE_LOCK_CLASS
from app.db.repositories.postgres_base import PostgresRepository
from app.db.tables.billing import SpentApplePurchaseRow, SubscriptionRow
from app.db.unit_of_work import current_unit
from app.models.payment_models import SpentApplePurchaseDocument, SpentApplePurchaseUpdate


class SpentApplePurchasesRepository(
    PostgresRepository[SpentApplePurchaseDocument, SpentApplePurchaseUpdate]
):
    table = SpentApplePurchaseRow
    document_model = SpentApplePurchaseDocument
    update_model = SpentApplePurchaseUpdate
    uses_object_id = False
    identity_field = "original_transaction_id"

    async def lock(self, original_transaction_id: str) -> None:
        """Hold the purchase until the open unit ends, so reports of it are taken one at a time.

        Taken before reading what is known of it: no row need exist yet, so no row lock can do this.
        """
        current_unit()
        await self._scalars(
            select(
                func.pg_advisory_xact_lock(
                    APPLE_PURCHASE_LOCK_CLASS, func.hashtext(original_transaction_id)
                )
            )
        )

    async def spend(self, original_transaction_id: str, period_start: datetime) -> None:
        """Mark the purchase spent up to the period that began at period_start."""
        await self._keep_latest(
            pg_insert(SpentApplePurchaseRow).values(
                original_transaction_id=original_transaction_id, period_start=period_start
            )
        )

    async def spend_all_of(self, user_id: str) -> None:
        """Mark every Apple purchase the user holds spent, up to the period it is in."""
        held = select(
            SubscriptionRow.apple_original_transaction_id,
            func.coalesce(SubscriptionRow.previous_billing_date, func.now()),
        ).where(
            SubscriptionRow.user_id == user_id,
            SubscriptionRow.apple_original_transaction_id.is_not(None),
        )
        await self._keep_latest(
            pg_insert(SpentApplePurchaseRow).from_select(
                [SpentApplePurchaseRow.original_transaction_id, SpentApplePurchaseRow.period_start],
                held,
            )
        )

    async def is_spent(self, original_transaction_id: str, period_start: datetime) -> bool:
        """Whether the purchase's period that began at period_start, or a later one, is spent."""
        return await self._exists(
            SpentApplePurchaseRow.original_transaction_id == original_transaction_id,
            SpentApplePurchaseRow.period_start >= period_start,
        )

    async def _keep_latest(self, spent: Insert) -> None:
        """Write the rows; a purchase already there keeps the later of the two periods."""
        await self._rowcount(
            spent.on_conflict_do_update(
                index_elements=[SpentApplePurchaseRow.original_transaction_id],
                set_={
                    "period_start": func.greatest(
                        SpentApplePurchaseRow.period_start, spent.excluded.period_start
                    )
                },
            )
        )


spent_apple_purchase_repository = SpentApplePurchasesRepository()
