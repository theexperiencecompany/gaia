"""Repository for task_triggers: what starts or wakes a task, with its watch or webhook."""

from collections.abc import Collection, Sequence
from datetime import datetime, timedelta
from typing import override

from sqlalchemy import (
    ColumnElement,
    Text,
    cast,
    exists,
    func,
    literal_column,
    or_,
    select,
    update,
)
from sqlalchemy.dialects.postgresql import JSONB, insert as pg_insert
from sqlalchemy.engine import RowMapping

from app.constants.tasks import EVENT_KINDS, TriggerKind, TriggerStatus, WebhookSigning
from app.db.repositories.account_deletions import owner_stays
from app.db.repositories.gate_skips import TRIGGER_SKIPS, stored_gate
from app.db.repositories.postgres_base import ASCENDING, UserScopedPostgresRepository
from app.db.tables.identity import UserRow
from app.db.tables.tasks import (
    TaskRow,
    TaskRunRow,
    TaskTriggerHoldRow,
    TaskTriggerRow,
    TaskWatchRow,
    TaskWebhookRow,
)
from app.db.typed_sql import typed_sql
from app.db.unit_of_work import unit_of_work
from app.models.task_models import (
    DueTrigger,
    TaskTriggerDocument,
    TaskTriggerUpdate,
    TaskWatch,
    TaskWebhook,
    WatchNote,
    WebhookLink,
)
from app.models.trigger_gate_models import GateSkipRecord
from app.models.watch_models import WatchKept

_THIS_TRIGGER: ColumnElement[str] = literal_column("task_triggers.id", Text())


def _noted(noted: WatchNote) -> dict[str, object]:
    """Return a note as columns: only what it says, its models as JSON."""
    said = noted.model_dump(exclude_unset=True, exclude={"source", "memory"})
    columns: dict[str, object] = {str(name): value for name, value in said.items()}
    if noted.source is not None:
        columns["source"] = noted.source.model_dump(mode="json", exclude={"pick"})
    if noted.memory is not None:
        columns["memory"] = noted.memory.model_dump(mode="json")
    return columns


def _side_row(
    table: type[TaskWatchRow] | type[TaskWebhookRow], fields: Collection[str]
) -> ColumnElement[object]:
    """Read a trigger's side row as one JSON object, or NULL when its kind has none."""
    pairs = [part for name in fields for part in (name, getattr(table, name))]
    return typed_sql(
        select(cast(func.jsonb_build_object(*pairs), JSONB))
        .where(table.trigger_id == _THIS_TRIGGER)
        .scalar_subquery()
    )


