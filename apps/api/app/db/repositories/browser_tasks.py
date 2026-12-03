"""Provide the repository for the browser_tasks collection, one record per finished browser task.

Written once when a browser task ends (any outcome) and read back for the user's
browser history in settings. No cache: the history view is read on demand, not hot.
"""

from app.db.repositories.base import UserScopedRepository
from app.models.browser_task_models import BrowserTaskDocument, BrowserTaskUpdate


class BrowserTasksRepository(UserScopedRepository[BrowserTaskDocument, BrowserTaskUpdate]):
    """Persistence for browser task records/history."""

    collection_name = "browser_tasks"
    document_model = BrowserTaskDocument
    update_model = BrowserTaskUpdate
    uses_object_id = True

    async def list_recent_for_user(
        self, user_id: str, *, limit: int = 20
    ) -> list[BrowserTaskDocument]:
        """Return a user's finished browser tasks, most recent first."""
        return await self.list_for_user(user_id, sort=[("created_at", -1)], limit=limit)

    async def latest_in_conversation(
        self, user_id: str, conversation_id: str
    ) -> BrowserTaskDocument | None:
        """Return the newest finished browser task of one of the user's chats, or None before its first."""
        found = await self._find(
            {"user_id": user_id, "conversation_id": conversation_id},
            sort=[("created_at", -1)],
            limit=1,
        )
        return found[0] if found else None


browser_task_repository = BrowserTasksRepository()
