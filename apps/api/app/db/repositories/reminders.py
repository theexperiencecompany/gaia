"""Repository for the reminders table.

A global (non-user-scoped) repository: the scheduler worker fetches and updates a
reminder by id alone with no user in context, while user-facing listing and
edits add the owner guard.

No CachePolicy: reminders are written on every fire (status transitions,
occurrence-count advance, re-arm), and the hot read is the due-scan across users;
neither benefits from an id-keyed entity cache.
"""

from datetime import datetime, timedelta
from typing import override

from pydantic import BaseModel, ConfigDict
from sqlalchemy import ColumnElement, func

from app.db.repositories.postgres_base import PostgresRepository
from app.db.tables.productivity import ReminderRow
from app.models.reminder_models import (
    ACTIVE_REMINDER_STATUSES,
    ReminderDocument,
    ReminderStatus,
    ReminderUpdate,
    StaticReminderPayload,
)
from app.models.scheduler_models import DeactivationReason
from app.utils.occurrence import occurrence_bounds

#: Insertion order.
_OLDEST_FIRST = [("created_at", 1), ("id", 1)]
_FINISHED = (ReminderStatus.COMPLETED.value, ReminderStatus.CANCELLED.value)
#: Named, not "not finished", so the status index serves the filter.
_UNFINISHED = tuple(status.value for status in ReminderStatus if status.value not in _FINISHED)


class _StatusWrite(BaseModel):
    """The scheduler's status write: the status plus whichever re-arm fields ride along."""

    model_config = ConfigDict(extra="forbid")

    status: ReminderStatus
    occurrence_count: int | None = None
    scheduled_at: datetime | None = None
    pause_reason: DeactivationReason | None = None


_STATUS = "status"
_SECOND = "second"  # pragma: no mutate — Postgres reads the unit in any case


