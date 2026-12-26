"""Repository for the waits table: who to pick back up once the user does what GAIA asked.

Keyed by (user_id, condition, subject, waiter) under a unique constraint, where the subject and
the waiter are each stored in the column of their kind and callers name them by id. A wait
is live for its condition's WAIT_TTL from the latest ask, read here on every query, and a task's
until it is met or the task is over; purge_expired drops a chat's once the longest of those has passed. A resume job holds its wait through the
claimed_by / claimed_at lease until it settles it.
"""

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import override

from pydantic import BaseModel, ConfigDict
from sqlalchemy import ColumnElement, and_, delete, exists, func, or_, select, update as sql_update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import RowMapping
from sqlalchemy.orm import aliased

from app.constants.hil import HELD_ANSWER_LOST_AFTER
from app.constants.tasks import SEND_HOLD
from app.constants.waits import (
    ASK_CLAIM_LEASE,
    RESUME_WAITER_LEASE,
    WAIT_TTL,
    AskAnnouncement,
    WaitCondition,
    WaiterKind,
)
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


class _Announcement(BaseModel):
    """Where an ask stands in reaching the user."""

    model_config = ConfigDict(extra="forbid")

    announcement: AskAnnouncement
    announcement_claimed_by: str | None = None
    announcement_claimed_at: datetime | None = None


