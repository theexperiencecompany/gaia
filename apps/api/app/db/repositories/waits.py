"""Repository for the waits table: who to pick back up once the user does what GAIA asked.

Keyed by (user_id, condition, subject_id, waiter, waiter_id) under a unique constraint; an ask
nobody answered within 7 days of created_at is no longer live, and purge_expired drops it.
A resume job holds its wait through the claimed_by / claimed_at lease until it settles it.
"""

from datetime import UTC, datetime, timedelta

from pydantic import BaseModel, ConfigDict
from sqlalchemy import or_, update as sql_update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.constants.waits import RESUME_WAITER_LEASE, WAIT_TTL_SECONDS, WaitCondition
from app.db.repositories.postgres_base import UserScopedPostgresRepository
from app.db.tables.automation import WaitRow
from app.models.wait_models import WaitDocument, WaitKey, WaitUpdate
from shared.py.ids import new_object_id

_KEY_COLUMNS = [
    WaitRow.user_id,
    WaitRow.condition,
    WaitRow.subject_id,
    WaitRow.waiter,
    WaitRow.waiter_id,
]


class _Lease(BaseModel):
    """The resume lease a claim takes."""

    model_config = ConfigDict(extra="forbid")

    claimed_by: str
    claimed_at: datetime


class WaitsRepository(UserScopedPostgresRepository[WaitDocument, WaitUpdate]):
    table = WaitRow
    document_model = WaitDocument
    update_model = WaitUpdate
    uses_object_id = True

    async def keep(self, key: WaitKey, update: WaitUpdate) -> None:
        """Keep the waiter on the condition; a repeat ask restarts its 7 days.

        One INSERT ... ON CONFLICT on the wait's key, so racing first asks leave one row. A
        repeat ask clears the lease: the resume holding the old ask then settles nothing.
        """
        now = datetime.now(UTC)
        asked = {**update.model_dump(), "created_at": now, "updated_at": now}
        statement = (
            pg_insert(WaitRow)
            .values(id=new_object_id(), **key.model_dump(mode="json"), **asked)
            .on_conflict_do_update(
                index_elements=_KEY_COLUMNS,
                set_={**asked, "claimed_by": None, "claimed_at": None},
            )
        )
        await self._rowcount(statement)

    async def find_met(
        self, user_id: str, condition: WaitCondition, subject_id: str
    ) -> list[WaitDocument]:
        """Return the live waits on the subject without taking them; claim() hands each one out."""
        return await self._find(
            WaitRow.user_id == user_id,
            WaitRow.condition == condition.value,
            WaitRow.subject_id == subject_id,
            WaitRow.created_at >= _oldest_live(),
        )

    async def claim(self, wait_id: str, *, user_id: str, job_id: str) -> WaitDocument | None:
        """Lease the live wait to the job; None when another job holds it or it expired.

        The wait stays on file until settle(), so a worker that dies mid-resume loses nothing:
        ARQ reruns the same job id, which takes the lease again. A lease past
        RESUME_WAITER_LEASE goes to whichever job asks next.
        """
        now = datetime.now(UTC)
        return await self._update_one(
            _Lease(claimed_by=job_id, claimed_at=now),
            self._identity_is(wait_id),
            WaitRow.user_id == user_id,
            WaitRow.created_at >= _oldest_live(),
            or_(
                WaitRow.claimed_by.is_(None),
                WaitRow.claimed_by == job_id,
                WaitRow.claimed_at < now - RESUME_WAITER_LEASE,
            ),
        )

    async def settle(self, wait_id: str, *, job_id: str) -> None:
        """Drop the wait the job resumed; a newer ask on the same waiter cleared the lease and stays."""
        await self._delete_where(self._identity_is(wait_id), WaitRow.claimed_by == job_id)

    async def release(self, wait_id: str, *, job_id: str) -> None:
        """Give up the job's lease, so the next report of the condition can resume the waiter."""
        await self._rowcount(
            sql_update(WaitRow)
            .where(self._identity_is(wait_id), WaitRow.claimed_by == job_id)
            .values(claimed_by=None, claimed_at=None, updated_at=datetime.now(UTC))
        )


def _oldest_live() -> datetime:
    # purge_expired runs hourly, so an expired wait can still be on disk.
    return datetime.now(UTC) - timedelta(seconds=WAIT_TTL_SECONDS)


wait_repository = WaitsRepository()
