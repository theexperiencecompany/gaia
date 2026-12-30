"""Provide the repository for the browser_tasks table, one row per finished browser task.

Written once when a browser task ends (any outcome) and read back for the user's browser history
in settings. No cache: the history view is read on demand, not hot.
"""

from collections.abc import Sequence

from sqlalchemy import func, select

from app.db.repositories.postgres_base import DESCENDING, UserScopedPostgresRepository
from app.db.tables.browser_sandbox import BrowserTaskRow
from app.models.browser_task_models import BrowserTaskDocument, BrowserTaskUpdate


class BrowserTasksRepository(UserScopedPostgresRepository[BrowserTaskDocument, BrowserTaskUpdate]):
    """Persistence for browser task records/history."""

    table = BrowserTaskRow
    document_model = BrowserTaskDocument
    update_model = BrowserTaskUpdate
    uses_object_id = True

    async def list_recent_for_user(
        self, user_id: str, *, limit: int = 20
    ) -> list[BrowserTaskDocument]:
        """Return a user's finished browser tasks, most recent first."""
        return await self.list_for_user(user_id, sort=[("created_at", DESCENDING)], limit=limit)

    async def screenshot_urls(
        self, user_id: str, conversation_ids: Sequence[str] | None = None
    ) -> list[str]:
        """Return where the step screenshots of the user's tasks are stored, only these chats' when named."""
        where = [BrowserTaskRow.user_id == user_id]
        if conversation_ids is not None:
            where.append(BrowserTaskRow.conversation_id.in_(conversation_ids))
        urls = await self._scalars(
            select(func.unnest(BrowserTaskRow.step_screenshots)).where(*where)
        )
        return [str(url) for url in urls]

    async def latest_handoff_on(self, user_id: str, domain: str) -> BrowserTaskDocument | None:
        """Return the user's newest finished browser task that met a user-only step on domain, or None."""
        return await self._find_one(
            BrowserTaskRow.user_id == user_id,
            BrowserTaskRow.handoff_domain == domain,
            sort=[("created_at", DESCENDING)],
        )


browser_task_repository = BrowserTasksRepository()
