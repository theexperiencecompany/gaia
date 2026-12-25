"""Repository for the account_deletions table: accounts waiting to be erased.

A restore and the erase job race for one row. The job claims a due row by counting an attempt on
it (FOR UPDATE SKIP LOCKED, then a lease); a restore deletes the row only while no attempt was
ever counted. Whichever commits first wins: a restore waiting on the claim's row lock re-reads
attempts and matches nothing, and a claim skips a row a restore holds. The erasing itself runs
with no transaction open, so the lease, not the lock, keeps a second run off the account.
"""

from datetime import datetime, timedelta

from sqlalchemy import ColumnElement, exists, func, select, update as sql_update
from sqlalchemy.orm import InstrumentedAttribute

from app.db.repositories.postgres_base import PostgresRepository
from app.db.tables.account_deletions import AccountDeletionRow
from app.models.account_deletion_models import AccountDeletionDocument, AccountDeletionUpdate


def owner_stays(owner: InstrumentedAttribute[str]) -> ColumnElement[bool]:
    """Whether a row's owner is not waiting to be erased: for reads that find whom to act for (lock.py)."""
    return ~exists().where(AccountDeletionRow.user_id == owner)


class AccountDeletionsRepository(
    PostgresRepository[AccountDeletionDocument, AccountDeletionUpdate]
):
    table = AccountDeletionRow
    document_model = AccountDeletionDocument
    update_model = AccountDeletionUpdate
    uses_object_id = False
    identity_field = "user_id"

    async def open(self, document: AccountDeletionDocument) -> bool:
        """Start the account's wait; False when it is already waiting, which keeps its first date."""
        opened = await self._one(
            self._insert_statement(document)
            .on_conflict_do_nothing()
            .returning(*self._document_columns())
        )
        return opened is not None

    async def withdraw(self, user_id: str) -> bool:
        """End the account's wait unless erasing has started; True when this call ended it."""
        return bool(
            await self._delete_where(
                AccountDeletionRow.user_id == user_id, AccountDeletionRow.attempts == 0
            )
        )

    async def is_request(self, user_id: str, requested_at: datetime) -> bool:
        """Whether the account still waits because of the request made at requested_at."""
        return await self._exists(
            AccountDeletionRow.user_id == user_id, AccountDeletionRow.requested_at == requested_at
        )

    async def claim_due(self, lease: timedelta) -> AccountDeletionDocument | None:
        """Claim the longest-due account no live run holds, counting an attempt; None when nothing is due."""
        due = (
            select(AccountDeletionRow.user_id)
            .where(
                AccountDeletionRow.erase_after <= func.now(),
                AccountDeletionRow.run_after <= func.now(),
            )
            .order_by(AccountDeletionRow.erase_after)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        return await self._one(
            sql_update(AccountDeletionRow)
            .where(AccountDeletionRow.user_id == due.scalar_subquery())
            .values(attempts=AccountDeletionRow.attempts + 1, run_after=func.now() + lease)
            .returning(*self._document_columns())
        )

    async def record_failure(
        self, user_id: str, attempt: int, error: str, retry_in: timedelta
    ) -> bool:
        """Keep what stopped the claimed attempt, and let a run take the account again after retry_in.

        False when a later attempt has taken the account over, or it is already gone.
        """
        return bool(
            await self._rowcount(
                sql_update(AccountDeletionRow)
                .where(
                    AccountDeletionRow.user_id == user_id, AccountDeletionRow.attempts == attempt
                )
                .values(last_error=error, run_after=func.now() + retry_in)
            )
        )


account_deletion_repository = AccountDeletionsRepository()