class RemindersRepository(PostgresRepository[ReminderDocument, ReminderUpdate]):
    table = ReminderRow
    document_model = ReminderDocument
    update_model = ReminderUpdate
    uses_object_id = True

    @override
    def _set_values(self, update: BaseModel) -> dict[str, object]:
        """Keep paused_at with the status: stamped on the way into paused, cleared on the way out."""
        values = super()._set_values(update)
        if _STATUS in values:
            paused = values[_STATUS] == ReminderStatus.PAUSED.value
            values["paused_at"] = (
                func.coalesce(ReminderRow.paused_at, func.now()) if paused else None
            )
        return values

    # ------------------------------------------------------------------ reads

    async def get_for_user(self, reminder_id: str, user_id: str) -> ReminderDocument | None:
        """Return a reminder by id, scoped to its owner: the user-facing read."""
        return await self._fetch(reminder_id, ReminderRow.user_id == user_id)

    async def list_for_user(
        self,
        user_id: str,
        *,
        status: ReminderStatus | None = None,
        limit: int = 100,
        skip: int = 0,
    ) -> list[ReminderDocument]:
        """Return a user's reminders, optionally filtered by status (oldest first, paginated)."""
        where: list[ColumnElement[bool]] = [ReminderRow.user_id == user_id]
        if status is not None:
            where.append(ReminderRow.status == status.value)
        return await self._find(*where, sort=_OLDEST_FIRST, limit=limit, skip=skip)

    async def find_pending_before(self, current_time: datetime) -> list[ReminderDocument]:
        """Reminders that are scheduled and due at current_time.

        The due filter (status scheduled and scheduled_at <= now) is the shared
        scheduler semantics, identical to WorkflowsRepository's (reminders once used
        >= and silently dropped every overdue task).
        """
        return await self._find(
            ReminderRow.status == ReminderStatus.SCHEDULED.value,
            ReminderRow.scheduled_at <= current_time,
        )

    async def find_scheduled_for_user(self, user_id: str) -> list[ReminderDocument]:
        """Return every reminder of a user that is armed to fire."""
        return await self._find(
            ReminderRow.user_id == user_id, ReminderRow.status == ReminderStatus.SCHEDULED.value
        )

    async def find_scheduled_between(
        self, user_id: str, start: datetime, end: datetime
    ) -> list[ReminderDocument]:
        """Return the user's armed reminders due in [start, end), soonest first."""
        return await self._find(
            ReminderRow.user_id == user_id,
            ReminderRow.status == ReminderStatus.SCHEDULED.value,
            ReminderRow.scheduled_at >= start,
            ReminderRow.scheduled_at < end,
            sort=[("scheduled_at", 1)],
        )

    async def find_active_twin(
        self,
        user_id: str,
        payload: StaticReminderPayload,
        repeat: str | None,
        scheduled_at: datetime,
    ) -> ReminderDocument | None:
        """Return the user's still-active reminder with this exact text and schedule, if any."""
        return await self._find_one(
            ReminderRow.user_id == user_id,
            ReminderRow.status.in_([status.value for status in ACTIVE_REMINDER_STATUSES]),
            ReminderRow.title == payload.title,
            ReminderRow.body == payload.body,
            ReminderRow.repeat.is_not_distinct_from(repeat),
            ReminderRow.scheduled_at == scheduled_at,
        )

    async def find_paused_for_reason(
        self, user_id: str, reason: DeactivationReason
    ) -> list[ReminderDocument]:
        """Return the reminders the system paused for reason; a pause the user made carries none."""
        return await self._find(
            ReminderRow.user_id == user_id,
            ReminderRow.status == ReminderStatus.PAUSED.value,
            ReminderRow.pause_reason == reason.value,
        )

    async def find_stale_executing(self, cutoff: datetime) -> list[ReminderDocument]:
        """Reminders wedged in EXECUTING since before cutoff (a worker died mid-fire)."""
        return await self._find(
            ReminderRow.status == ReminderStatus.EXECUTING.value,
            ReminderRow.updated_at < cutoff,
        )

    # ----------------------------------------------------------------- writes

    async def claim_for_execution(
        self, reminder_id: str, *, expected_scheduled_at: datetime | None = None
    ) -> bool:
        """Atomically claim a scheduled reminder for a fire (SCHEDULED -> EXECUTING).

        False means another worker claimed it first: the UPDATE's status guard makes this
        exactly-once despite routine duplicate ARQ jobs. expected_scheduled_at pins the
        occurrence, since a RECURRING reminder re-arms immediately and a late sibling job
        would otherwise double-fire it.
        """
        where = [
            self._identity_is(reminder_id),
            ReminderRow.status == ReminderStatus.SCHEDULED.value,
        ]
        if expected_scheduled_at is not None:
            start, end = occurrence_bounds(expected_scheduled_at)
            where += [ReminderRow.scheduled_at >= start, ReminderRow.scheduled_at < end]
        claimed = await self._update_one(_StatusWrite(status=ReminderStatus.EXECUTING), *where)
        return claimed is not None

    async def update_for_user(
        self, reminder_id: str, user_id: str, update: ReminderUpdate
    ) -> ReminderDocument | None:
        """Apply update to the user's reminder; None when no matching reminder exists."""
        return await self._apply_update(reminder_id, update, ReminderRow.user_id == user_id)

    async def set_status(
        self,
        reminder_id: str,
        status: ReminderStatus,
        *,
        user_id: str | None = None,
        occurrence_count: int | None = None,
        scheduled_at: datetime | None = None,
        pause_reason: DeactivationReason | None = None,
    ) -> bool:
        """Set a reminder's status plus the scheduler's re-arm fields (occurrence_count, scheduled_at).

        user_id adds the owner guard where the caller has one (e.g. cancel); the worker
        paths update by id alone. pause_reason accompanies a system pause. A None re-arm
        field is left as stored.
        """
        write = _StatusWrite(status=status)
        if occurrence_count is not None:
            write.occurrence_count = occurrence_count
        if scheduled_at is not None:
            write.scheduled_at = scheduled_at
        if pause_reason is not None:
            write.pause_reason = pause_reason
        where = [self._identity_is(reminder_id)]
        if user_id:
            where.append(ReminderRow.user_id == user_id)
        return await self._update_one(write, *where) is not None

    async def clear_cutoffs_set_at_creation(
        self, lifetime: timedelta, slack: timedelta, *, apply: bool
    ) -> int:
        """Clear stop_after on unfinished reminders where it is lifetime after creation, give or take slack.

        A computed moment carries microseconds; one a person chose is a whole second, and is kept.
        Returns how many match; without apply nothing is written.
        """
        where = (
            ReminderRow.status.in_(_UNFINISHED),
            (ReminderRow.stop_after - ReminderRow.created_at).between(
                lifetime - slack, lifetime + slack
            ),
            func.date_trunc(_SECOND, ReminderRow.stop_after) != ReminderRow.stop_after,
        )
        if not apply:
            return await self._count(*where)
        return await self._rowcount(self._update_statement(ReminderUpdate(stop_after=None), *where))

    async def delete_finished_before(self, cutoff: datetime) -> int:
        """Delete completed/cancelled reminders last updated before cutoff, returning the count deleted."""
        return await self._delete_where(
            ReminderRow.status.in_(_FINISHED), ReminderRow.updated_at < cutoff
        )


reminder_repository = RemindersRepository()
