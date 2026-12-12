"""Repository for the waits table: who to pick back up once the user does what GAIA asked.

Keyed by (user_id, condition, subject, waiter) under a unique constraint, where the subject and
the waiter are each stored in the column of their kind and callers name them by id. A wait
is live for its condition's WAIT_TTL from the latest ask, read here on every query; purge_expired
drops it once the longest of those has passed. A resume job holds its wait through the
claimed_by / claimed_at lease until it settles it.
"""

from datetime import UTC, datetime

from pydantic import BaseModel, ConfigDict
from sqlalchemy import ColumnElement, and_, delete, func, or_, update as sql_update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import RowMapping

from app.constants.waits import RESUME_WAITER_LEASE, WAIT_TTL, WaitCondition, WaiterKind
from app.db.repositories.postgres_base import (
    ASCENDING,
    DESCENDING,
    UserScopedPostgresRepository,
)
from app.db.tables.automation import WAIT_SUBJECT_COLUMNS, WAITER_COLUMNS, WaitRow
from app.models.wait_models import WaitDocument, WaitKey, WaitUpdate
from shared.py.ids import new_object_id

_SUBJECT = "subject_id"
_WAITER = "waiter_id"
_SUBJECT_COLUMNS = list(WAIT_SUBJECT_COLUMNS.values())
_KEY_COLUMNS = [
    WaitRow.user_id,
    WaitRow.condition,
    *(getattr(WaitRow, column) for column in _SUBJECT_COLUMNS),
    WaitRow.waiter,
    *(getattr(WaitRow, column) for column in WAITER_COLUMNS.values()),
]


def _kind_columns(key: WaitKey | WaitDocument) -> dict[str, str]:
    """Return the subject and waiter ids under the columns of their kinds."""
    return {
        WAIT_SUBJECT_COLUMNS[key.condition]: key.subject_id,
        WAITER_COLUMNS[key.waiter]: key.waiter_id,
    }


class _Lease(BaseModel):
    """The resume lease a claim takes."""

    model_config = ConfigDict(extra="forbid")

    claimed_by: str
    claimed_at: datetime


class _ReplyTo(BaseModel):
    """The bot chat a question was sent to."""

    model_config = ConfigDict(extra="forbid")

    reply_to: str


