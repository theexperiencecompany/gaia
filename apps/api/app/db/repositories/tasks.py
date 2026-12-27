"""Repository for the tasks table and the rows only a task has: checklist, links, apps and notes."""

from collections.abc import Collection, Sequence
from datetime import datetime
from typing import override

from pydantic import BaseModel
from sqlalchemy import (
    ColumnElement,
    SQLColumnExpression,
    Update,
    and_,
    case,
    delete,
    exists,
    func,
    inspect,
    literal,
    null,
    or_,
    select,
    union_all,
    update,
)
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.constants.briefing import BRIEFING_RHYTHM_TASK_KEYS
from app.constants.integrations import IntegrationStatus
from app.constants.task_work import TaskCompleter
from app.constants.tasks import (
    TASK_OPEN_MAX,
    TIDY_AFTER,
    TaskAssignee,
    TaskDelivery,
    TaskDocumentKind,
    TaskOrigin,
    TriggerStatus,
)
from app.db.day_buckets import day_of, in_window, per_day
from app.db.repositories.account_deletions import owner_stays
from app.db.repositories.postgres_base import ASCENDING, DESCENDING, UserScopedPostgresRepository
from app.db.tables.identity import UserRow
from app.db.tables.integrations import IntegrationRow, UserIntegrationRow
from app.db.tables.tasks import (
    TaskAppRow,
    TaskAskedOnceRow,
    TaskAskRow,
    TaskChecklistItemRow,
    TaskDocumentRow,
    TaskLinkRow,
    TaskMailCursorRow,
    TaskMailThreadRow,
    TaskRow,
    TaskRunRow,
    TaskTriggerRow,
)
from app.db.tables.vectors import TaskEmbedding
from app.db.unit_of_work import unit_of_work
from app.models.brief_pool_models import ThreadActivity
from app.models.external_ref_models import ExternalRef, ExternalRefSource
from app.models.mail_thread_models import MailThread, SavedDraft
from app.models.scheduler_models import DeactivationReason
from app.models.task_models import (
    ChecklistItem,
    DeskProgress,
    TaskApp,
    TaskDocument,
    TaskLink,
    TaskNote,
    TaskProgress,
    TaskUpdate,
)
from shared.py.ids import new_object_id

_NEWEST_FIRST = [("created_at", DESCENDING), ("id", DESCENDING)]
#: A live task about a mail thread, in the words of the open-ref index too, so that answers it.
_FOLLOWS_MAIL = and_(
    TaskRow.external_ref_source == ExternalRefSource.GMAIL_THREAD.value,
    TaskRow.external_ref_id.is_not(None),
    TaskRow.completed_at.is_(None),
    TaskRow.is_live.is_(True),
)
#: What the user is shown as a task. The briefs are not, nor one GAIA set up and had to switch off
#: before it ever ran.
IS_SHOWN = and_(
    or_(TaskRow.system_key.is_(None), TaskRow.system_key.not_in(BRIEFING_RHYTHM_TASK_KEYS)),
    or_(
        TaskRow.system_key.is_(None),
        TaskRow.pause_reason.is_(None),
        exists().where(TaskRunRow.task_id == TaskRow.id, TaskRunRow.user_id == TaskRow.user_id),
    ),
)
_DONE_LAST_FIRST = [("completed_at", DESCENDING), ("id", DESCENDING)]

#: The columns rows are read by.
_TASK = inspect(TaskRow).columns
_LINE = inspect(TaskChecklistItemRow).columns
_NOTE = inspect(TaskDocumentRow).columns
_USER = inspect(UserRow).columns
_MAIL_THREAD = inspect(TaskMailThreadRow).columns
_CURSOR = inspect(TaskMailCursorRow).columns
_ASKED = inspect(TaskAskedOnceRow).columns


#: What GAIA's clock notes on a task: nobody acted on it by that.
_ONLY_NOTED = frozenset({"reminded_at", "reminder_count", "seen_run_id", "tidy_asked_at"})
#: Switched off over something that is not about the task, which comes back with it.
_OFF_WITH_ALL = (
    DeactivationReason.USER_DORMANT.value,
    DeactivationReason.SUBSCRIPTION_LAPSED.value,
    DeactivationReason.MEMBER_REMOVED.value,
    DeactivationReason.OWNER_NOT_FOUND.value,
)


