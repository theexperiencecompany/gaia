"""Repository for the pending_brief_items table.

One row per finished brief-delivery workflow run or tracked todo run, waiting for the user's
next brief. Written once; the brief reads the items oldest first and clears the ones it
carried once it has gone out. Rows older than 30 days are purged (app/db/retention.py).
"""

from app.db.repositories.postgres_base import UserScopedPostgresRepository
from app.db.tables.briefings import PendingBriefItemRow
from app.models.brief_models import PendingBriefItemDocument, PendingBriefItemUpdate


class PendingBriefItemsRepository(
    UserScopedPostgresRepository[PendingBriefItemDocument, PendingBriefItemUpdate]
):
    table = PendingBriefItemRow
    document_model = PendingBriefItemDocument
    update_model = PendingBriefItemUpdate
    uses_object_id = True

    async def consume(self, user_id: str, item_ids: list[str]) -> int:
        """Clear the items a delivered brief carried; return how many were cleared."""
        return await self._delete_where(
            self._owned_by(user_id), PendingBriefItemRow.id.in_(item_ids)
        )


pending_brief_items_repository = PendingBriefItemsRepository()