class WaitsRepository(UserScopedPostgresRepository[WaitDocument, WaitUpdate]):
    table = WaitRow
    document_model = WaitDocument
    update_model = WaitUpdate
    uses_object_id = True
    composed_fields = frozenset({_SUBJECT, _WAITER})

    def _document_columns(self) -> list[ColumnElement[object]]:
        return [
            *super()._document_columns(),
            func.coalesce(*(self._column(column) for column in _SUBJECT_COLUMNS)).label(_SUBJECT),
            func.coalesce(*(self._column(column) for column in WAITER_COLUMNS.values())).label(
                _WAITER
            ),
        ]

    def _row_values(self, doc: WaitDocument) -> dict[str, object]:
        return {**super()._row_values(doc), **_kind_columns(doc)}

    def _to_model(self, row: RowMapping) -> WaitDocument:
        return WaitDocument.model_validate({name: row[name] for name in WaitDocument.model_fields})

    async def keep(self, key: WaitKey, update: WaitUpdate) -> WaitDocument | None:
        """Keep the waiter on the condition and return it; a repeat ask restarts its time to live.

        One INSERT ... ON CONFLICT on the wait's key, so racing first asks leave one row. A
        repeat ask clears the lease: the resume holding the old ask then settles nothing.
        """
        asked = {**update.model_dump(exclude_unset=True), "created_at": func.now()}
        statement = (
            pg_insert(WaitRow)
            .values(
                id=new_object_id(),
                user_id=key.user_id,
                condition=key.condition.value,
                waiter=key.waiter.value,
                **_kind_columns(key),
                **asked,
            )
            .on_conflict_do_update(
                index_elements=_KEY_COLUMNS,
                set_={**asked, "claimed_by": None, "claimed_at": None},
            )
            .returning(*self._document_columns())
        )
        return await self._one(statement)

    async def find_met(
        self, user_id: str, condition: WaitCondition, subject_id: str
    ) -> list[WaitDocument]:
        """Return the live waits on the subject without taking them; claim() hands each one out."""
        return await self._find(
            WaitRow.user_id == user_id,
            self._column(WAIT_SUBJECT_COLUMNS[condition]) == subject_id,
            _live(condition),
        )

    async def find_waiting(
        self, user_id: str, condition: WaitCondition, waiter: WaiterKind, waiter_id: str
    ) -> list[WaitDocument]:
        """Return the waiter's live waits on the condition, newest ask first."""
        return await self._find(
            WaitRow.user_id == user_id,
            WaitRow.waiter == waiter.value,
            self._column(WAITER_COLUMNS[waiter]) == waiter_id,
            _live(condition),
            sort=[("created_at", DESCENDING)],
        )

    async def find_open(
        self,
        user_id: str,
        condition: WaitCondition,
        *,
        waiter: WaiterKind | None = None,
        reply_to: str | None = None,
    ) -> list[WaitDocument]:
        """Return the user's live waits on the condition, of one kind of waiter or sent to one chat when given, oldest first."""
        narrowed = [
            clause
            for clause, given in (
                (WaitRow.waiter == (waiter and waiter.value), waiter),
                (WaitRow.reply_to == reply_to, reply_to),
            )
            if given is not None
        ]
        return await self._find(
            WaitRow.user_id == user_id,
            _live(condition),
            *narrowed,
            sort=[("created_at", ASCENDING)],
        )

    async def address(self, wait_id: str, *, reply_to: str) -> None:
        """Record the bot chat a question was sent to, where a reply answers it."""
        await self._update_one(_ReplyTo(reply_to=reply_to), self._identity_is(wait_id))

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
            _live_by_condition(),
            or_(
                WaitRow.claimed_by.is_(None),
                WaitRow.claimed_by == job_id,
                WaitRow.claimed_at < now - RESUME_WAITER_LEASE,
            ),
        )

    async def take(self, wait: WaitDocument) -> WaitDocument | None:
        """Remove this ask of the wait while live and return it; None when another taker, its expiry or a newer ask came first."""
        return await self._one(
            delete(WaitRow)
            .where(
                self._identity_is(wait.id),
                WaitRow.user_id == wait.user_id,
                # A repeat ask refreshes created_at; taking the older one must leave it.
                WaitRow.created_at == wait.created_at,
                _live_by_condition(),
            )
            .returning(*self._document_columns())
        )

    async def settle(self, wait_id: str, *, job_id: str) -> None:
        """Drop the wait the job resumed; a newer ask on the same waiter cleared the lease and stays."""
        await self._delete_where(self._identity_is(wait_id), WaitRow.claimed_by == job_id)

    async def release(self, wait_id: str, *, job_id: str) -> None:
        """Give up the job's lease, so the next report of the condition can resume the waiter."""
        await self._rowcount(
            sql_update(WaitRow)
            .where(self._identity_is(wait_id), WaitRow.claimed_by == job_id)
            .values(claimed_by=None, claimed_at=None)
        )


def _live(condition: WaitCondition) -> ColumnElement[bool]:
    # Read here, not left to purge_expired: it keeps a wait past its condition's life until its hourly run.
    # pragma: no mutate start — a naive stamp reads as local time and stores the same instant
    now = datetime.now(UTC)
    # pragma: no mutate end
    return and_(
        WaitRow.condition == condition.value, WaitRow.created_at >= now - WAIT_TTL[condition]
    )


def _live_by_condition() -> ColumnElement[bool]:
    return or_(*(_live(condition) for condition in WaitCondition))


wait_repository = WaitsRepository()
