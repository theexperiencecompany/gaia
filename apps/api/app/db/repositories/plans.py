"""Repository for the subscription_plans table: the global plan catalogue.

Global, keyed by the row id. Seeded by scripts/payment_setup.py and read-only in the app. The
plan-list cache in the payment service (a non-entity Redis cache of PlanResponse shapes) stays
where it is, so this repository holds no policy.
"""

from app.db.repositories.postgres_base import ASCENDING, PostgresRepository
from app.db.tables.billing import SubscriptionPlanRow
from app.models.payment_models import PlanDocument, PlanDuration, PlanUpdate


class PlansRepository(PostgresRepository[PlanDocument, PlanUpdate]):
    table = SubscriptionPlanRow
    document_model = PlanDocument
    update_model = PlanUpdate
    blank_is_null = frozenset(("dodo_product_id",))
    uses_object_id = True

    async def list_plans(self, *, active_only: bool = True) -> list[PlanDocument]:
        """All plans (or only active ones), cheapest first."""
        where = (SubscriptionPlanRow.is_active.is_(True),) if active_only else ()
        return await self._find(*where, sort=[("amount", ASCENDING)])

    async def get_by_name_and_duration(
        self, name: str, duration: PlanDuration
    ) -> PlanDocument | None:
        """Return the catalogue row the seed script reconciles: one per (name, duration)."""
        return await self._find_one(
            SubscriptionPlanRow.name == name, SubscriptionPlanRow.duration == duration.value
        )


plan_repository = PlansRepository()