def _untouched(now: datetime) -> tuple[ColumnElement[bool], ...]:
    """Say which open tasks sit: left alone for long, not due later, and with nothing that will start them."""
    since = now - TIDY_AFTER
    will_start = exists().where(
        TaskTriggerRow.task_id == TaskRow.id,
        TaskTriggerRow.status == TriggerStatus.ACTIVE.value,
        # One that is switched off starts at nothing, whatever it once listened to.
        TaskRow.paused_at.is_(None),
    )
    is_running = exists().where(TaskRunRow.task_id == TaskRow.id, TaskRunRow.status == "running")
    return (
        TaskRow.completed_at.is_(None),
        TaskRow.activity_at <= since,
        TaskRow.parent_id.is_(None),
        TaskRow.system_key.is_(None),
        # Followed mail lets go of itself once it goes quiet.
        TaskRow.external_ref_source.is_(None),
        or_(TaskRow.due_at.is_(None), TaskRow.due_at <= since),
        or_(TaskRow.kept_until.is_(None), TaskRow.kept_until <= now),
        or_(TaskRow.pause_reason.is_(None), TaskRow.pause_reason.not_in(_OFF_WITH_ALL)),
        ~will_start,
        ~is_running,
    )


class TaskRepository(UserScopedPostgresRepository[TaskDocument, TaskUpdate]):
    table = TaskRow
    document_model = TaskDocument
    update_model = TaskUpdate
    uses_object_id = False

    @override
    def _update_statement(self, update: BaseModel, *where: ColumnElement[bool]) -> Update:
        """Move activity_at along with every write that means somebody acted on the task."""
        written = super()._update_statement(update, *where)
        if update.model_fields_set <= _ONLY_NOTED:
            return written
        return written.values(activity_at=func.now())

    async def touch(self, task_id: str) -> None:
        """Note that somebody acted on what hangs on a task: a line of its checklist, or a run of it."""
        await self._execute(
            update(TaskRow).where(TaskRow.id == task_id).values(activity_at=func.now())
        )

    async def owners_of_untouched(self, now: datetime) -> dict[str, str | None]:
        """Return everyone who has a task nobody touches, with their timezone."""
        rows = await self._rows(
            select(TaskRow.user_id, UserRow.timezone)
            .join(UserRow)
            .where(*_untouched(now), owner_stays(TaskRow.user_id))
            .distinct()
        )
        return {str(row[_TASK.user_id]): row[_USER.timezone] for row in rows}

    async def untouched(self, user_id: str, now: datetime) -> list[TaskDocument]:
        """Return the user's open tasks that nobody touches and nothing will start, the longest left first."""
        return await self._find(
            TaskRow.user_id == user_id,
            *_untouched(now),
            sort=[("activity_at", ASCENDING), ("id", ASCENDING)],
        )

    async def list_let_go(self, user_id: str, closed_since: datetime) -> list[TaskDocument]:
        """Return the tasks GAIA closed because nobody touched them, last closed first."""
        return await self._find(
            TaskRow.user_id == user_id,
            TaskRow.completed_at >= closed_since,
            TaskRow.completed_by == TaskCompleter.SYSTEM.value,
            TaskRow.tidy_asked_at.is_not(None),
            sort=_DONE_LAST_FIRST,
        )

    async def lock(self, task_id: str, *, user_id: str) -> TaskDocument | None:
        """Read a task and hold it until the unit ends, so edits of one task take turns."""
        return await self._one(
            self._document_select()
            .where(TaskRow.id == task_id, TaskRow.user_id == user_id)
            .with_for_update(key_share=True)
        )

    async def list_open(self, user_id: str, *, limit: int = TASK_OPEN_MAX) -> list[TaskDocument]:
        """Return the open tasks and subtasks the user is shown, newest first."""
        return await self._find(
            TaskRow.user_id == user_id,
            TaskRow.completed_at.is_(None),
            IS_SHOWN,
            sort=_NEWEST_FIRST,
            limit=limit,
        )

    async def list_done(
        self,
        user_id: str,
        *,
        limit: int,
        since: datetime | None = None,
        before: datetime | None = None,
    ) -> list[TaskDocument]:
        """Return the finished tasks the user is shown, last finished first."""
        window: list[ColumnElement[bool]] = [TaskRow.completed_at.is_not(None)]
        if since is not None:
            window.append(TaskRow.completed_at >= since)
        if before is not None:
            window.append(TaskRow.completed_at < before)
        return await self._find(
            TaskRow.user_id == user_id, IS_SHOWN, *window, sort=_DONE_LAST_FIRST, limit=limit
        )

    async def list_unread(self, user_id: str, finished_since: datetime) -> list[TaskDocument]:
        """Return the tasks GAIA finished whose result the user has not read yet, last finished first."""
        has_result = exists().where(
            TaskAskRow.task_id == TaskRow.id, TaskAskRow.result.is_not(None)
        )
        return await self._find(
            TaskRow.user_id == user_id,
            IS_SHOWN,
            TaskRow.completed_by == TaskCompleter.GAIA.value,
            TaskRow.completed_at >= finished_since,
            has_result,
            sort=_DONE_LAST_FIRST,
        )

    async def due_to_ring(self, now: datetime, *, limit: int) -> list[TaskDocument]:
        """Return every user's own open tasks whose time has come and that have not rung for it."""
        return await self._find(
            TaskRow.due_at <= now,
            TaskRow.completed_at.is_(None),
            TaskRow.reminded_at.is_(None),
            TaskRow.due_time.is_not(None),
            TaskRow.delivery == TaskDelivery.NOW.value,
            TaskRow.assignee == TaskAssignee.USER.value,
            TaskRow.paused_at.is_(None),
            sort=[("due_at", ASCENDING), ("id", ASCENDING)],
            limit=limit,
        )

    async def past_last_day(self, now: datetime, *, limit: int) -> list[TaskDocument]:
        """Return every user's open tasks whose last day has passed."""
        return await self._find(
            TaskRow.expires_at <= now,
            TaskRow.completed_at.is_(None),
            TaskRow.paused_at.is_(None),
            sort=[("expires_at", ASCENDING), ("id", ASCENDING)],
            limit=limit,
        )

    async def ignored_since(self, rang_before: datetime, *, limit: int) -> list[TaskDocument]:
        """Return every user's reminders that rang before then, once, and are still open."""
        return await self._find(
            TaskRow.reminded_at <= rang_before,
            TaskRow.is_reminder.is_(True),
            TaskRow.reminder_count == 1,
            TaskRow.completed_at.is_(None),
            TaskRow.paused_at.is_(None),
            sort=[("reminded_at", ASCENDING), ("id", ASCENDING)],
            limit=limit,
        )

    async def system_tasks(self, user_id: str) -> list[TaskDocument]:
        """Return the tasks GAIA set up for the user, finished ones too."""
        return await self._find(TaskRow.user_id == user_id, TaskRow.system_key.is_not(None))

    async def told_in_brief(self, user_id: str) -> list[TaskDocument]:
        """Return the user's open tasks whose results wait for their brief, newest first."""
        return await self._find(
            TaskRow.user_id == user_id,
            TaskRow.completed_at.is_(None),
            TaskRow.assignee == TaskAssignee.GAIA.value,
            TaskRow.delivery == TaskDelivery.BRIEF.value,
            TaskRow.system_key.is_(None),
            TaskRow.external_ref_source.is_(None),
            sort=_NEWEST_FIRST,
        )

    async def live_of_gaia(self, user_id: str) -> list[TaskDocument]:
        """Return every task GAIA does for the user that is on."""
        return await self._find(
            TaskRow.user_id == user_id,
            TaskRow.completed_at.is_(None),
            TaskRow.is_live.is_(True),
            TaskRow.assignee == TaskAssignee.GAIA.value,
        )

    async def open_of_gaia(self, user_id: str) -> list[TaskDocument]:
        """Return the tasks GAIA does that are not finished, the lately touched first."""
        return await self._find(
            TaskRow.user_id == user_id,
            TaskRow.completed_at.is_(None),
            TaskRow.assignee == TaskAssignee.GAIA.value,
            sort=[("activity_at", DESCENDING), ("id", DESCENDING)],
        )

    async def acting_for(self, user_id: str) -> list[TaskDocument]:
        """Return the live tasks that do anything on their own: GAIA's, and the user's reminders."""
        return await self._find(
            TaskRow.user_id == user_id,
            TaskRow.completed_at.is_(None),
            TaskRow.paused_at.is_(None),
            or_(TaskRow.assignee == TaskAssignee.GAIA.value, TaskRow.is_reminder),
        )

    async def count_made(self, user_id: str, assignee: TaskAssignee) -> int:
        """Return how many tasks for assignee the user has, without the ones GAIA set up by itself."""
        [made] = await self._scalars(
            select(func.count()).where(
                TaskRow.user_id == user_id,
                TaskRow.assignee == assignee.value,
                TaskRow.system_key.is_(None),
                TaskRow.origin.is_distinct_from(TaskOrigin.SYSTEM.value),
            )
        )
        return int(str(made))

    async def using_app(self, user_id: str, integration_id: str) -> list[TaskDocument]:
        """Return the user's open tasks that use an app."""
        return await self._find(
            TaskRow.user_id == user_id,
            TaskRow.completed_at.is_(None),
            exists().where(
                TaskAppRow.task_id == TaskRow.id, TaskAppRow.integration_id == integration_id
            ),
        )

    async def paused_for(self, user_id: str, reason: DeactivationReason) -> list[TaskDocument]:
        """Return the open tasks GAIA switched off for reason."""
        return await self._find(
            TaskRow.user_id == user_id,
            TaskRow.completed_at.is_(None),
            TaskRow.pause_reason == reason.value,
            sort=[("id", ASCENDING)],
        )

    async def list_children(self, user_id: str, parent_id: str) -> list[TaskDocument]:
        """Return a task's subtasks in the order they were made."""
        return await self._find(
            TaskRow.user_id == user_id,
            TaskRow.parent_id == parent_id,
            sort=[("created_at", ASCENDING)],
        )

    async def titles(self, user_id: str, task_ids: Collection[str]) -> dict[str, str]:
        """Return the titles of those of task_ids the user owns."""
        rows = await self._rows(
            select(TaskRow.id, TaskRow.title).where(
                TaskRow.id.in_(sorted(task_ids)), TaskRow.user_id == user_id
            )
        )
        return {str(row[_TASK.id]): str(row[_TASK.title]) for row in rows}

    # ---- checklist ----

    async def checklist(self, task_id: str) -> list[ChecklistItem]:
        """Return one task's checklist, in order."""
        return (await self.checklists([task_id])).get(task_id, [])

    async def checklists(self, task_ids: Collection[str]) -> dict[str, list[ChecklistItem]]:
        """Return the checklist of each task that has one, in order."""
        rows = await self._rows(
            select(
                TaskChecklistItemRow.task_id,
                TaskChecklistItemRow.id,
                TaskChecklistItemRow.title,
                TaskChecklistItemRow.completed,
            )
            .where(TaskChecklistItemRow.task_id.in_(sorted(task_ids)))
            .order_by(TaskChecklistItemRow.position)
        )
        lists: dict[str, list[ChecklistItem]] = {}
        for row in rows:
            item = ChecklistItem(
                id=row[_LINE.id],
                title=row[_LINE.title],
                completed=row[_LINE.completed],
            )
            lists.setdefault(str(row[_LINE.task_id]), []).append(item)
        return lists

    @unit_of_work
    async def add_checklist_items(self, task_id: str, items: Sequence[ChecklistItem]) -> None:
        """Put items at the end. The caller holds the task's lock, so two adds can't take one place."""
        if not items:
            return
        free = (
            select(func.coalesce(func.max(TaskChecklistItemRow.position) + 1, 0))
            .where(TaskChecklistItemRow.task_id == task_id)
            .scalar_subquery()
        )
        await self._execute(
            pg_insert(TaskChecklistItemRow).values(
                [
                    {"task_id": task_id, "position": free + place, **item.model_dump()}
                    for place, item in enumerate(items)
                ]
            )
        )
        await self.touch(task_id)

    @unit_of_work
    async def edit_checklist_item(
        self,
        task_id: str,
        item_id: str,
        *,
        title: str | None = None,
        completed: bool | None = None,
        position: int | None = None,
    ) -> bool:
        """Change one line and leave the others as they are; False when it is not there."""
        order = [item.id for item in await self.checklist(task_id)]
        if item_id not in order:
            return False
        changes = {"title": title, "completed": completed}
        values = {name: value for name, value in changes.items() if value is not None}
        if values:
            await self._execute(
                update(TaskChecklistItemRow)
                .where(TaskChecklistItemRow.task_id == task_id, TaskChecklistItemRow.id == item_id)
                .values(values)
            )
        if position is not None:
            order.remove(item_id)
            order.insert(position, item_id)
            places = {each: place for place, each in enumerate(order)}
            await self._execute(
                update(TaskChecklistItemRow)
                .where(TaskChecklistItemRow.task_id == task_id)
                .values(position=case(places, value=TaskChecklistItemRow.id))
            )
        await self.touch(task_id)
        return True

    @unit_of_work
    async def remove_checklist_item(self, task_id: str, item_id: str) -> bool:
        """Take one line off; False when it is not there."""
        removed = await self._rowcount(
            delete(TaskChecklistItemRow).where(
                TaskChecklistItemRow.task_id == task_id, TaskChecklistItemRow.id == item_id
            )
        )
        if removed:
            await self.touch(task_id)
        return removed > 0

    async def progress(self, task_ids: Collection[str]) -> dict[str, TaskProgress]:
        """Count each task's checklist items and subtasks together, done and in all."""
        ids = sorted(task_ids)
        parts = union_all(
            select(TaskChecklistItemRow.task_id, TaskChecklistItemRow.completed).where(
                TaskChecklistItemRow.task_id.in_(ids)
            ),
            select(TaskRow.parent_id, TaskRow.completed_at.is_not(None)).where(
                TaskRow.parent_id.in_(ids)
            ),
        ).subquery()
        total, done = func.count(), func.count().filter(parts.c.completed)
        rows = await self._rows(select(parts.c.task_id, total, done).group_by(parts.c.task_id))
        return {
            str(row[parts.c.task_id]): TaskProgress(done=row[done], total=row[total])
            for row in rows
        }

    # ---- apps ----

    async def apps(
        self, user_id: str, task_ids: Collection[str], *, with_heard: bool = False
    ) -> dict[str, list[TaskApp]]:
        """Return the apps each task uses, with whether the user has each connected.

        with_heard adds those it only listens to: a run can do without them.
        """
        ids = sorted(task_ids)
        listened = select(
            TaskTriggerRow.task_id,
            TaskTriggerRow.integration_id,
            # No place of its own, which sorts it after those that have one.
            null(),
        ).where(
            TaskTriggerRow.task_id.in_(ids),
            TaskTriggerRow.status != TriggerStatus.ENDED.value,
            literal(with_heard),
        )
        own = select(TaskAppRow.task_id, TaskAppRow.integration_id, TaskAppRow.position).where(
            TaskAppRow.task_id.in_(ids)
        )
        both = own.union_all(listened).subquery()
        used = (
            select(both.c.task_id, both.c.integration_id, func.min(both.c.position).label("place"))
            .group_by(both.c.task_id, both.c.integration_id)
            .subquery()
        )
        rows = await self._rows(
            select(
                used.c.task_id,
                used.c.integration_id,
                IntegrationRow.name,
                func.coalesce(
                    UserIntegrationRow.status == IntegrationStatus.CONNECTED.value, False
                ).label("is_connected"),
                func.coalesce(
                    UserIntegrationRow.status == IntegrationStatus.EXPIRED.value, False
                ).label("is_expired"),
            )
            .join(IntegrationRow, IntegrationRow.integration_id == used.c.integration_id)
            .outerjoin(
                UserIntegrationRow,
                and_(
                    UserIntegrationRow.integration_id == used.c.integration_id,
                    UserIntegrationRow.user_id == user_id,
                ),
            )
            .order_by(used.c.place, used.c.integration_id)
        )
        apps: dict[str, list[TaskApp]] = {}
        for row in rows:
            apps.setdefault(str(row[used.c.task_id]), []).append(TaskApp.model_validate(dict(row)))
        return apps

    @unit_of_work
    async def replace_apps(self, task_id: str, integration_ids: Sequence[str]) -> None:
        """Make integration_ids the apps the task uses, in this order; an unknown id fails its key."""
        await self._execute(delete(TaskAppRow).where(TaskAppRow.task_id == task_id))
        if integration_ids:
            await self._execute(
                pg_insert(TaskAppRow).values(
                    [
                        {"task_id": task_id, "integration_id": app, "position": position}
                        for position, app in enumerate(dict.fromkeys(integration_ids))
                    ]
                )
            )

    # ---- links and notes ----

    async def related(self, user_id: str, task_id: str) -> list[TaskLink]:
        """Return the tasks this one builds on, in order."""
        rows = await self._rows(
            select(TaskRow.id, TaskRow.title)
            .join(TaskLinkRow, TaskLinkRow.related_task_id == TaskRow.id)
            .where(TaskLinkRow.task_id == task_id, TaskLinkRow.user_id == user_id)
            .order_by(TaskLinkRow.position)
        )
        return [TaskLink.model_validate(dict(row)) for row in rows]

    async def add_links(self, user_id: str, task_id: str, related_ids: Sequence[str]) -> None:
        """Link a task to the ones it builds on, after those it already has."""
        if not related_ids:
            return
        free = (
            select(func.coalesce(func.max(TaskLinkRow.position) + 1, 0))
            .where(TaskLinkRow.task_id == task_id)
            .scalar_subquery()
        )
        await self._execute(
            pg_insert(TaskLinkRow)
            .values(
                [
                    {
                        "task_id": task_id,
                        "related_task_id": related,
                        "user_id": user_id,
                        "position": free + place,
                    }
                    for place, related in enumerate(dict.fromkeys(related_ids))
                ]
            )
            .on_conflict_do_nothing()
        )

    async def notes(self, task_id: str) -> list[TaskNote]:
        """Return the files GAIA keeps about a task."""
        rows = await self._rows(
            select(TaskDocumentRow.kind, TaskDocumentRow.body, TaskDocumentRow.updated_at)
            .where(TaskDocumentRow.task_id == task_id)
            .order_by(TaskDocumentRow.kind)
        )
        return [TaskNote.model_validate(dict(row)) for row in rows]

    async def notes_of(self, task_ids: Collection[str], kind: TaskDocumentKind) -> dict[str, str]:
        """Return one kind of file for each task that has it."""
        rows = await self._rows(
            select(TaskDocumentRow.task_id, TaskDocumentRow.body).where(
                TaskDocumentRow.task_id.in_(sorted(task_ids)), TaskDocumentRow.kind == kind.value
            )
        )
        return {str(row[_NOTE.task_id]): str(row[_NOTE.body]) for row in rows}

    async def by_short_id(self, user_id: str, short_id: str) -> list[TaskDocument]:
        """Return the user's tasks whose id ends in short_id, as a notes folder is named."""
        return await self._find(
            TaskRow.user_id == user_id, TaskRow.id.endswith(short_id, autoescape=True)
        )

    async def replace_note(
        self, task_id: str, note: TaskNote | None, kind: TaskDocumentKind, body: str
    ) -> bool:
        """Replace a file read earlier as note; False when it was written again since."""
        if note is None:
            made = await self._rowcount(
                pg_insert(TaskDocumentRow)
                .values(task_id=task_id, kind=kind.value, body=body)
                .on_conflict_do_nothing()
            )
            return made > 0
        same = (
            TaskDocumentRow.task_id == task_id,
            TaskDocumentRow.kind == kind.value,
            TaskDocumentRow.updated_at == note.updated_at,
        )
        change = (
            update(TaskDocumentRow).where(*same).values(body=body)
            if body.strip()
            else delete(TaskDocumentRow).where(*same)
        )
        return await self._rowcount(change) > 0

    async def page_lacking_vectors(
        self, after_id: str | None, *, limit: int, user_id: str | None, model: str
    ) -> list[TaskDocument]:
        """Return one id-ordered page of the tasks search cannot find under model yet."""
        return await self._find(
            ~exists().where(TaskEmbedding.task_id == TaskRow.id, TaskEmbedding.model == model),
            *(() if user_id is None else (TaskRow.user_id == user_id,)),
            *(() if after_id is None else (TaskRow.id > after_id,)),
            sort=[("id", ASCENDING)],
            limit=limit,
        )

    async def notes_changed_at(self, task_ids: Collection[str]) -> dict[str, datetime]:
        """Return when GAIA last wrote any file about each task that has one."""
        newest = func.max(TaskDocumentRow.updated_at)
        rows = await self._rows(
            select(TaskDocumentRow.task_id, newest)
            .where(TaskDocumentRow.task_id.in_(sorted(task_ids)))
            .group_by(TaskDocumentRow.task_id)
        )
        return {str(row[_NOTE.task_id]): row[newest] for row in rows}

    async def threads_by_day(self, user_id: str, day_starts: Sequence[datetime]) -> ThreadActivity:
        """Return how many mail threads GAIA took on and saw through on each day.

        One that went quiet and was let go was not seen through.
        """

        async def per_day_of(
            moment: SQLColumnExpression[datetime | None], *only: ColumnElement[bool]
        ) -> list[int]:
            day, count = day_of(moment, day_starts).label("day"), func.count().label("count")
            rows = await self._rows(
                select(day, count)
                .where(
                    TaskRow.user_id == user_id,
                    TaskRow.external_ref_source == ExternalRefSource.GMAIL_THREAD.value,
                    in_window(moment, day_starts),
                    *only,
                )
                .group_by(day)
            )
            return per_day([(row[day], row[count]) for row in rows], day_starts)

        return ThreadActivity(
            taken=await per_day_of(TaskRow.created_at),
            closed=await per_day_of(
                TaskRow.completed_at,
                TaskRow.completed_by.is_distinct_from(TaskCompleter.SYSTEM.value),
            ),
        )

    async def write_note(self, task_id: str, kind: TaskDocumentKind, body: str) -> None:
        """Make body the whole of one of a task's files; blank takes the file away."""
        if not body.strip():
            await self._execute(
                delete(TaskDocumentRow).where(
                    TaskDocumentRow.task_id == task_id, TaskDocumentRow.kind == kind.value
                )
            )
            return
        note = pg_insert(TaskDocumentRow).values(task_id=task_id, kind=kind.value, body=body)
        await self._execute(
            note.on_conflict_do_update(
                index_elements=[TaskDocumentRow.task_id, TaskDocumentRow.kind],
                set_={"body": note.excluded.body},
            )
        )

    # ---- the outside object a task is about ----

    async def latest_about(self, user_id: str, ref: ExternalRef) -> TaskDocument | None:
        """Return the newest task about an outside object, an open one first."""
        found = await self._find(
            TaskRow.user_id == user_id,
            TaskRow.external_ref_source == ref.source.value,
            TaskRow.external_ref_id == ref.id,
            sort=_NEWEST_FIRST,
        )
        return next((task for task in found if task.completed_at is None), next(iter(found), None))

    async def about_thread(self, user_id: str, thread_id: str) -> list[TaskDocument]:
        """Return the tasks about one mail thread, whichever account it is in."""
        return await self._find(
            TaskRow.user_id == user_id,
            TaskRow.external_ref_source == ExternalRefSource.GMAIL_THREAD.value,
            TaskRow.external_ref_id == thread_id,
            sort=_NEWEST_FIRST,
        )

    async def followed_threads(self, user_id: str) -> list[TaskDocument]:
        """Return the user's live tasks about a mail thread."""
        return await self._find(TaskRow.user_id == user_id, _FOLLOWS_MAIL)

    async def followers_of_mail(self) -> dict[str, str | None]:
        """Return every user with a followed mail thread, and the time zone they live in."""
        rows = await self._rows(
            select(TaskRow.user_id, UserRow.timezone)
            .join(UserRow)
            .where(_FOLLOWS_MAIL, owner_stays(TaskRow.user_id))
            .distinct()
        )
        return {str(row[_TASK.user_id]): row[_USER.timezone] for row in rows}

    async def mail_thread(self, task_id: str) -> MailThread | None:
        """Return where a mail thread's task stands with its thread; None before its first look."""
        found = await self._rows(
            select(TaskMailThreadRow.__table__).where(TaskMailThreadRow.task_id == task_id)
        )
        if not found:
            return None
        row = found[0]
        draft = {name: row[name] for name in SavedDraft.model_fields}
        return MailThread(
            **{name: row[name] for name in MailThread.model_fields if name != "draft"},
            # Its ids are there together or not at all.
            draft=SavedDraft.model_validate(draft) if row[_MAIL_THREAD.draft_id] else None,
        )

    async def keep_mail_thread(self, task_id: str, thread: MailThread) -> None:
        """Store where a mail thread's task stands with its thread."""
        draft = thread.draft
        kept: dict[str, object] = {
            "last_message_id": thread.last_message_id,
            "draft_id": draft.draft_id if draft else None,
            "draft_message_id": draft.draft_message_id if draft else None,
            "draft_for": draft.draft_for if draft else None,
            "draft_thread_id": draft.draft_thread_id if draft else None,
            "nudged_for": thread.nudged_for,
            "asked_for": thread.asked_for,
        }
        await self._execute(
            pg_insert(TaskMailThreadRow)
            .values(task_id=task_id, **kept)
            .on_conflict_do_update(index_elements=[TaskMailThreadRow.task_id], set_=kept)
        )

    async def desk_progress(self, task_id: str) -> DeskProgress:
        """Return how far the Inbox desk has read each account, and what it asked once."""
        cursors = await self._rows(
            select(TaskMailCursorRow.account, TaskMailCursorRow.processed_at).where(
                TaskMailCursorRow.task_id == task_id
            )
        )
        asked = await self._rows(
            select(TaskAskedOnceRow.question, TaskAskedOnceRow.asked_on).where(
                TaskAskedOnceRow.task_id == task_id
            )
        )
        return DeskProgress(
            processed_at={row[_CURSOR.account]: row[_CURSOR.processed_at] for row in cursors},
            asked={row[_ASKED.question]: row[_ASKED.asked_on] for row in asked},
        )

    @unit_of_work
    async def note_desk_progress(self, task_id: str, made: DeskProgress) -> None:
        """Move the desk's cursors forward, never back, and keep the first day it asked each question."""
        if made.processed_at:
            cursors = pg_insert(TaskMailCursorRow).values(
                [
                    {"task_id": task_id, "account": account, "processed_at": at}
                    for account, at in sorted(made.processed_at.items())
                ]
            )
            await self._execute(
                cursors.on_conflict_do_update(
                    index_elements=[TaskMailCursorRow.task_id, TaskMailCursorRow.account],
                    set_={
                        "processed_at": func.greatest(
                            TaskMailCursorRow.processed_at, cursors.excluded.processed_at
                        )
                    },
                )
            )
        if made.asked:
            await self._execute(
                pg_insert(TaskAskedOnceRow)
                .values(
                    [
                        {"task_id": task_id, "question": question.value, "asked_on": day}
                        for question, day in made.asked.items()
                    ]
                )
                .on_conflict_do_nothing()
            )

    async def whose_checklist_says(self, task_ids: Collection[str], words: str) -> set[str]:
        """Return which of task_ids have words somewhere in their checklist, whatever the case."""
        found = await self._scalars(
            select(TaskChecklistItemRow.task_id)
            .where(
                TaskChecklistItemRow.task_id.in_(sorted(task_ids)),
                func.strpos(func.lower(TaskChecklistItemRow.title), words.lower()) > 0,
            )
            .distinct()
        )
        return {str(task_id) for task_id in found}


def new_task_id() -> str:
    """Mint a task's id."""
    return new_object_id()


task_repository = TaskRepository()
