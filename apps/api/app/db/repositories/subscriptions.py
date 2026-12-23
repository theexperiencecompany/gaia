"""Repository for the subscriptions table.

Global (webhook updates key on the seller's id with no user in scope); user_id is a plain
column with named finders. Identity is the row id, so the status endpoint keeps returning the id
it always did; the paths keyed by a seller's id are named methods.
"""

from datetime import datetime

from sqlalchemy import or_

from app.db.repositories.postgres_base import DESCENDING, PostgresRepository
from app.db.tables.billing import SubscriptionRow
from app.models.payment_models import (
    Seller,
    SubscriptionDocument,
    SubscriptionStatus,
    SubscriptionUpdate,
)

_ACTIVE = SubscriptionRow.status == SubscriptionStatus.ACTIVE.value
_SELLER_ID = {
    Seller.DODO: SubscriptionRow.dodo_subscription_id,
    Seller.APPLE: SubscriptionRow.apple_original_transaction_id,
}


class SubscriptionsRepository(PostgresRepository[SubscriptionDocument, SubscriptionUpdate]):
    table = SubscriptionRow
    document_model = SubscriptionDocument
    update_model = SubscriptionUpdate
    uses_object_id = True

    async def list_all(self) -> list[SubscriptionDocument]:
        """Every subscription row, for an operator backfill that reads them all."""
        return await self._find()

    async def get_active_for_user(
        self, user_id: str, *, seller: Seller | None = None
    ) -> SubscriptionDocument | None:
        """Return the newest active subscription, of one seller when given."""
        sold_by = () if seller is None else (_SELLER_ID[seller].is_not(None),)
        return await self._find_one(
            SubscriptionRow.user_id == user_id,
            _ACTIVE,
            *sold_by,
            sort=[("created_at", DESCENDING)],
        )

    async def active_user_ids(self) -> list[str]:
        """Every user id with an active subscription: the scan set of a sweep over paying users."""
        return await self._distinct("user_id", _ACTIVE)

    async def get_latest_active_for_user(self, user_id: str) -> SubscriptionDocument | None:
        return await self._find_one(
            SubscriptionRow.user_id == user_id, _ACTIVE, sort=[("created_at", DESCENDING)]
        )

    async def get_latest_for_user(self, user_id: str) -> SubscriptionDocument | None:
        """Newest subscription in any status. Index: (user_id, created_at)."""
        return await self._find_one(
            SubscriptionRow.user_id == user_id, sort=[("created_at", DESCENDING)]
        )

    async def list_for_user(self, user_id: str) -> list[SubscriptionDocument]:
        """Every subscription this user has ever had, newest first.

        Not filtered by status: payment history must still show the charges from a
        subscription that has since been cancelled or expired.
        """
        return await self._find(
            SubscriptionRow.user_id == user_id, sort=[("created_at", DESCENDING)]
        )

    async def delete_all_for_user(self, user_id: str) -> int:
        """Drop every subscription row of one user, any status; returns the count.

        The local reset tool's way back to the paywall. Nothing in the product calls this:
        a real cancellation keeps its history.
        """
        return await self._delete_where(SubscriptionRow.user_id == user_id)

    async def get_by_seller_id(
        self, seller: Seller, subscription_id: str, *, lock: bool = False
    ) -> SubscriptionDocument | None:
        """Return the subscription; with lock, hold its row until the caller's unit of work ends.

        A second change to a locked subscription waits here, so it decides from what the first left.
        """
        statement = self._document_select().where(_SELLER_ID[seller] == subscription_id)
        return await self._one(statement.with_for_update() if lock else statement)

    async def create_if_absent(self, document: SubscriptionDocument) -> SubscriptionDocument | None:
        """Insert the subscription; None when another writer's row for it is there.

        Waits for an insert of the same subscription still open in another transaction, so None
        means that row is committed and readable.
        """
        return await self._one(
            self._insert_statement(document)
            .on_conflict_do_nothing()
            .returning(*self._document_columns())
        )

    async def apply_update_by_seller_id(
        self,
        seller: Seller,
        subscription_id: str,
        update: SubscriptionUpdate,
        *,
        if_not_newer_than: datetime,
    ) -> bool:
        """Apply update to the subscription with this seller id, returning whether one qualified.

        Only the fields the caller set are written. if_not_newer_than is a condition of the
        UPDATE itself: the write lands only while the stored last_event_at is no newer, so
        False also means a newer event applied in between. A row that has never carried an
        event has nothing to be older than, so it always qualifies.
        """
        if not update.model_fields_set:
            return False
        updated = await self._update_one(
            update,
            _SELLER_ID[seller] == subscription_id,
            or_(
                SubscriptionRow.last_event_at.is_(None),
                SubscriptionRow.last_event_at <= if_not_newer_than,
            ),
        )
        return updated is not None


subscription_repository = SubscriptionsRepository()
