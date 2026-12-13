"""Repository for the subscriptions collection.

Global (webhook updates key on dodo_subscription_id with no user in scope) —
user_id is a plain field with named finders. Identity is Mongo's _id so
the status endpoint keeps returning the same id it always did; the Dodo-keyed
paths are named methods. updated_at is snake_case, so the base stamps it on
every write automatically.
"""

from datetime import datetime

from app.db.repositories.base import MongoRepository
from app.models.payment_models import SubscriptionDocument, SubscriptionUpdate


class SubscriptionsRepository(MongoRepository[SubscriptionDocument, SubscriptionUpdate]):
    collection_name = "subscriptions"
    document_model = SubscriptionDocument
    update_model = SubscriptionUpdate
    uses_object_id = True

    async def get_active_for_user(self, user_id: str) -> SubscriptionDocument | None:
        return await self._find_one({"user_id": user_id, "status": "active"})

    async def active_user_ids(self) -> list[str]:
        """Every user id with an active subscription: the scan set of a sweep over paying users."""
        return await self._distinct("user_id", {"status": "active"})

    async def get_latest_active_for_user(self, user_id: str) -> SubscriptionDocument | None:
        found = await self._find(
            {"user_id": user_id, "status": "active"}, sort=[("created_at", -1)], limit=1
        )
        return found[0] if found else None

    async def get_latest_for_user(self, user_id: str) -> SubscriptionDocument | None:
        """Newest subscription in any status. Index: (user_id, created_at)."""
        found = await self._find({"user_id": user_id}, sort=[("created_at", -1)], limit=1)
        return found[0] if found else None

    async def list_for_user(self, user_id: str) -> list[SubscriptionDocument]:
        """Every subscription this user has ever had, newest first.

        Not filtered by status: payment history must still show the charges from a
        subscription that has since been cancelled or expired.
        """
        return await self._find({"user_id": user_id}, sort=[("created_at", -1)])

    async def has_any_for_user(self, user_id: str) -> bool:
        """Whether this user has ever had a subscription, in any status.

        Distinguishes a lapsed subscriber from someone who has never paid — the
        paywall shows different copy for each.
        """
        return await self._find_one({"user_id": user_id}) is not None

    async def delete_all_for_user(self, user_id: str) -> int:
        """Drop every subscription record of one user, any status; returns the count.

        The local reset tool's way back to the paywall. Nothing in the product
        calls this: a real cancellation keeps its history."""
        return await self._delete_many({"user_id": user_id})

    async def get_by_dodo_id(self, dodo_subscription_id: str) -> SubscriptionDocument | None:
        return await self._find_one({"dodo_subscription_id": dodo_subscription_id})

    async def apply_update_by_dodo_id(
        self,
        dodo_subscription_id: str,
        update: SubscriptionUpdate,
        *,
        if_not_newer_than: datetime,
    ) -> bool:
        """Apply a $set patch to the subscription with this Dodo id, returning whether one matched.

        Only the fields the caller actually set are written (exclude_unset), so
        an untouched field is never overwritten with its default. if_not_newer_than
        is part of the filter: the write lands only while the stored last_event_at
        is no newer, so False also means a newer event applied in between.
        """
        set_fields = update.model_dump(exclude_unset=True)
        if not set_fields:
            return False
        updated = await self._apply_raw_update(
            {"dodo_subscription_id": dodo_subscription_id},
            {"$set": set_fields},
            # A row that has never carried an event (created before the field
            # existed) has nothing to be older than, so it always qualifies.
            extra_filter={
                "$or": [
                    {"last_event_at": None},
                    {"last_event_at": {"$lte": if_not_newer_than}},
                ]
            },
            return_document=False,
        )
        return updated is not None


subscription_repository = SubscriptionsRepository()
