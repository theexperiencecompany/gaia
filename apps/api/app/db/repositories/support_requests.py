"""Repository for the support_requests table.

Identity is a caller-minted UUID (not an ObjectId). Global rather than user-scoped because a
visitor's ticket has no owning user; the listings are scoped to their user by their own filter,
with an optional status filter and newest-first pagination.
"""

from datetime import datetime

from sqlalchemy import ColumnElement, or_

from app.db.repositories.postgres_base import DESCENDING, PostgresRepository
from app.db.tables.content import SupportRequestRow
from app.models.support_models import (
    SupportRequestDocument,
    SupportRequestStatus,
    SupportRequestUpdate,
)


def _user_filter(user_id: str, status: SupportRequestStatus | None) -> list[ColumnElement[bool]]:
    where = [SupportRequestRow.user_id == user_id]
    if status is not None:
        where.append(SupportRequestRow.status == status.value)
    return where


class SupportRequestsRepository(PostgresRepository[SupportRequestDocument, SupportRequestUpdate]):
    table = SupportRequestRow
    document_model = SupportRequestDocument
    update_model = SupportRequestUpdate
    uses_object_id = False

    async def page_for_user(
        self,
        user_id: str,
        *,
        status: SupportRequestStatus | None = None,
        skip: int,
        limit: int,
    ) -> list[SupportRequestDocument]:
        """Return a user's requests, newest first, optionally filtered by status."""
        return await self._find(
            *_user_filter(user_id, status),
            sort=[("created_at", DESCENDING)],
            skip=skip,
            limit=limit,
        )

    async def count_for_user_status(
        self, user_id: str, *, status: SupportRequestStatus | None = None
    ) -> int:
        """Count a user's requests, optionally in one status."""
        return await self._count(*_user_filter(user_id, status))

    async def count_since(self, user_id: str, since: datetime) -> int:
        """Count the requests a user has sent since a moment."""
        return await self._count(
            SupportRequestRow.user_id == user_id, SupportRequestRow.created_at >= since
        )

    async def attachment_urls_for_user(self, user_id: str) -> list[str]:
        """Return where every file the user attached to a request is stored."""
        requests = await self._find(SupportRequestRow.user_id == user_id)
        return [
            attachment.file_url
            for request in requests
            for attachment in request.attachments
            if attachment.file_url
        ]

    async def delete_for_requester(self, *, user_id: str, email: str) -> int:
        """Delete every request one person filed, signed in or as a visitor by email (account erasure)."""
        return await self._delete_where(
            or_(SupportRequestRow.user_id == user_id, SupportRequestRow.user_email == email)
        )


support_request_repository = SupportRequestsRepository()