class WaitsRepository(UserScopedPostgresRepository[WaitDocument, WaitUpdate]):
    table = WaitRow
    document_model = WaitDocument
    update_model = WaitUpdate
    uses_object_id = True
    composed_fields = frozenset({_SUBJECT, _WAITER})

    @override
    def _document_columns(self) -> list[ColumnElement[object]]:
        return [
            *super()._document_columns(),
            func.coalesce(*(self._column(column) for column in _SUBJECT_COLUMNS)).label(_SUBJECT),
            func.coalesce(*(self._column(column) for column in WAITER_COLUMNS.values())).label(
                _WAITER
            ),
        ]

    @override
    def _row_values(self, doc: WaitDocument) -> dict[str, object]:
        return {**super()._row_values(doc), **_kind_columns(doc)}

    @override
    def _to_model(self, row: RowMapping) -> WaitDocument:
        return WaitDocument.model_validate({name: row[name] for name in WaitDocument.model_fields})

    async def keep(self, key: WaitKey, update: WaitUpdate) -> WaitDocument:
        """Keep the waiter on the condition and return it; a repeat ask restarts its time to live.

        One INSERT ... ON CONFLICT on the wait's key, so racing first asks leave one row. A
        repeat ask clears the lease, a held answer and what was asked back: all were for the old ask.
        """
        asked = {**update.model_dump(), "created_at": func.now()}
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
                set_={
                    **asked,
                    "claimed_by": None,
                    "claimed_at": None,
                    "answer_at": None,
                    "asked_back": None,
                },
            )
            .returning(*self._document_columns())
        )
        kept = await self._one(statement)
        # pragma: no mutate start — an upsert always returns its row
        if kept is None:
            raise RuntimeError(f"the wait of {key.waiter.value} {key.waiter_id} was not kept")
        # pragma: no mutate end
        return kept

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

    async def queue_announcement(self, wait: WaitDocument) -> bool:
        """Queue a question to be told to the user; False when a batch holds it or told it already.

        A question still queued stays so and reads True: its batch job may be the one that was lost.
        """
        queued = await self._update_one(
            _Announcement(announcement=AskAnnouncement.PENDING),
            self._identity_is(wait.id),
            WaitRow.user_id == wait.user_id,
            or_(
                WaitRow.announcement.is_(None),
                WaitRow.announcement == AskAnnouncement.PENDING.value,
            ),
        )
        return queued is not None

    async def mark_told(self, wait_id: str) -> None:
        """Record that a message of its own tells the user this ask, so no batch does."""
        await self._update_one(
            _Announcement(announcement=AskAnnouncement.SENT), self._identity_is(wait_id)
        )

    async def claim_announcements(self, user_id: str, batch_id: str) -> list[WaitDocument]:
        """Take every ask queued for the user that is still news, oldest first, for the batch to tell.

        One statement: the rows it locks are skipped by a concurrent batch, so none is taken
        twice. A claim past ASK_CLAIM_LEASE is up for taking again, so a batch that died
        holding asks loses none. The same job rerun by ARQ takes back exactly what it held and
        nothing newer, so a retry hands over the message it started with.
        """
        now = datetime.now(UTC)
        held = aliased(WaitRow)
        batch_holds_asks = exists().where(
            held.user_id == user_id,
            held.announcement == AskAnnouncement.CLAIMED.value,
            held.announcement_claimed_by == batch_id,
        )
        takeable = (
            select(WaitRow.id)
            .where(
                WaitRow.user_id == user_id,
                or_(*(_in_time(condition) for condition in WaitCondition)),
                or_(
                    and_(
                        WaitRow.announcement == AskAnnouncement.CLAIMED.value,
                        WaitRow.announcement_claimed_by == batch_id,
                    ),
                    and_(
                        ~batch_holds_asks,
                        or_(
                            WaitRow.announcement == AskAnnouncement.PENDING.value,
                            and_(
                                WaitRow.announcement == AskAnnouncement.CLAIMED.value,
                                WaitRow.announcement_claimed_at < now - ASK_CLAIM_LEASE,
                            ),
                        ),
                    ),
                ),
            )
            .with_for_update(skip_locked=True)
        )
        claimed = await self._all(
            sql_update(WaitRow)
            .where(WaitRow.id.in_(takeable.scalar_subquery()))
            .values(
                announcement=AskAnnouncement.CLAIMED.value,
                announcement_claimed_by=batch_id,
                announcement_claimed_at=now,
            )
            .returning(*self._document_columns())
        )
        return sorted(claimed, key=lambda wait: wait.created_at)

    async def mark_announced(
        self,
        wait_ids: Sequence[str],
        batch_id: str,
        outcome: AskAnnouncement = AskAnnouncement.SENT,
    ) -> None:
        """Record the user was told these asks (SENT), that the brief carries them (SENT) or that nothing needed telling (SKIPPED); only the batch that holds them says so."""
        await self._rowcount(
            sql_update(WaitRow)
            .where(WaitRow.id.in_(wait_ids), WaitRow.announcement_claimed_by == batch_id)
            .values(announcement=outcome.value)
        )

    async def release_announcements(self, user_id: str, batch_id: str) -> None:
        """Queue the asks a batch holds again after it failed to tell the user."""
        await self._rowcount(
            sql_update(WaitRow)
            .where(
                WaitRow.user_id == user_id,
                WaitRow.announcement == AskAnnouncement.CLAIMED.value,
                WaitRow.announcement_claimed_by == batch_id,
            )
            .values(
                announcement=AskAnnouncement.PENDING.value,
                announcement_claimed_by=None,
                announcement_claimed_at=None,
            )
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

    async def hold_answer(self, wait: WaitDocument) -> datetime | None:
        """Have the user's answer to this ask count once the hold is over; return when, None when it was answered already."""
        held = await self._one(
            sql_update(WaitRow)
            .where(
                self._identity_is(wait.id),
                WaitRow.user_id == wait.user_id,
                WaitRow.created_at == wait.created_at,
                _live_by_condition(),
                or_(
                    WaitRow.answer_at.is_(None),
                    WaitRow.answer_at < func.now() - HELD_ANSWER_LOST_AFTER,
                ),
            )
            .values(answer_at=func.now() + SEND_HOLD)
            .returning(*self._document_columns())
        )
        return held.answer_at if held is not None else None

    async def held_until(
        self, wait_id: str, *, user_id: str, answer_at: datetime
    ) -> WaitDocument | None:
        """Return the ask whose answer given for answer_at still stands."""
        held = await self._find(
            self._identity_is(wait_id), WaitRow.user_id == user_id, WaitRow.answer_at == answer_at
        )
        return held[0] if held else None

    async def answered_tasks(self, user_id: str) -> set[str]:
        """Return the tasks whose question has an answer that is held."""
        held = await self._scalars(
            select(WaitRow.waiter_task_id).where(
                WaitRow.user_id == user_id,
                WaitRow.waiter_task_id.is_not(None),
                WaitRow.answer_at >= func.now() - HELD_ANSWER_LOST_AFTER,
            )
        )
        return {str(task_id) for task_id in held}

    async def take_back_answer(self, user_id: str, task_id: str) -> bool:
        """Undo the user's answer to a task's question that is still held; False when none is."""
        undone = await self._rowcount(
            sql_update(WaitRow)
            .where(
                WaitRow.user_id == user_id,
                WaitRow.waiter_task_id == task_id,
                WaitRow.answer_at > func.now(),
            )
            .values(answer_at=None)
        )
        return undone > 0

    async def give_until(
        self, wait: WaitDocument, answer_by: datetime, pick_at: datetime | None
    ) -> None:
        """Record when an answer is no use any more, and when GAIA picks for a user who stays silent."""
        await self._rowcount(
            sql_update(WaitRow)
            .where(self._identity_is(wait.id))
            .values(answer_by=answer_by, pick_at=pick_at)
        )

    async def ask_back(self, wait: WaitDocument, words: str) -> bool:
        """Keep what the user asked back on a question; False when it was answered or asked back already."""
        asked = await self._rowcount(
            sql_update(WaitRow)
            .where(
                self._identity_is(wait.id),
                WaitRow.user_id == wait.user_id,
                WaitRow.created_at == wait.created_at,
                WaitRow.asked_back.is_(None),
                or_(
                    WaitRow.answer_at.is_(None),
                    WaitRow.answer_at < func.now() - HELD_ANSWER_LOST_AFTER,
                ),
            )
            .values(asked_back=words)
        )
        return asked > 0

    async def give_up_asked_back(self, wait: WaitDocument) -> None:
        """Have a question GAIA could not reply on wait for its answer again."""
        await self._rowcount(
            sql_update(WaitRow)
            .where(self._identity_is(wait.id), WaitRow.created_at == wait.created_at)
            .values(asked_back=None)
        )

    async def due_for_a_pick(self, now: datetime, *, limit: int) -> list[WaitDocument]:
        """Return the tasks' questions nobody answered whose time to pick for the user has come, oldest first."""
        return await self._find(
            WaitRow.pick_at <= now,
            _is_unanswered(now),
            sort=[("pick_at", ASCENDING)],
            limit=limit,
        )

    async def take_pick(self, wait: WaitDocument, now: datetime) -> bool:
        """Take the one pick a question gets and have the ask it leads to told anew; False when it was answered or picked."""
        taken = await self._rowcount(
            sql_update(WaitRow)
            .where(self._identity_is(wait.id), WaitRow.pick_at <= now, _is_unanswered(now))
            .values(
                pick_at=None,
                announcement=None,
                announcement_claimed_by=None,
                announcement_claimed_at=None,
            )
        )
        return taken > 0

    async def drop_connections_of(self, user_id: str, task_id: str) -> None:
        """Forget which apps a finished task waited to see connected."""
        await self._delete_where(
            WaitRow.user_id == user_id,
            WaitRow.waiter_task_id == task_id,
            WaitRow.condition == WaitCondition.INTEGRATION_CONNECTED.value,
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
    return or_(
        and_(WaitRow.condition == condition.value, WaitRow.waiter == WaiterKind.TASK.value),
        _in_time(condition),
    )


def _in_time(condition: WaitCondition) -> ColumnElement[bool]:
    # Read here, not left to purge_expired: it keeps a wait past its condition's life until its hourly run.
    # pragma: no mutate start — a naive stamp reads as local time and stores the same instant
    now = datetime.now(UTC)
    # pragma: no mutate end
    return and_(
        WaitRow.condition == condition.value, WaitRow.created_at >= now - WAIT_TTL[condition]
    )


def _is_unanswered(now: datetime) -> ColumnElement[bool]:
    return and_(
        WaitRow.asked_back.is_(None),
        or_(WaitRow.answer_at.is_(None), WaitRow.answer_at < now - HELD_ANSWER_LOST_AFTER),
    )


def _live_by_condition() -> ColumnElement[bool]:
    return or_(*(_live(condition) for condition in WaitCondition))


wait_repository = WaitsRepository()
