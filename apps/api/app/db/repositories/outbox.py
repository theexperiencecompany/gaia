"""Repository for the outbox table: effects a change owes, and the drain that runs them.

A row is added inside the unit of work that makes the change, so it commits with the change or
not at all. Changes owing rows of one ordering key queue behind each other from the write to the
commit: a drainer cannot see an uncommitted row, so without it a later one could run before an
earlier one had committed. A drainer claims due rows in one statement (FOR UPDATE SKIP LOCKED, then a lease that
pushes run_after out), runs them with no transaction open, and settles each. A concurrent drainer
skips the locked rows and, once the claim commits, finds them leased, so each row runs once per
claim. Every settle is fenced on the attempt it claimed: a drainer whose lease lapsed cannot
overwrite the attempt that took the row over.
"""

from collections.abc import Sequence
from datetime import datetime, timedelta

from sqlalchemy import (
    ColumnElement,
    Text,
    and_,
    cast,
    exists,
    func,
    or_,
    select,
    update as sql_update,
)
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import aliased

from app.constants.db import OUTBOX_ORDERING_LOCK_CLASS
from app.constants.outbox import EMAIL_EFFECTS, OutboxEffect, OutboxStatus
from app.db.repositories.postgres_base import PostgresRepository
from app.db.tables.outbox import OutboxRow
from app.db.unit_of_work import unit_of_work
from app.models.outbox_models import DeletedChats, OutboxDocument, OutboxUpdate, Owed


def _emails_naming(user_id: str, address: str) -> ColumnElement[bool]:
    """Match the emails to an account, and those to someone else that name its owner.

    The second kind has no user_id: the support team's copy of a request, a visitor's
    confirmation, a reported link. The (effect, key) index narrows it to about a week of emails.
    """
    return and_(
        OutboxRow.effect == OutboxEffect.EMAIL,
        or_(
            OutboxRow.user_id == user_id,
            OutboxRow.payload.contains({"message": {"to": [address]}}),
            OutboxRow.payload.contains({"message": {"reply_to": address}}),
            cast(OutboxRow.payload, Text).contains(user_id),
        ),
    )


class OutboxRepository(PostgresRepository[OutboxDocument, OutboxUpdate]):
    table = OutboxRow
    document_model = OutboxDocument
    update_model = OutboxUpdate
    uses_object_id = True

    @unit_of_work
    async def add(self, owed: Sequence[Owed], *, user_id: str | None) -> int:
        """Owe each effect in one statement; return how many were new, skipping any already owed for its key."""
        if not owed:
            return 0
        for key in sorted({key for item in owed if (key := item.payload.ordering_key())}):
            await self._scalars(
                select(func.pg_advisory_xact_lock(OUTBOX_ORDERING_LOCK_CLASS, func.hashtext(key)))
            )
        rows = [
            self._insert_values(
                OutboxDocument(
                    effect=item.payload.effect,
                    key=item.key,
                    payload=item.payload.model_dump(mode="json"),
                    ordering_key=item.payload.ordering_key(),
                    user_id=user_id,
                )
            )
            for item in owed
        ]
        return await self._rowcount(pg_insert(OutboxRow).values(rows).on_conflict_do_nothing())

    async def emails_using_day(self, start: datetime) -> int:
        """Count the emails that use up the day beginning at start: settled in it, or still to go.

        One owed before midnight and handed over after it counts against the new day.
        """
        return await self._count(
            OutboxRow.effect.in_(EMAIL_EFFECTS),
            or_(OutboxRow.status == OutboxStatus.PENDING, OutboxRow.updated_at >= start),
        )

    async def claim_due(self, limit: int, lease: timedelta) -> list[OutboxDocument]:
        """Claim up to limit due rows, oldest first: count the attempt and lease them for lease.

        A row waits while an earlier pending row shares its ordering key, retries and leases included.
        """
        earlier = aliased(OutboxRow)
        waits_its_turn = exists().where(
            earlier.ordering_key == OutboxRow.ordering_key,
            earlier.status == OutboxStatus.PENDING,
            earlier.seq < OutboxRow.seq,
        )
        due = (
            select(OutboxRow.id)
            .where(
                OutboxRow.status == OutboxStatus.PENDING,
                OutboxRow.run_after <= func.now(),
                ~waits_its_turn,
            )
            .order_by(OutboxRow.run_after)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        return await self._all(
            sql_update(OutboxRow)
            .where(OutboxRow.id.in_(due.scalar_subquery()))
            .values(attempts=OutboxRow.attempts + 1, run_after=func.now() + lease)
            .returning(*self._document_columns())
        )

    async def email_keys_naming(self, user_id: str, address: str) -> list[str]:
        """Return the idempotency keys of every email to one person or about them."""
        return [
            str(key)
            for key in await self._scalars(
                select(OutboxRow.key).where(_emails_naming(user_id, address))
            )
        ]

    async def delete_emails_naming(self, user_id: str, address: str) -> int:
        """Delete every email to one person or about them, sent or not (account erasure)."""
        return await self._delete_where(_emails_naming(user_id, address))

    async def unfinished_deleted_chats(self, user_id: str) -> list[DeletedChats]:
        """Return what the user's deleted chats still owe: not run yet, or given up on."""
        owed = await self._find(
            OutboxRow.user_id == user_id,
            OutboxRow.effect == OutboxEffect.DELETED_CHATS,
            OutboxRow.status != OutboxStatus.DONE,
        )
        return [DeletedChats.model_validate(row.payload) for row in owed]

    async def complete(self, row_id: str, attempt: int) -> bool:
        """Mark the claimed attempt done; False when another claim has taken the row since."""
        return bool(
            await self._rowcount(
                sql_update(OutboxRow)
                .where(OutboxRow.id == row_id, OutboxRow.attempts == attempt)
                .values(status=OutboxStatus.DONE, last_error=None)
            )
        )

    async def settle_failure(
        self, row_id: str, attempt: int, error: str, retry_in: timedelta | None
    ) -> bool:
        """Record the claimed attempt's error: run again after retry_in, or FAILED for good when it is None."""
        values: dict[str, object] = {"last_error": error}
        if retry_in is None:
            values["status"] = OutboxStatus.FAILED
        else:
            values["run_after"] = func.now() + retry_in
        return bool(
            await self._rowcount(
                sql_update(OutboxRow)
                .where(OutboxRow.id == row_id, OutboxRow.attempts == attempt)
                .values(values)
            )
        )


outbox_repository = OutboxRepository()
