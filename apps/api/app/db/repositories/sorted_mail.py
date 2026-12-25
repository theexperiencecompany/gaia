"""Repository for the sorted_mail table: the user's inbox in groups, keyed by (user_id, message_id)."""

from collections.abc import Collection, Sequence
from datetime import datetime

from sqlalchemy import func, select, update as sql_update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.constants.mail_groups import SAME_QUESTION_FROM
from app.db.repositories.postgres_base import DESCENDING, UserScopedPostgresRepository
from app.db.tables.mail import SortedMailRow
from app.models.sorted_mail_models import SortedMailDocument, SortedMailUpdate

_NEWEST_FIRST = [("received_at", DESCENDING)]


class SortedMailRepository(UserScopedPostgresRepository[SortedMailDocument, SortedMailUpdate]):
    table = SortedMailRow
    document_model = SortedMailDocument
    update_model = SortedMailUpdate
    uses_object_id = False
    identity_field = "message_id"

    async def keep(self, mails: Sequence[SortedMailDocument]) -> None:
        """Keep mails that were just sorted; one already kept stays as it was."""
        if mails:
            rows = [self._insert_values(mail) for mail in mails]
            await self._execute(pg_insert(SortedMailRow).values(rows).on_conflict_do_nothing())

    async def since(self, user_id: str, since: datetime) -> list[SortedMailDocument]:
        """Return the user's sorted mail that came at or after since, newest first."""
        return await self._find(
            SortedMailRow.user_id == user_id,
            SortedMailRow.received_at >= since,
            sort=_NEWEST_FIRST,
        )

    async def sorted_ids(self, user_id: str, message_ids: Collection[str]) -> set[str]:
        """Return which of these messages are sorted already."""
        found = await self._scalars(
            select(SortedMailRow.message_id).where(
                SortedMailRow.user_id == user_id, SortedMailRow.message_id.in_(message_ids)
            )
        )
        return {str(each) for each in found}

    async def questions(self, user_id: str) -> list[str]:
        """Return what customers asked and nobody answered yet, the most asked first."""
        found = await self._scalars(
            select(SortedMailRow.question)
            .where(
                SortedMailRow.user_id == user_id,
                SortedMailRow.question.is_not(None),
                SortedMailRow.answered_at.is_(None),
            )
            .group_by(SortedMailRow.question)
            .order_by(func.count().desc(), SortedMailRow.question)
        )
        return [str(each) for each in found]

    async def asked_by_many(self, user_id: str) -> list[str]:
        """Return the unanswered questions enough different people asked for one answer to go to all."""
        found = await self._scalars(
            select(SortedMailRow.question)
            .where(
                SortedMailRow.user_id == user_id,
                SortedMailRow.question.is_not(None),
                SortedMailRow.answered_at.is_(None),
            )
            .group_by(SortedMailRow.question)
            .having(func.count(func.distinct(SortedMailRow.from_address)) >= SAME_QUESTION_FROM)
        )
        return [str(each) for each in found]

    async def asking(self, user_id: str, question: str) -> list[SortedMailDocument]:
        """Return the unanswered mails that ask one question, newest first."""
        return await self._find(
            SortedMailRow.user_id == user_id,
            SortedMailRow.question == question,
            SortedMailRow.answered_at.is_(None),
            sort=_NEWEST_FIRST,
        )

    async def mark_answered(self, user_id: str, thread_ids: Collection[str]) -> None:
        """Say that whoever asked on these threads has their answer."""
        await self._execute(
            sql_update(SortedMailRow)
            .where(
                SortedMailRow.user_id == user_id,
                SortedMailRow.thread_id.in_(thread_ids),
                SortedMailRow.answered_at.is_(None),
            )
            .values(answered_at=func.now())
        )


sorted_mail_repository = SortedMailRepository()