class TaskTriggerRepository(UserScopedPostgresRepository[TaskTriggerDocument, TaskTriggerUpdate]):
    table = TaskTriggerRow
    document_model = TaskTriggerDocument
    update_model = TaskTriggerUpdate
    uses_object_id = False
    composed_fields = frozenset({"watch", "webhook", "gate"})

    @override
    def _document_columns(self) -> list[ColumnElement[object]]:
        return [
            *super()._document_columns(),
            _side_row(TaskWatchRow, TaskWatch.model_fields).label("watch"),
            _side_row(TaskWebhookRow, TaskWebhook.model_fields).label("webhook"),
            TRIGGER_SKIPS.composed(
                TaskTriggerRow.gate, TaskTriggerRow.gate_skipped_count, [_THIS_TRIGGER]
            ).label("gate"),
        ]

    @override
    def _row_values(self, doc: TaskTriggerDocument) -> dict[str, object]:
        return {**super()._row_values(doc), "gate": stored_gate(doc.gate)}

    @override
    def _to_model(self, row: RowMapping) -> TaskTriggerDocument:
        return TaskTriggerDocument.model_validate(
            {
                name: row[name] if name in self.composed_fields else row[self._columns[name]]
                for name in TaskTriggerDocument.model_fields
            }
        )

    async def for_tasks(
        self, user_id: str, task_ids: Collection[str]
    ) -> dict[str, list[TaskTriggerDocument]]:
        """Return each task's triggers, oldest first."""
        found = await self._find(
            TaskTriggerRow.task_id.in_(sorted(task_ids)),
            TaskTriggerRow.user_id == user_id,
            sort=[("created_at", ASCENDING), ("id", ASCENDING)],
        )
        triggers: dict[str, list[TaskTriggerDocument]] = {}
        for trigger in found:
            triggers.setdefault(trigger.task_id, []).append(trigger)
        return triggers

    async def on_the_users_clock(self, user_id: str) -> list[TaskTriggerDocument]:
        """Return the user's repeats still to come that name no timezone of their own."""
        return await self._find(
            TaskTriggerRow.user_id == user_id,
            TaskTriggerRow.kind == TriggerKind.SCHEDULE.value,
            TaskTriggerRow.timezone.is_(None),
            TaskTriggerRow.next_fire_at.is_not(None),
        )

    async def of_app(self, user_id: str, integration_id: str) -> list[TaskTriggerDocument]:
        """Return the user's triggers that listen to an app."""
        return await self._find(
            TaskTriggerRow.user_id == user_id,
            TaskTriggerRow.kind == TriggerKind.EVENT.value,
            TaskTriggerRow.integration_id == integration_id,
        )

    async def stop_clocks(self, user_id: str, task_id: str) -> None:
        """Take a paused or finished task's triggers off the scheduler's list, keeping what they are."""
        await self._rowcount(
            update(TaskTriggerRow)
            .where(
                TaskTriggerRow.task_id == task_id,
                TaskTriggerRow.user_id == user_id,
                TaskTriggerRow.next_fire_at.is_not(None),
            )
            .values(next_fire_at=None)
        )

    async def due(self, now: datetime, *, limit: int) -> list[DueTrigger]:
        """Return the triggers whose time has come, longest due first.

        Everything but a repeat waits while its task is running; a repeat is due anyway, so the
        time it missed is written down.
        """
        is_running = (
            select(TaskRunRow.id)
            .where(TaskRunRow.task_id == TaskTriggerRow.task_id, TaskRunRow.status == "running")
            .exists()
        )
        rows = await self._rows(
            select(
                TaskTriggerRow.id,
                TaskTriggerRow.task_id,
                TaskTriggerRow.user_id,
                func.coalesce(TaskTriggerRow.timezone, UserRow.timezone).label("timezone"),
            )
            .join(UserRow, UserRow.id == TaskTriggerRow.user_id)
            .where(
                TaskTriggerRow.next_fire_at <= now,
                TaskTriggerRow.kind != TriggerKind.WATCH.value,
                or_(TaskTriggerRow.kind == TriggerKind.SCHEDULE.value, ~is_running),
            )
            .order_by(TaskTriggerRow.next_fire_at)
            .limit(limit)
        )
        return [DueTrigger.model_validate(dict(row)) for row in rows]

    async def listening(
        self, trigger_name: str, *, user_id: str | None, provider_trigger_id: str | None
    ) -> list[TaskTriggerDocument]:
        """Return the live triggers one app event may be for, on tasks the user has not switched off.

        Found by the user's account (Gmail registers no instance of its own) or by the provider's
        instance, which may serve more than one user.
        """
        whose = [
            clause
            for clause, given in (
                (TaskTriggerRow.user_id == user_id, user_id),
                (
                    TaskTriggerRow.provider_trigger_ids.contains([provider_trigger_id]),
                    provider_trigger_id,
                ),
            )
            if given
        ]
        if not whose:
            return []
        hears = exists().where(
            TaskRow.id == TaskTriggerRow.task_id,
            TaskRow.completed_at.is_(None),
            or_(TaskRow.paused_at.is_(None), TaskRow.pause_reason.is_not(None)),
        )
        return await self._find(
            TaskTriggerRow.trigger_name == trigger_name,
            TaskTriggerRow.status == TriggerStatus.ACTIVE.value,
            or_(*whose),
            hears,
            owner_stays(TaskTriggerRow.user_id),
            sort=[("task_id", ASCENDING), ("id", ASCENDING)],
        )

    async def add_watch(self, trigger_id: str, watch: TaskWatch, noted: WatchNote) -> None:
        """Give a watch trigger what it reads, how it decides and what is there now."""
        columns = {
            **watch.model_dump(exclude={"source", "condition"}),
            "source": watch.source.model_dump(mode="json", exclude={"pick"}),
            "condition": watch.condition.model_dump(mode="json"),
            **_noted(noted),
        }
        await self._execute(pg_insert(TaskWatchRow).values(trigger_id=trigger_id, **columns))

    async def system_task_due(self, user_id: str, system_key: str) -> datetime | None:
        """Return when one of GAIA's own tasks next starts for a user; None when it is off or not there."""
        (due,) = await self._scalars(
            select(func.min(TaskTriggerRow.next_fire_at)).where(
                TaskTriggerRow.user_id == user_id,
                exists().where(
                    TaskRow.id == TaskTriggerRow.task_id,
                    TaskRow.user_id == user_id,
                    TaskRow.system_key == system_key,
                ),
            )
        )
        return due if isinstance(due, datetime) else None

    async def due_between(
        self, system_key: str, *, after: datetime, until: datetime
    ) -> list[TaskTriggerDocument]:
        """Return the triggers that start one of GAIA's own tasks within a stretch of time."""
        is_theirs = exists().where(
            TaskRow.id == TaskTriggerRow.task_id, TaskRow.system_key == system_key
        )
        return await self._find(
            TaskTriggerRow.next_fire_at > after,
            TaskTriggerRow.next_fire_at <= until,
            is_theirs,
            sort=[("next_fire_at", ASCENDING)],
        )

    async def due_watches(self, now: datetime, *, limit: int) -> list[TaskTriggerDocument]:
        """Return the watches whose next check has come, longest due first."""
        return await self._find(
            TaskTriggerRow.next_fire_at <= now,
            TaskTriggerRow.kind == TriggerKind.WATCH.value,
            owner_stays(TaskTriggerRow.user_id),
            sort=[("next_fire_at", ASCENDING)],
            limit=limit,
        )

    async def claim_check(self, trigger: TaskTriggerDocument, next_check: datetime) -> bool:
        """Take a watch's due check, moving it to its next; False when another worker has it."""
        taken = await self._rowcount(
            update(TaskTriggerRow)
            .where(
                TaskTriggerRow.id == trigger.id,
                TaskTriggerRow.next_fire_at == trigger.next_fire_at,
            )
            .values(next_fire_at=next_check)
        )
        return taken > 0

    async def note_check(self, trigger_id: str, noted: WatchNote) -> None:
        """Remember what a check saw."""
        await self._rowcount(
            update(TaskWatchRow).where(TaskWatchRow.trigger_id == trigger_id).values(_noted(noted))
        )

    async def kept_of(self, trigger_id: str) -> WatchKept:
        """Return what a watch keeps of its source: where it reads, and all it has seen there."""
        [row] = await self._rows(
            select(TaskWatchRow.memory, TaskWatchRow.seen).where(
                TaskWatchRow.trigger_id == trigger_id
            )
        )
        return WatchKept.model_validate(dict(row))

    async def out_of_sight(self, now: datetime, *, limit: int) -> list[TaskTriggerDocument]:
        """Return the watches of live tasks past the time they had to be proven by, whose user does not know."""
        is_live = exists().where(TaskRow.id == TaskTriggerRow.task_id, TaskRow.is_live.is_(True))
        is_overdue = exists().where(
            TaskWatchRow.trigger_id == TaskTriggerRow.id,
            TaskWatchRow.prove_by <= now,
            TaskWatchRow.blind_told_at.is_(None),
        )
        return await self._find(
            TaskTriggerRow.kind == TriggerKind.WATCH.value,
            TaskTriggerRow.status == TriggerStatus.ACTIVE.value,
            is_overdue,
            is_live,
            owner_stays(TaskTriggerRow.user_id),
            sort=[("next_fire_at", ASCENDING)],
            limit=limit,
        )

    async def add_webhook(
        self, trigger_id: str, *, path_token: str, signing: WebhookSigning, secret: str | None
    ) -> None:
        """Give a webhook trigger its link; secret arrives already encrypted."""
        await self._execute(
            pg_insert(TaskWebhookRow).values(
                trigger_id=trigger_id,
                path_token=path_token,
                signing=signing.value,
                secret_encrypted=secret,
            )
        )

    async def set_signing(
        self, trigger_id: str, *, signing: WebhookSigning, secret: str | None
    ) -> None:
        """Change how a link's requests are checked; secret arrives already encrypted."""
        await self._execute(
            update(TaskWebhookRow)
            .where(TaskWebhookRow.trigger_id == trigger_id)
            .values(signing=signing.value, secret_encrypted=secret)
        )

    async def by_link(self, path_token: str) -> WebhookLink | None:
        """Return whose link this is and how its requests are checked."""
        rows = await self._rows(
            select(
                TaskWebhookRow.trigger_id,
                TaskTriggerRow.user_id,
                TaskWebhookRow.signing,
                TaskWebhookRow.secret_encrypted,
            )
            .join(TaskTriggerRow, TaskTriggerRow.id == TaskWebhookRow.trigger_id)
            .where(TaskWebhookRow.path_token == path_token)
        )
        return WebhookLink.model_validate(dict(rows[0])) if rows else None

    async def note_request(self, trigger_id: str, now: datetime) -> None:
        """Remember when a link was last called."""
        await self._rowcount(
            update(TaskWebhookRow)
            .where(TaskWebhookRow.trigger_id == trigger_id)
            .values(last_received_at=now)
        )

    async def set_provider_ids(self, trigger_id: str, user_id: str, ids: Sequence[str]) -> bool:
        """Store the provider's instances a trigger fires on; False when the trigger is gone."""
        stored = await self._rowcount(
            update(TaskTriggerRow)
            .where(TaskTriggerRow.id == trigger_id, TaskTriggerRow.user_id == user_id)
            .values(provider_trigger_ids=list(ids))
        )
        return stored > 0

    async def count_provider_references(self, provider_trigger_id: str) -> int:
        """How many triggers fire on one of the provider's instances, whoever they belong to."""
        return await self._count(
            TaskTriggerRow.provider_trigger_ids.contains([provider_trigger_id])
        )

    async def past_last_day(self, now: datetime, *, limit: int) -> list[TaskTriggerDocument]:
        """Return the live listeners and watches whose last day has passed; a clock ends itself when it next fires."""
        return await self._find(
            TaskTriggerRow.expires_at <= now,
            TaskTriggerRow.status == TriggerStatus.ACTIVE.value,
            TaskTriggerRow.kind.in_(
                sorted(kind.value for kind in {*EVENT_KINDS, TriggerKind.WATCH})
            ),
            sort=[("expires_at", ASCENDING), ("id", ASCENDING)],
            limit=limit,
        )

    async def hold_off(
        self, trigger_id: str, subject: str, now: datetime, holds_off: timedelta
    ) -> bool:
        """Take the one fire a subject may have within holds_off; False while an earlier one holds it."""
        claim = pg_insert(TaskTriggerHoldRow).values(
            trigger_id=trigger_id, subject=subject, claimed_at=now
        )
        taken = await self._rowcount(
            claim.on_conflict_do_update(
                index_elements=[TaskTriggerHoldRow.trigger_id, TaskTriggerHoldRow.subject],
                set_={"claimed_at": claim.excluded.claimed_at},
                where=TaskTriggerHoldRow.claimed_at <= now - holds_off,
            )
        )
        return taken > 0

    @unit_of_work
    async def remember_skip(self, trigger_id: str, user_id: str, skip: GateSkipRecord) -> None:
        """Count an event the trigger's Only if turned away, keeping the newest few."""
        counted = await self._rowcount(
            update(TaskTriggerRow)
            .where(TaskTriggerRow.id == trigger_id, TaskTriggerRow.user_id == user_id)
            .values(gate_skipped_count=TaskTriggerRow.gate_skipped_count + 1)
        )
        if counted:
            await self._rowcount(TRIGGER_SKIPS.insert_one([trigger_id], skip))
            await self._rowcount(TRIGGER_SKIPS.trim([trigger_id]))

    async def followers(self, user_id: str, task_id: str) -> list[TaskTriggerDocument]:
        """Return the live triggers that fire when a task finishes."""
        return await self._find(
            TaskTriggerRow.after_task_id == task_id,
            TaskTriggerRow.user_id == user_id,
            TaskTriggerRow.status == TriggerStatus.ACTIVE.value,
            sort=[("task_id", ASCENDING), ("id", ASCENDING)],
        )

    async def settle_events(self, task_id: str) -> None:
        """Take a task's event triggers off the scheduler's list, now that a run has their events."""
        await self._rowcount(
            update(TaskTriggerRow)
            .where(
                TaskTriggerRow.task_id == task_id,
                TaskTriggerRow.kind.in_(sorted(kind.value for kind in EVENT_KINDS)),
                TaskTriggerRow.next_fire_at.is_not(None),
            )
            .values(next_fire_at=None)
        )

    async def wake(self, trigger_ids: Collection[str], at: datetime) -> None:
        """Put triggers whose events are waiting on the scheduler's list, one that has ended included."""
        await self._rowcount(
            update(TaskTriggerRow)
            .where(TaskTriggerRow.id.in_(sorted(trigger_ids)))
            .values(next_fire_at=at)
        )

    async def leads_back(self, user_id: str, task_id: str, after_task_id: str) -> bool:
        """Whether after_task_id already waits, however indirectly, for task_id: following it would loop."""
        chain = (
            select(TaskTriggerRow.after_task_id.label("before"))
            .where(
                TaskTriggerRow.task_id == after_task_id,
                TaskTriggerRow.user_id == user_id,
                TaskTriggerRow.kind == TriggerKind.TASK.value,
            )
            .cte("chain", recursive=True)
        )
        chain = chain.union(
            select(TaskTriggerRow.after_task_id).where(
                TaskTriggerRow.task_id == chain.c.before,
                TaskTriggerRow.user_id == user_id,
                TaskTriggerRow.kind == TriggerKind.TASK.value,
            )
        )
        found = await self._scalars(
            select(chain.c.before).where(chain.c.before == task_id).limit(1)
        )
        return bool(found)


task_trigger_repository = TaskTriggerRepository()
