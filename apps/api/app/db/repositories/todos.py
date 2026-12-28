"""Repository for the todos table and its todo_subtasks and todo_trigger_subscriptions rows.

User-scoped and cached per user. A todo is read in one statement: its columns plus its subtasks
(in position order) and its watches (oldest first) as ordered JSON subqueries, with external_ref
and inbox_desk composed from their column groups. A write to child rows first locks the todo
row, so writes to one todo take turns, then refreshes the user's cache once its unit commits.
A write that changes a todo moves activity_at, the dormancy and recency clock, except a note
repair (replace_note_fields with touch=False). SQL builders live in todo_sql.py.
"""

from collections.abc import Collection, Mapping, Sequence
from datetime import date, datetime, timedelta
from typing import ClassVar, Literal, override

from pydantic import BaseModel, TypeAdapter
from sqlalchemy import (
    ColumnElement,
    SQLColumnExpression,
    Update,
    and_,
    delete,
    exists,
    func,
    insert,
    literal,
    or_,
    select,
    true,
    update as sql_update,
)
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import RowMapping
from sqlalchemy.orm import aliased

from app.constants.cache import TODO_CACHE_PREFIX
from app.constants.todos import (
    BLOCKING_LABEL,
    GAIA_TRACKED_LABEL,
    ONBOARDING_LABEL,
    TODO_STATS_LABEL_LIMIT,
    InboxDeskAsk,
)
from app.constants.triggers import TRIGGER_EVENT_STAMP_INTERVAL
from app.db.day_buckets import day_of, in_window, per_day
from app.db.gaps import found_first
from app.db.repositories.cache import CachePolicy, cached_query
from app.db.repositories.errors import RepositoryError
from app.db.repositories.gate_skips import WATCH_SKIPS, starts_fresh, stored_gate
from app.db.repositories.postgres_cached_base import CachedUserScopedPostgresRepository
from app.db.repositories.sql_arrays import appended_unique
from app.db.repositories.todo_sql import (
    DeskAccount,
    DeskQuestion,
    Reference,
    RepeatHold,
    Subtask,
    Todo,
    Watch,
    about,
    child_object,
    children_json,
    count_where,
    counts_by,
    desk_cursors,
    desk_questions,
    due_between,
    labelled,
    list_filter,
    not_tracked,
    open_or_completed_since,
    overdue,
    owned,
    referenced_ids,
    same_active_watch,
    shown,
    top_labels,
    watch_in_status,
    watch_values,
    watching,
)
from app.db.tables.productivity import TodoRow
from app.db.tables.vectors import CanvasEmbedding, TodoEmbedding
from app.db.unit_of_work import unit_of_work
from app.models.brief_pool_models import ThreadActivity
from app.models.scheduler_models import DeactivationReason
from app.models.todo_models import (
    ExternalRef,
    ExternalRefSource,
    SubTask,
    TodoCounts,
    TodoDayWindow,
    TodoDocument,
    TodoLabelCount,
    TodoPage,
    TodoSearchParams,
    TodoStats,
    TodoUpdate,
    TrackedTodoHead,
)
from app.models.trigger_gate_models import GateSkipRecord, TriggerGate
from app.models.trigger_subscription_models import (
    SubscriptionAction,
    TodoWatch,
    TriggerSubscription,
    TriggerSubscriptionStatus,
)

_SUBTASKS = "subtasks"
_REFERENCES = "references"
_WATCHES = "trigger_subscriptions"
_TODO_ID = "todo_id"
_HEAD_COLUMNS = tuple(name for name in TrackedTodoHead.model_fields if name != _REFERENCES)
_WATCH_OBJECT = child_object(Watch, tuple(TriggerSubscription.model_fields)).label("watch")
_EXTERNAL_REF = "external_ref"
_INBOX_DESK = "inbox_desk"
_TOTAL = "total"
_COMPLETED = "completed"
_COMPLETED_AT = "completed_at"
# A completed todo waits on nothing and is never scheduled (the completed_has_no_next_step CHECK).
_NO_NEXT_STEP: dict[str, object] = {"scheduled_at": None, "waiting_on": None}
_PAUSE_REASON = "pause_reason"
_ACTIVITY_AT = "activity_at"
_CREATED_AT = "created_at"
#: Columns read with every todo that no document field names: the external_ref and inbox_desk groups.
_GROUP_COLUMNS = (
    "external_ref_source",
    "external_ref_id",
    "external_ref_account",
)
_DESK_CURSORS = "inbox_desk_processed_at"
_DESK_QUESTIONS = "inbox_desk_asked"
_NEWEST_FIRST = [("created_at", -1), ("id", -1)]
_RECENTLY_ACTIVE_FIRST = [("activity_at", -1)]
_SHORT_ID_LENGTH = 8
_HEX = frozenset("0123456789abcdef")
_LABEL_COUNTS = TypeAdapter(list[TodoLabelCount])


def _subtasks_set_by(update: BaseModel) -> list[SubTask] | None:
    """Return the subtask list an update replaces, or None when it leaves them."""
    if isinstance(update, TodoUpdate) and _SUBTASKS in update.model_fields_set:
        return update.subtasks or []
    return None


def _references_set_by(update: BaseModel) -> list[str] | None:
    """Return the reference list an update replaces, or None when it leaves them."""
    if isinstance(update, TodoUpdate) and _REFERENCES in update.model_fields_set:
        return update.references or []
    return None


def _external_ref(row: RowMapping) -> dict[str, object] | None:
    if row[Todo.external_ref_source.key] is None:
        return None
    return {
        "source": row[Todo.external_ref_source.key],
        "id": row[Todo.external_ref_id.key],
        "account": row[Todo.external_ref_account.key],
    }


def _inbox_desk(row: RowMapping) -> dict[str, object] | None:
    cursors, questions = row[_DESK_CURSORS], row[_DESK_QUESTIONS]
    if not (cursors or questions):
        return None
    return {
        "processed_at": cursors or {},
        "asked": questions or {},
    }


def _facts_in_step(values: dict[str, object]) -> dict[str, object]:
    """Keep completed_at with completed and paused_at with pause_reason: each pair is one fact.

    Completing also ends the todo's next step, so no schedule outlives a done todo.
    """
    if _COMPLETED in values:
        if not values[_COMPLETED]:
            values["completed_at"] = None
        else:
            values.update(_NO_NEXT_STEP)
            if values.get(_COMPLETED_AT) is None:
                values["completed_at"] = func.coalesce(Todo.completed_at, func.now())
    if _PAUSE_REASON in values:
        paused = values[_PAUSE_REASON] is not None
        values["paused_at"] = func.coalesce(Todo.paused_at, func.now()) if paused else None
    return values


class TodosRepository(CachedUserScopedPostgresRepository[TodoDocument, TodoUpdate]):
    """The todos table repository (user-scoped, cached)."""

    table = TodoRow
    document_model = TodoDocument
    update_model = TodoUpdate
    blank_is_null = frozenset(("description", "activity_content"))
    uses_object_id = True
    cache_policy = CachePolicy(prefix=TODO_CACHE_PREFIX)
    composed_fields: ClassVar[frozenset[str]] = frozenset(
        {_SUBTASKS, _REFERENCES, _WATCHES, _EXTERNAL_REF, _INBOX_DESK}
    )

    # ------------------------------------------------------------- row <-> document mapping

    @override
    def _document_columns(self) -> list[ColumnElement[object]]:
        return [
            *super()._document_columns(),
            *(self._column(name) for name in _GROUP_COLUMNS),
            desk_cursors(_DESK_CURSORS),
            desk_questions(_DESK_QUESTIONS),
            referenced_ids(_REFERENCES),
            children_json(Subtask, tuple(SubTask.model_fields), Subtask.position, label=_SUBTASKS),
            # no mutate: TodoDocument sorts watches by created_at and id on read
            children_json(  # pragma: no mutate
                Watch,
                tuple(TriggerSubscription.model_fields),
                Watch.created_at,
                Watch.id,
                label=_WATCHES,
            ),
        ]

    @override
    def _to_model(self, row: RowMapping) -> TodoDocument:
        fields: dict[str, object] = {
            name: row[name]
            for name in TodoDocument.model_fields
            if name not in self.composed_fields
        }
        fields[_SUBTASKS] = row[_SUBTASKS] or []
        fields[_REFERENCES] = row[_REFERENCES] or []
        fields[_WATCHES] = row[_WATCHES] or []
        fields[_EXTERNAL_REF] = _external_ref(row)
        fields[_INBOX_DESK] = _inbox_desk(row)
        return TodoDocument.model_validate(fields)

    @override
    def _row_values(self, doc: TodoDocument) -> dict[str, object]:
        values = super()._row_values(doc)
        ref = doc.external_ref
        if ref is not None:
            values["external_ref_source"] = ref.source.value
            values["external_ref_id"] = ref.id
            values["external_ref_account"] = ref.account
        return values

    @override
    def _insert_values(self, doc: TodoDocument) -> dict[str, object]:
        values = super()._insert_values(doc)
        if values.get(_ACTIVITY_AT) is None:
            values[_ACTIVITY_AT] = values[_CREATED_AT]
        if doc.completed:
            values.update(_NO_NEXT_STEP)
            if doc.completed_at is None:
                values["completed_at"] = func.now()
        if doc.pause_reason is not None and doc.paused_at is None:
            values["paused_at"] = func.now()
        return values

    @override
    def _set_values(self, update: BaseModel) -> dict[str, object]:
        return _facts_in_step(super()._set_values(update))

    @override
    def _update_statement(self, update: BaseModel, *where: ColumnElement[bool]) -> Update:
        return super()._update_statement(update, *where).values(activity_at=func.now())

    # ------------------------------------------------------------- write primitives

    @unit_of_work
    @override
    async def create(self, doc: TodoDocument) -> TodoDocument:
        """Insert the todo, then its subtasks, watches and desk progress, in one unit."""
        desk = doc.inbox_desk
        stored = await super().create(doc)
        if not (
            doc.subtasks
            or doc.references
            or doc.trigger_subscriptions
            or (desk and (desk.processed_at or desk.asked))
        ):
            return stored
        await self._insert_subtasks(stored.id, doc.subtasks)
        await self._append_references(stored.id, doc.references)
        for subscription in doc.trigger_subscriptions:
            await self._insert_watch(stored.id, subscription)
        if desk is not None:
            await self._record_desk_progress(
                stored.id,
                desk.processed_at,
                {InboxDeskAsk(question): day for question, day in desk.asked.items()},
            )
        return await self._refresh(stored.id)

    async def _insert_watch(self, todo_id: str, subscription: TriggerSubscription) -> None:
        await self._rowcount(insert(Watch).values(watch_values(todo_id, subscription)))
        if (
            skips := WATCH_SKIPS.insert_all([todo_id, subscription.id], subscription.gate)
        ) is not None:
            await self._rowcount(skips)

    async def _insert_subtasks(self, todo_id: str, subtasks: Sequence[SubTask]) -> None:
        if not subtasks:
            return
        await self._rowcount(
            insert(Subtask).values(
                [
                    {"todo_id": todo_id, "position": position, **subtask.model_dump()}
                    for position, subtask in enumerate(subtasks)
                ]
            )
        )

    async def _append_references(self, todo_id: str, references: Sequence[str]) -> None:
        """Link the todos not yet referenced, after the existing ones, in the order given."""
        if not references:
            return
        [first_free] = await self._scalars(
            select(func.coalesce(func.max(Reference.position) + 1, 0)).where(
                Reference.todo_id == todo_id
            )
        )
        await self._rowcount(
            pg_insert(Reference)
            .values(
                [
                    {
                        "todo_id": todo_id,
                        "referenced_todo_id": referenced,
                        "position": int(str(first_free)) + position,
                    }
                    for position, referenced in enumerate(dict.fromkeys(references))
                ]
            )
            .on_conflict_do_nothing()
        )

    async def _refresh(self, todo_id: str) -> TodoDocument:
        """Read the todo as this unit left it and refresh the user's cache on commit."""
        stored = await self._find_one(Todo.id == todo_id)
        if stored is None:
            raise RepositoryError(f"todo {todo_id} vanished mid-write")
        await self._after_write([stored])
        return stored

    async def _lock(self, todo_id: str, user_id: str, *where: ColumnElement[bool]) -> bool:
        """Lock the user's todo row (when it matches where) for this unit, so child writes take turns."""
        # no mutate: SELECT NULL FOR UPDATE locks the same row
        lock = select(Todo.id).with_for_update()  # pragma: no mutate
        return bool(await self._scalars(lock.where(*owned(todo_id, user_id), *where)))

    async def _touch(self, todo_id: str, user_id: str, **values: object) -> None:
        """Mark the todo acted on now, setting values with it."""
        await self._rowcount(
            sql_update(Todo)
            .where(*owned(todo_id, user_id))
            .values(activity_at=func.now(), **values)
        )

    @unit_of_work
    async def _set(
        self, values: Mapping[str, object], *where: ColumnElement[bool], touch: bool = True
    ) -> TodoDocument | None:
        """Set column values on the todo matching where, returning it; None when none matched."""
        stamped = {**values, "activity_at": func.now()} if touch else dict(values)
        statement = (
            sql_update(Todo).where(*where).values(stamped).returning(*self._document_columns())
        )
        stored = await self._one(statement)
        if stored is not None:
            await self._after_write([stored])
        return stored

    @unit_of_work
    async def _update_all(
        self, update: TodoUpdate, *where: ColumnElement[bool]
    ) -> list[TodoDocument]:
        """Apply update to every todo matching where, replacing their subtasks and references when it sets them."""
        subtasks = _subtasks_set_by(update)
        references = _references_set_by(update)
        if subtasks is None and references is None:
            stored = await self._all(self._update_statement(update, *where))
            await self._after_write(stored)
            return stored
        values = {
            **_facts_in_step(self._dump(update, exclude_unset=True)),
            "activity_at": func.now(),
        }
        ids = [
            str(todo_id)
            for todo_id in await self._scalars(
                sql_update(Todo).where(*where).values(values).returning(Todo.id)
            )
        ]
        for todo_id in ids:
            if subtasks is not None:
                await self._rowcount(delete(Subtask).where(Subtask.todo_id == todo_id))
                await self._insert_subtasks(todo_id, subtasks)
            if references is not None:
                await self._rowcount(delete(Reference).where(Reference.todo_id == todo_id))
                await self._append_references(todo_id, references)
        refreshed = await self._find(Todo.id.in_(ids)) if ids else []
        await self._after_write(refreshed)
        return refreshed

    @override
    async def _update_one(
        self, update: BaseModel, *where: ColumnElement[bool]
    ) -> TodoDocument | None:
        # no mutate: _update_all gives the same result as the plain path
        if not isinstance(update, TodoUpdate) or (  # pragma: no mutate
            _subtasks_set_by(update) is None and _references_set_by(update) is None
        ):
            return await super()._update_one(update, *where)
        stored = await self._update_all(update, *where)
        return stored[0] if stored else None

    # ------------------------------------------------------------------ reads

    async def get_by_id(self, todo_id: str) -> TodoDocument | None:
        """Fetch a todo by id with no user scoping, for the system executor which has only the id.

        Prefer get(id, user_id=...) everywhere a user is in context.
        """
        return await self._find_one(Todo.id == todo_id)

    async def list_onboarding_todos(self, user_id: str, *, limit: int) -> list[TodoDocument]:
        """Return a user's onboarding-seeded todos, most-recently-created first."""
        return await self._find(
            Todo.user_id == user_id, labelled(ONBOARDING_LABEL), sort=_NEWEST_FIRST, limit=limit
        )

    async def find_by_ids(self, user_id: str, todo_ids: list[str]) -> list[TodoDocument]:
        """Return the user's todos whose ids are in todo_ids (order not preserved)."""
        if not todo_ids:
            return []
        return await self._find(Todo.id.in_(todo_ids), Todo.user_id == user_id)

    async def count_in_project(self, user_id: str, project_id: str) -> int:
        """How many of the user's todos belong to project_id."""
        return await self._count(Todo.user_id == user_id, Todo.project_id == project_id, shown())

    @override
    async def count_for_user(self, user_id: str) -> int:
        """How many todos the user has that they can see."""
        return await self._count(Todo.user_id == user_id, shown())

    @cached_query(TodoPage)
    async def list_page(
        self, *, user_id: str, params: TodoSearchParams, inbox_project_id: str | None
    ) -> TodoPage:
        """Return one page of todos (newest first) plus the unpaginated total, in one statement.

        Covers text and filter queries; semantic/hybrid search is a vector concern handled
        above the repository. The count left-joins the page, so a page past the end still
        reads the total.
        """
        filters = list_filter(user_id, params, inbox_project_id)
        # pragma: no mutate start — an alias nothing reads by name
        counted = select(func.count().label(_TOTAL)).where(*filters).subquery("counted")
        # pragma: no mutate end
        paged = (
            self._document_select()
            .where(*filters)
            .order_by(*self._order_by(_NEWEST_FIRST))
            .offset((params.page - 1) * params.per_page)
            .limit(params.per_page)
        )
        page = paged.subquery("page")  # pragma: no mutate — an alias nothing reads by name
        # pragma: no mutate start — the page subquery already ends in this order
        rows = await self._rows(
            select(counted.c[_TOTAL], page)
            .select_from(counted.outerjoin(page, true()))
            .order_by(page.c.created_at.desc().nulls_last(), page.c.id.desc())
        )
        # pragma: no mutate end
        return TodoPage(
            items=[self._to_model(row) for row in rows if row[page.c.id] is not None],
            total=rows[0][_TOTAL],
        )

    @cached_query(TodoStats)
    async def compute_stats(self, *, user_id: str, window: TodoDayWindow) -> TodoStats:
        """Aggregate todo statistics for a user (totals, buckets, top labels) in one statement."""
        mine = and_(Todo.user_id == user_id, shown())
        pending = Todo.completed.is_(False)
        # no mutate: a label name; rows are read by the label object
        total_count = func.count().label("total")  # pragma: no mutate
        # pragma: no mutate start — a label name; rows are read by the label object
        completed_count = count_where(Todo.completed.is_(True)).label("completed")
        # pragma: no mutate end
        # no mutate: a label name; rows are read by the label object
        overdue_count = count_where(*overdue(window)).label("overdue")  # pragma: no mutate
        # no mutate: a label name; rows are read by the label object
        by_priority = counts_by(Todo.priority, mine).label("by_priority")  # pragma: no mutate
        # no mutate: a label name; rows are read by the label object
        by_project = counts_by(Todo.project_id, mine).label("by_project")  # pragma: no mutate
        # pragma: no mutate start — a label name; rows are read by the label object
        pending_by_project = counts_by(Todo.project_id, mine, pending).label("pending_by_project")
        # pragma: no mutate end
        # no mutate: a label name; rows are read by the label object
        labels = top_labels(user_id, TODO_STATS_LABEL_LIMIT).label("labels")  # pragma: no mutate
        (row,) = await self._rows(
            select(
                total_count,
                completed_count,
                overdue_count,
                by_priority,
                by_project,
                pending_by_project,
                labels,
            ).where(mine)
        )
        total, completed = int(row[total_count]), int(row[completed_count])
        return TodoStats(
            total=total,
            completed=completed,
            pending=total - completed,
            overdue=row[overdue_count],
            by_priority=row[by_priority],
            by_project=row[by_project],
            pending_by_project=row[pending_by_project],
            completion_rate=round((completed / total * 100) if total > 0 else 0, 2),
            labels=row[labels],
        )

    @cached_query(TodoCounts)
    async def compute_counts(
        self, *, user_id: str, inbox_project_id: str, window: TodoDayWindow
    ) -> TodoCounts:
        """Dashboard/sidebar counts (inbox, today, upcoming, overdue, completed) in one statement."""
        pending = Todo.completed.is_(False)
        (row,) = await self._rows(
            select(
                count_where(Todo.project_id == inbox_project_id, pending).label("inbox"),
                count_where(due_between(*window.today), pending).label("today"),
                count_where(due_between(*window.upcoming), pending).label("upcoming"),
                count_where(*overdue(window)).label("overdue"),
                count_where(Todo.completed.is_(True)).label("completed"),
            ).where(Todo.user_id == user_id, shown())
        )
        return TodoCounts.model_validate(dict(row))

    async def next_due(self, user_id: str, *, after: datetime) -> TodoDocument | None:
        """Return the open todo with the soonest due date after the given instant."""
        return await self._find_one(
            Todo.user_id == user_id,
            Todo.completed.is_(False),
            Todo.due_date > after,
            sort=[("due_date", 1)],
        )

    @cached_query(list[TodoLabelCount])
    async def top_labels(self, *, user_id: str, limit: int) -> list[TodoLabelCount]:
        """Most-used labels across a user's incomplete todos."""
        (counts,) = await self._scalars(select(top_labels(user_id, limit)))
        return _LABEL_COUNTS.validate_python(counts)

    @cached_query(list[TodoDocument])
    async def list_active_tracked(
        self,
        user_id: str,
        *,
        limit: int,
        labels: list[str] | None = None,
        external_ref: ExternalRef | None = None,
        parent_todo_id: str | None = None,
        top_level: bool = False,
    ) -> list[TodoDocument]:
        """Return a user's open tracked todos, most recently acted on first.

        labels keeps todos carrying all of them; external_ref keeps the one owning that object;
        parent_todo_id keeps that todo's sub-todos; top_level drops every sub-todo.
        Cached under the user's generation, so context assembly reads Postgres once per write.
        """
        where = [
            Todo.user_id == user_id,
            labelled(*(labels or []), GAIA_TRACKED_LABEL),
            Todo.completed.is_(False),
            shown(),
            *(about(external_ref) if external_ref is not None else ()),
        ]
        if parent_todo_id is not None:
            where.append(Todo.parent_todo_id == parent_todo_id)
        elif top_level:
            where.append(Todo.parent_todo_id.is_(None))
        return await self._find(*where, sort=_RECENTLY_ACTIVE_FIRST, limit=limit)

    async def find_sub_todos(self, user_id: str, parent_ids: list[str]) -> list[TodoDocument]:
        """Every sub-todo, open or completed, of the given parents; uncached, for cascades."""
        return await self._find(Todo.user_id == user_id, Todo.parent_todo_id.in_(parent_ids))

    @cached_query(dict[str, int])
    async def count_open_sub_todos(self, user_id: str, parent_ids: list[str]) -> dict[str, int]:
        """Open sub-todos per parent, for the parents that have any."""
        if not parent_ids:
            return {}
        # no mutate: a label name; rows are read by the label object
        open_count = func.count().label("n")  # pragma: no mutate
        # pragma: no mutate start — a subtask shares its parent's user (the FK is (parent, user)),
        # so the user filter only lets the index lead with user_id
        rows = await self._rows(
            select(Todo.parent_todo_id, open_count)
            .where(
                Todo.user_id == user_id,
                Todo.parent_todo_id.in_(parent_ids),
                Todo.completed.is_(False),
            )
            .group_by(Todo.parent_todo_id)
        )
        # pragma: no mutate end
        return {str(row[Todo.__table__.c.parent_todo_id]): int(row[open_count]) for row in rows}

    async def list_tracked_heads_since(
        self, user_id: str, *, completed_since: datetime
    ) -> list[TrackedTodoHead]:
        """Tracked todos open or completed since completed_since, without their note bodies."""
        rows = await self._rows(
            select(
                *(self._column(name) for name in _HEAD_COLUMNS),
                referenced_ids(_REFERENCES),
            ).where(
                Todo.user_id == user_id,
                labelled(GAIA_TRACKED_LABEL),
                open_or_completed_since(completed_since),
                shown(),
            )
        )
        return [
            TrackedTodoHead.model_validate({**row, _REFERENCES: row[_REFERENCES] or []})
            for row in rows
        ]

    async def list_active_user_todos_since(
        self, user_id: str, *, completed_since: datetime
    ) -> list[TodoDocument]:
        """Non-tracked todos open or completed since completed_since — the VFS set for /workspace/todos/."""
        return await self._find(
            Todo.user_id == user_id, not_tracked(), open_or_completed_since(completed_since)
        )

    async def list_completed_since(self, user_id: str, *, since: datetime) -> list[TodoDocument]:
        """Return todos completed at or after since (UTC), newest completion first.

        Used as the briefing's look-back set.
        """
        return await self._find(
            Todo.user_id == user_id,
            Todo.completed.is_(True),
            Todo.completed_at >= since,
            shown(),
            sort=[("completed_at", -1)],
        )

    async def count_external_ref_activity_by_day(
        self, user_id: str, source: ExternalRefSource, *, day_starts: Sequence[datetime]
    ) -> ThreadActivity:
        """Return how many of the user's todos about one kind of outside object opened and closed on each day."""

        async def per_day_of(
            moment: SQLColumnExpression[datetime] | SQLColumnExpression[datetime | None],
        ) -> list[int]:
            # no mutate: a label name; rows are read by the label object
            day = day_of(moment, day_starts).label("day")  # pragma: no mutate
            # no mutate: a label name; rows are read by the label object
            count = func.count().label("count")  # pragma: no mutate
            rows = await self._rows(
                select(day, count)
                .where(
                    Todo.user_id == user_id,
                    Todo.external_ref_source == source.value,
                    in_window(moment, day_starts),
                )
                .group_by(day)
            )
            return per_day([(row[day], row[count]) for row in rows], day_starts)

        return ThreadActivity(
            taken=await per_day_of(Todo.created_at), closed=await per_day_of(Todo.completed_at)
        )

    async def list_open_user_todos(self, user_id: str, *, limit: int) -> list[TodoDocument]:
        """Return the user's own (non-tracked) open todos, most recently acted on first."""
        return await self._find(
            Todo.user_id == user_id,
            Todo.completed.is_(False),
            not_tracked(),
            sort=_RECENTLY_ACTIVE_FIRST,
            limit=limit,
        )

    async def find_tracked_by_short_id(self, user_id: str, *, short_id: str) -> list[TodoDocument]:
        """Find a user's tracked todos whose id ends with short_id.

        short_id is the <slug>-<shortid> folder name under /workspace/gaia-tasks/.
        """
        # no mutate: at most 8 distinct characters never equal the 16 hex digits
        if len(short_id) != _SHORT_ID_LENGTH or not set(short_id) <= _HEX:  # pragma: no mutate
            return []
        return await self._find(
            Todo.user_id == user_id, labelled(GAIA_TRACKED_LABEL), Todo.id.endswith(short_id)
        )

    async def find_open_by_external_ref(
        self, user_id: str, ref: ExternalRef
    ) -> TodoDocument | None:
        """Return the user's open todo about ref; uncached, as a losing insert reads the winner here."""
        return await self._find_one(Todo.user_id == user_id, *about(ref), Todo.completed.is_(False))

    async def find_latest_by_external_ref(
        self, user_id: str, ref: ExternalRef
    ) -> TodoDocument | None:
        """Return the user's newest todo about ref, open or completed; uncached."""
        # pragma: no mutate start — its index already yields newest first; the sort states the contract
        return await self._find_one(Todo.user_id == user_id, *about(ref), sort=_NEWEST_FIRST)
        # pragma: no mutate end

    async def list_open_by_external_ref_source(
        self, source: ExternalRefSource
    ) -> list[TodoDocument]:
        """Every user's open todos about one kind of outside object."""
        return await self._find(Todo.completed.is_(False), Todo.external_ref_source == source.value)

    async def list_active_tracked_all_users(self, *, limit: int) -> list[TodoDocument]:
        """Every user's active tracked todos they can see — the maintenance sweep's scan set."""
        # no mutate: ascending is any direction but -1, and a trailing comma
        return await self._find(  # pragma: no mutate
            Todo.completed.is_(False),
            labelled(GAIA_TRACKED_LABEL),
            shown(),
            sort=[("activity_at", 1), ("id", 1)],
            limit=limit,
        )

    async def page_open_mail_threads(
        self, *, limit: int, after_id: str | None = None
    ) -> list[TodoDocument]:
        """Every user's open tracked mail-thread todos, in id order: the thread-expiry scan."""
        after = () if after_id is None else (Todo.id > after_id,)
        # pragma: no mutate start — ascending is any direction but -1
        return await self._find(
            Todo.completed.is_(False),
            labelled(GAIA_TRACKED_LABEL),
            Todo.external_ref_source == ExternalRefSource.GMAIL_THREAD.value,
            *after,
            sort=[("id", 1)],
            limit=limit,
        )
        # pragma: no mutate end

    async def page_tracked_changed_since(
        self, since: datetime, *, limit: int, after_id: str | None = None
    ) -> list[TodoDocument]:
        """Tracked todos, active or completed, written at or after since, in id order."""
        after = () if after_id is None else (Todo.id > after_id,)
        # pragma: no mutate start — ascending is any direction but -1
        return await self._find(
            labelled(GAIA_TRACKED_LABEL),
            Todo.updated_at >= since,
            *after,
            sort=[("id", 1)],
            limit=limit,
        )
        # pragma: no mutate end

    async def page_lacking_vectors(
        self, after_id: str | None, *, limit: int, user_id: str | None, model: str
    ) -> list[TodoDocument]:
        """One id-ordered page of todos with no todo vector under model, or tracked with no canvas one."""
        lacks_todo_vector = ~exists().where(
            TodoEmbedding.todo_id == Todo.id, TodoEmbedding.model == model
        )
        lacks_canvas_vector = and_(
            Todo.vfs_path.is_not(None),
            ~exists().where(CanvasEmbedding.todo_id == Todo.id, CanvasEmbedding.model == model),
        )
        # pragma: no mutate start — ascending is any direction but -1
        gaps = found_first(select(Todo.id).where(or_(lacks_todo_vector, lacks_canvas_vector)))
        return await self._find(
            Todo.id.in_(select(gaps.c.id)),
            *(() if user_id is None else (Todo.user_id == user_id,)),
            *(() if after_id is None else (Todo.id > after_id,)),
            sort=[("id", 1)],
            limit=limit,
        )
        # pragma: no mutate end

    async def find_active_watches(
        self, trigger_name: str, *, user_id: str | None, composio_trigger_id: str | None
    ) -> list[TodoWatch]:
        """Every active trigger_name watch on an incomplete todo, read without the todos.

        Found by the user's account (Gmail registers no Composio instance) and by the Composio
        instance on the event, which spans users: every todo holding an active watch on that
        instance, whatever its trigger, so its account-level watch is reached too. A watch found
        both ways is returned once.
        """
        owners: list[ColumnElement[bool]] = []
        if user_id is not None:
            owners.append(Todo.user_id == user_id)
        if composio_trigger_id is not None:
            sibling = aliased(Watch)
            owners.append(
                exists().where(
                    sibling.todo_id == Todo.id,
                    sibling.composio_trigger_ids.contains([composio_trigger_id]),
                    sibling.status == TriggerSubscriptionStatus.ACTIVE.value,
                )
            )
        watches: dict[tuple[str, str], TodoWatch] = {}
        for owner in owners:
            rows = await self._rows(
                select(Watch.todo_id.label(_TODO_ID), _WATCH_OBJECT)
                .join(Todo)
                .where(
                    owner,
                    Watch.trigger_name == trigger_name,
                    Watch.status == TriggerSubscriptionStatus.ACTIVE.value,
                    Todo.completed.is_(False),
                )
            )
            for row in rows:
                watch = TodoWatch(
                    str(row[_TODO_ID]),
                    TriggerSubscription.model_validate(row[_WATCH_OBJECT.name]),
                )
                watches[watch.todo_id, watch.subscription.id] = watch
        return list(watches.values())

    async def find_open_by_ids(self, todo_ids: list[str]) -> list[TodoDocument]:
        """Return the incomplete todos among todo_ids, of any user (order not preserved)."""
        if not todo_ids:
            return []
        return await self._find(Todo.id.in_(todo_ids), Todo.completed.is_(False))

    async def find_active_by_user_and_trigger(
        self, user_id: str, trigger_name: str
    ) -> list[TodoDocument]:
        """One user's incomplete todos actively subscribed to trigger_name (account-level dispatch).

        For triggers (Gmail) that register no per-subscriber Composio instance and can only be
        found by user.
        """
        return await self._find(
            Todo.user_id == user_id,
            Todo.completed.is_(False),
            watch_in_status(trigger_name, TriggerSubscriptionStatus.ACTIVE),
        )

    async def distinct_users_with_active_subscription(self, trigger_name: str) -> list[str]:
        """Every user id with an incomplete todo actively watching trigger_name.

        Read from the watches (indexed by trigger and status), each reaching its todo by key.
        """
        statement = (
            select(Todo.user_id)
            .select_from(Watch)
            .join(Todo)
            .where(
                Watch.trigger_name == trigger_name,
                Watch.status == TriggerSubscriptionStatus.ACTIVE.value,
                Todo.completed.is_(False),
            )
            .distinct()
        )
        return [str(user_id) for user_id in await self._scalars(statement)]

    async def find_paused_by_user_and_trigger(
        self, user_id: str, trigger_name: str
    ) -> list[TodoDocument]:
        """One user's incomplete todos paused on trigger_name (the resync set after reconnect)."""
        return await self._find(
            Todo.user_id == user_id,
            Todo.completed.is_(False),
            watch_in_status(trigger_name, TriggerSubscriptionStatus.PAUSED),
        )

    async def count_trigger_references(
        self, composio_trigger_id: str, *, excluding_todo_id: str | None = None
    ) -> int:
        """How many todos still reference composio_trigger_id.

        Summed with the workflow count before deleting a Composio trigger, since the two
        consumers share trigger instances. Counts paused subscriptions too, since those resume
        on reconnect.
        """
        excluded = () if not excluding_todo_id else (Todo.id != excluding_todo_id,)
        return await self._count(
            watching(Watch.composio_trigger_ids.contains([composio_trigger_id])), *excluded
        )

    async def find_due_tracked_all_users(
        self, *, now: datetime, max_retries: int, limit: int
    ) -> list[TodoDocument]:
        """Every user's due tracked todos still under their retry budget (executor re-enqueue candidates)."""
        return await self._find(
            Todo.scheduled_at <= now,
            Todo.completed.is_(False),
            labelled(GAIA_TRACKED_LABEL),
            Todo.gaia_retry_count < max_retries,
            Todo.pause_reason.is_(None),
            # no mutate: ascending is any direction but -1
            sort=[("scheduled_at", 1), ("id", 1)],  # pragma: no mutate
            limit=limit,
        )

    async def list_with_expired_subscriptions(
        self, *, before: datetime, limit: int
    ) -> list[TodoDocument]:
        """Every user's open todos holding a subscription whose expires_at is at or before before."""
        return await self._find(
            watching(Watch.expires_at <= before),
            Todo.completed.is_(False),
            # no mutate: ascending is any direction but -1
            sort=[("id", 1)],  # pragma: no mutate
            limit=limit,
        )

    async def find_running_tracked_for_user(self, user_id: str) -> list[TodoDocument]:
        """Return a user's open tracked todos that are not paused, i.e. the ones that can still fire."""
        return await self._find(
            Todo.user_id == user_id,
            labelled(GAIA_TRACKED_LABEL),
            Todo.completed.is_(False),
            Todo.pause_reason.is_(None),
        )

    async def find_paused_for_reason(
        self, user_id: str, reason: DeactivationReason
    ) -> list[TodoDocument]:
        """Return the user's tracked todos the system paused for reason."""
        return await self._find(
            Todo.user_id == user_id,
            labelled(GAIA_TRACKED_LABEL),
            Todo.pause_reason == reason.value,
        )

    # ----------------------------------------------------------------- writes

    async def bulk_update(self, user_id: str, todo_ids: list[str], update: TodoUpdate) -> int:
        """Apply the same update to many of the user's todos in one statement; returns how many."""
        if not todo_ids:
            return 0
        return len(await self._update_all(update, Todo.user_id == user_id, Todo.id.in_(todo_ids)))

    async def bulk_delete(self, user_id: str, todo_ids: list[str]) -> int:
        """Delete many of the user's todos in one statement, returning the count deleted."""
        if not todo_ids:
            return 0
        return await self._delete_where(Todo.user_id == user_id, Todo.id.in_(todo_ids))

    async def delete_all_for_user(self, user_id: str) -> int:
        """Delete every todo owned by user_id (dev-data reset); returns the count."""
        return await self._delete_where(Todo.user_id == user_id)

    async def delete_onboarding_todos(self, user_id: str) -> int:
        """Delete the user's onboarding-seeded todos; returns the count deleted."""
        return await self._delete_where(Todo.user_id == user_id, labelled(ONBOARDING_LABEL))

    async def move_todos_to_project(
        self, user_id: str, from_project_id: str, to_project_id: str
    ) -> int:
        """Reassign every todo in from_project_id to to_project_id (project deletion falls back to Inbox)."""
        moved = await self._update_all(
            TodoUpdate(project_id=to_project_id),
            Todo.user_id == user_id,
            Todo.project_id == from_project_id,
        )
        return len(moved)

    async def add_labels(
        self, todo_id: str, *, user_id: str, labels: list[str]
    ) -> TodoDocument | None:
        """Add labels to a todo without duplicating existing ones."""
        return await self._set(
            {"labels": appended_unique(Todo.labels, labels)}, *owned(todo_id, user_id)
        )

    @unit_of_work
    async def add_references(
        self, todo_id: str, *, user_id: str, references: list[str]
    ) -> TodoDocument | None:
        """Link related past tracked todos after the existing references, skipping any already linked."""
        if not await self._lock(todo_id, user_id):
            return None
        await self._append_references(todo_id, references)
        await self._touch(todo_id, user_id)
        return await self._refresh(todo_id)

    @unit_of_work
    async def record_inbox_desk_progress(
        self,
        todo_id: str,
        *,
        user_id: str,
        processed_at: Mapping[str, int],
        asked: Mapping[InboxDeskAsk, str],
    ) -> TodoDocument | None:
        """Advance an Inbox desk's account cursors and add the questions it asked; None when no such desk.

        A cursor only moves forward and an ask keeps its first day, so a stale or repeated
        write never undoes a later one.
        """
        if not processed_at and not asked:
            raise ValueError("record_inbox_desk_progress needs a cursor or an ask to record")
        if not await self._lock(
            todo_id, user_id, Todo.external_ref_source == ExternalRefSource.INBOX_DESK.value
        ):
            return None
        await self._record_desk_progress(todo_id, processed_at, asked)
        await self._touch(todo_id, user_id)
        return await self._refresh(todo_id)

    async def _record_desk_progress(
        self, todo_id: str, processed_at: Mapping[str, int], asked: Mapping[InboxDeskAsk, str]
    ) -> None:
        """Upsert the desk's cursors upward and its questions to their earliest day."""
        if processed_at:
            cursors = pg_insert(DeskAccount).values(
                [
                    {"todo_id": todo_id, "account": account, "processed_at": at}
                    for account, at in processed_at.items()
                ]
            )
            await self._rowcount(
                cursors.on_conflict_do_update(
                    index_elements=[DeskAccount.todo_id, DeskAccount.account],
                    set_={
                        "processed_at": func.greatest(
                            DeskAccount.processed_at, cursors.excluded.processed_at
                        )
                    },
                )
            )
        if asked:
            questions = pg_insert(DeskQuestion).values(
                [
                    {"todo_id": todo_id, "question": ask.value, "asked_on": date.fromisoformat(day)}
                    for ask, day in asked.items()
                ]
            )
            await self._rowcount(
                questions.on_conflict_do_update(
                    index_elements=[DeskQuestion.todo_id, DeskQuestion.question],
                    set_={
                        "asked_on": func.least(DeskQuestion.asked_on, questions.excluded.asked_on)
                    },
                )
            )

    @unit_of_work
    async def add_subtask(
        self, todo_id: str, *, user_id: str, subtask: SubTask
    ) -> TodoDocument | None:
        """Append a subtask after the todo's last one."""
        if not await self._lock(todo_id, user_id):
            return None
        after_last = (
            select(func.coalesce(func.max(Subtask.position) + 1, 0))
            .where(Subtask.todo_id == todo_id)
            .scalar_subquery()
        )
        await self._rowcount(
            insert(Subtask).values(todo_id=todo_id, position=after_last, **subtask.model_dump())
        )
        await self._touch(todo_id, user_id)
        return await self._refresh(todo_id)

    @unit_of_work
    async def remove_subtask(
        self, todo_id: str, *, user_id: str, subtask_id: str
    ) -> TodoDocument | None:
        """Remove a subtask by id and return the todo; None when nothing was removed."""
        if not await self._lock(todo_id, user_id) or not await self._rowcount(
            delete(Subtask).where(Subtask.todo_id == todo_id, Subtask.id == subtask_id)
        ):
            return None
        await self._touch(todo_id, user_id)
        return await self._refresh(todo_id)

    @unit_of_work
    async def set_subtask_fields(
        self,
        todo_id: str,
        *,
        user_id: str,
        subtask_id: str,
        title: str | None = None,
        completed: bool | None = None,
    ) -> TodoDocument | None:
        """Update a single subtask's title and/or completion; None only when the todo is missing."""
        fields = {
            name: value
            for name, value in (("title", title), ("completed", completed))
            if value is not None
        }
        if not await self._lock(todo_id, user_id):
            return None
        if fields and await self._rowcount(
            sql_update(Subtask)
            .where(Subtask.todo_id == todo_id, Subtask.id == subtask_id)
            .values(fields)
        ):
            await self._touch(todo_id, user_id)
        return await self._refresh(todo_id)

    async def link_workflow(
        self, todo_id: str, *, user_id: str, workflow_id: str
    ) -> TodoDocument | None:
        """Link a workflow to a classic todo: the only writer of workflow_id.

        The filter excludes tracked todos, so the refusal is atomic; None means the todo is
        missing, someone else's, or tracked.
        """
        return await self._set(
            {"workflow_id": workflow_id},
            *owned(todo_id, user_id),
            not_tracked(),
        )

    async def clear_workflow_id(self, todo_id: str, *, user_id: str) -> TodoDocument | None:
        """Detach a todo's linked workflow."""
        return await self._set({"workflow_id": None}, *owned(todo_id, user_id))

    @unit_of_work
    async def replace_note_fields(
        self,
        todo_id: str,
        user_id: str,
        *,
        update: TodoUpdate,
        expected_updated_at: datetime | None,
        touch: bool = True,
    ) -> TodoDocument | None:
        """Replace note bodies, optionally gated by expected_updated_at (compare-and-set).

        Returns None on mismatch. touch=False keeps activity_at, for a system repair that is
        not activity on the todo; updated_at, the row's revision, still moves.
        """
        revision = () if expected_updated_at is None else (Todo.updated_at == expected_updated_at,)
        stored = await self._set(
            self._set_values(update), *owned(todo_id, user_id), *revision, touch=touch
        )
        if stored is None:
            await self._republish(todo_id, user_id)
        return stored

    async def _republish(self, todo_id: str, user_id: str) -> None:
        """Refresh the cached copy after a refused compare-and-set: it may be what was stale."""
        current = await self._find_one(*owned(todo_id, user_id))
        if current is not None:
            await self._after_write([current])

    @unit_of_work
    async def add_trigger_subscription(
        self, todo_id: str, *, user_id: str, subscription: TriggerSubscription
    ) -> TodoDocument | None:
        """Add the watch unless an identical active watch is already on the todo.

        The todo comes back holding either this watch or that identical one, which is left as
        it was (the todo untouched); None when the todo is missing.
        """
        if not await self._lock(todo_id, user_id):
            return None
        if subscription.status is TriggerSubscriptionStatus.ACTIVE and await self._exists(
            same_active_watch(todo_id, subscription)
        ):
            return await self._find_one(Todo.id == todo_id)
        await self._insert_watch(todo_id, subscription)
        await self._touch(todo_id, user_id)
        return await self._refresh(todo_id)

    @unit_of_work
    async def _drop_watches(
        self, todo_id: str, user_id: str, *which: ColumnElement[bool]
    ) -> TodoDocument | None:
        """Delete the todo's watches matching which; return the todo as it was, None when none matched."""
        if not await self._lock(todo_id, user_id):
            return None
        before = await self._find_one(Todo.id == todo_id)
        # no mutate: RETURNING NULL still yields one row per deleted watch
        drop = delete(Watch).returning(Watch.id)  # pragma: no mutate
        dropped = await self._scalars(drop.where(Watch.todo_id == todo_id, *which))
        if not dropped:
            return None
        await self._touch(todo_id, user_id)
        await self._unblock_once_no_watch_is_paused(todo_id, user_id)
        await self._refresh(todo_id)
        return before

    async def remove_trigger_subscriptions(
        self, todo_id: str, *, user_id: str, subscription_ids: Collection[str]
    ) -> TodoDocument | None:
        """Remove these watches from the todo in one unit, leaving any others.

        Returns the todo as it was before, so the caller sees what it removed; None when it
        held none of them.
        """
        return await self._drop_watches(todo_id, user_id, Watch.id.in_(list(subscription_ids)))

    async def clear_trigger_subscriptions(
        self, todo_id: str, *, user_id: str
    ) -> TodoDocument | None:
        """Drop every watch on the todo in one unit.

        Returns the todo as it was before, so the caller sees exactly what it dropped; None
        when it had none.
        """
        return await self._drop_watches(todo_id, user_id)

    @unit_of_work
    async def _write_watch(
        self, todo_id: str, user_id: str, values: Mapping[str, object], *where: ColumnElement[bool]
    ) -> tuple[int, TodoDocument] | None:
        """Update the todo's watch matching where; return its fire count and the todo, None when none matched."""
        if not await self._lock(todo_id, user_id):
            return None
        written = await self._scalars(
            sql_update(Watch)
            .where(Watch.todo_id == todo_id, *where)
            .values(values)
            .returning(Watch.fire_count)
        )
        if not written:
            return None
        await self._touch(todo_id, user_id)
        return int(str(written[0])), await self._refresh(todo_id)

    async def claim_subscription_fire(
        self,
        todo_id: str,
        *,
        user_id: str,
        subscription_id: str,
        max_fires: int | None,
        now: datetime,
    ) -> int | None:
        """Count one fire of the watch unless it is spent or past its deadline; return the new count.

        One guarded UPDATE on the locked todo, so concurrent fires never count past max_fires.
        None when the watch is spent, expired or gone. max_fires is the watch's own.
        """
        spent = () if max_fires is None else (Watch.fire_count < max_fires,)
        counted = await self._write_watch(
            todo_id,
            user_id,
            {"fire_count": Watch.fire_count + 1},
            Watch.id == subscription_id,
            or_(Watch.expires_at.is_(None), Watch.expires_at > now),
            *spent,
        )
        return None if counted is None else counted[0]

    async def note_watch_event(self, todo_id: str, subscription_id: str) -> None:
        """Stamp last_event_at on the watch an event matched, at most once per stamp interval.

        By primary key; the todo itself is not touched, so a busy watch never reads as activity.
        """
        last = Watch.last_event_at
        await self._rowcount(
            sql_update(Watch)
            .where(
                Watch.todo_id == todo_id,
                Watch.id == subscription_id,
                # no mutate: a stamp exactly one interval old needs now() to repeat to the microsecond
                or_(  # pragma: no mutate
                    last.is_(None), last < func.now() - TRIGGER_EVENT_STAMP_INTERVAL
                ),
            )
            .values(last_event_at=func.now())
        )

    async def release_subscription_fire(
        self, todo_id: str, *, user_id: str, subscription_id: str
    ) -> bool:
        """Give back one counted fire whose action failed; False when the watch is gone or uncounted."""
        released = await self._write_watch(
            todo_id,
            user_id,
            {"fire_count": Watch.fire_count - 1},
            Watch.id == subscription_id,
            Watch.fire_count > 0,
        )
        return released is not None

    @unit_of_work
    async def claim_subscription_repeat(
        self,
        todo_id: str,
        *,
        user_id: str,
        subscription_id: str,
        subject: str,
        now: datetime,
        holds_off: timedelta,
    ) -> bool:
        """Stamp the watch's fire for subject unless one is within holds_off; False when it is held off.

        A claim insert, so two concurrent events about one subject never both take it: the
        second waits on the first's key and inserts nothing.
        """
        cutoff = now - holds_off
        await self._rowcount(
            delete(RepeatHold).where(
                RepeatHold.todo_id == todo_id,
                RepeatHold.subscription_id == subscription_id,
                RepeatHold.claimed_at <= cutoff,
            )
        )
        watch = (
            select(
                Watch.todo_id,
                Watch.id,
                literal(subject),
                literal(now),
            )
            .join(Todo)
            .where(*owned(todo_id, user_id), Watch.id == subscription_id)
        )
        claimed = await self._rowcount(
            pg_insert(RepeatHold)
            .from_select(["todo_id", "subscription_id", "subject", "claimed_at"], watch)
            .on_conflict_do_nothing()
        )
        return claimed > 0

    async def release_subscription_repeat(
        self,
        todo_id: str,
        *,
        user_id: str,
        subscription_id: str,
        subject: str,
        claimed_at: datetime,
    ) -> bool:
        """Give back the repeat claim one event took, if it is still that event's; False once another owns it."""
        released = await self._rowcount(
            delete(RepeatHold).where(
                RepeatHold.todo_id.in_(select(Todo.id).where(*owned(todo_id, user_id))),
                RepeatHold.subscription_id == subscription_id,
                RepeatHold.subject == subject,
                RepeatHold.claimed_at == claimed_at,
            )
        )
        return released > 0

    @unit_of_work
    async def pause_trigger_subscriptions(
        self, todo_id: str, *, user_id: str, subscription_ids: Collection[str]
    ) -> TodoDocument | None:
        """Mark these watches paused and label the todo blocked, in one unit."""
        if not await self._lock(todo_id, user_id):
            return None
        await self._rowcount(
            sql_update(Watch)
            .where(Watch.todo_id == todo_id, Watch.id.in_(list(subscription_ids)))
            .values(status=TriggerSubscriptionStatus.PAUSED.value)
        )
        await self._touch(todo_id, user_id, labels=appended_unique(Todo.labels, [BLOCKING_LABEL]))
        return await self._refresh(todo_id)

    @unit_of_work
    async def set_subscription_gate(
        self, todo_id: str, *, user_id: str, subscription_id: str, gate: TriggerGate
    ) -> TodoDocument | None:
        """Store gate on one run watch of the user's todo.

        Returns the todo after the write, or None when the todo is not the user's or has no
        execute watch with that id: only a watch that starts a run takes a gate.
        """
        values: dict[str, object] = {"gate": stored_gate(gate)}
        if starts_fresh(gate):
            values["gate_skipped_count"] = 0
        written = await self._write_watch(
            todo_id,
            user_id,
            values,
            Watch.id == subscription_id,
            Watch.action == SubscriptionAction.EXECUTE.value,
        )
        if written is None or not starts_fresh(gate):
            return None if written is None else written[1]
        await self._rowcount(WATCH_SKIPS.clear([todo_id, subscription_id]))
        return await self._refresh(todo_id)

    @unit_of_work
    async def remember_subscription_gate_skip(
        self, *, user_id: str, subscription_id: str, skip: GateSkipRecord
    ) -> None:
        """Count skip on the gate of the user's run watch and keep it among the newest few."""
        holder = (
            select(Watch.todo_id)
            .join(Todo)
            .where(Watch.id == subscription_id, Todo.user_id == user_id)
        )
        for todo_id in await self._scalars(holder):
            # pragma: no mutate start — the holder query already names the watch's todo;
            # the todo filter keys the update to the watch's primary key
            counted = await self._rowcount(
                sql_update(Watch)
                .where(
                    Watch.todo_id == str(todo_id),
                    Watch.id == subscription_id,
                    Watch.gate.is_not(None),
                )
                .values(gate_skipped_count=Watch.gate_skipped_count + 1)
            )
            # pragma: no mutate end
            if counted:
                owner = [str(todo_id), subscription_id]
                await self._rowcount(WATCH_SKIPS.insert_one(owner, skip))
                await self._rowcount(WATCH_SKIPS.trim(owner))
                await self._touch(str(todo_id), user_id)
                await self._refresh(str(todo_id))

    @unit_of_work
    async def resume_trigger_subscriptions(
        self, todo_id: str, *, user_id: str, trigger_ids: Mapping[str, list[str]]
    ) -> TodoDocument | None:
        """Mark these watches active on their Composio ids, then unblock the todo once none is paused.

        trigger_ids maps each watch id to the instance ids it now fires on. Returns the todo
        after the resume, or None when it is missing.
        """
        if not await self._lock(todo_id, user_id):
            return None
        for subscription_id, composio_ids in trigger_ids.items():
            await self._rowcount(
                sql_update(Watch)
                .where(Watch.todo_id == todo_id, Watch.id == subscription_id)
                .values(
                    status=TriggerSubscriptionStatus.ACTIVE.value,
                    composio_trigger_ids=composio_ids,
                )
            )
        await self._touch(todo_id, user_id)
        await self._unblock_once_no_watch_is_paused(todo_id, user_id)
        return await self._refresh(todo_id)

    async def _unblock_once_no_watch_is_paused(self, todo_id: str, user_id: str) -> None:
        """Drop the blocked label a paused watch set, once no paused watch is left."""
        # pragma: no mutate start — array_remove of an absent label writes the same labels;
        # the label filter only spares the rewrite
        await self._rowcount(
            sql_update(Todo)
            .where(
                *owned(todo_id, user_id),
                labelled(BLOCKING_LABEL),
                ~watching(Watch.status == TriggerSubscriptionStatus.PAUSED.value),
            )
            .values(labels=func.array_remove(Todo.labels, BLOCKING_LABEL))
        )
        # pragma: no mutate end

    async def update_if_completed(
        self, todo_id: str, user_id: str, *, update: TodoUpdate
    ) -> TodoDocument | None:
        """Apply update only while the todo is still completed (compare-and-set); None otherwise."""
        return await self._compare_and_set(todo_id, user_id, update, Todo.completed.is_(True))

    async def update_if_scheduled_at(
        self, todo_id: str, user_id: str, *, expected: datetime | None, update: TodoUpdate
    ) -> TodoDocument | None:
        """Apply update only while scheduled_at is still expected (compare-and-set); None otherwise."""
        still = Todo.scheduled_at.is_(None) if expected is None else Todo.scheduled_at == expected
        return await self._compare_and_set(todo_id, user_id, update, still)

    @unit_of_work
    async def _compare_and_set(
        self, todo_id: str, user_id: str, update: TodoUpdate, guard: ColumnElement[bool]
    ) -> TodoDocument | None:
        stored = await self._update_one(update, *owned(todo_id, user_id), guard)
        if stored is None:
            await self._republish(todo_id, user_id)
        return stored

    async def append_text_field(
        self,
        todo_id: str,
        user_id: str,
        *,
        field: Literal["activity_content", "log_content"],
        suffix: str,
        once: Sequence[str] = (),
    ) -> TodoDocument | None:
        """Append suffix to a note body in one UPDATE so concurrent appends cannot lose each other.

        Leading newlines are stripped so an append onto an empty body starts clean. A body that
        already contains any of once is left as is (and the todo untouched), so a write
        retried after its acknowledgement was lost cannot append twice.
        """
        body = func.coalesce(getattr(Todo, field), "")
        absent = tuple(func.strpos(body, name) == 0 for name in once)
        appended = await self._set(
            {field: func.ltrim(func.concat(body, suffix), "\n")},
            *owned(todo_id, user_id),
            *absent,
        )
        # no mutate: the todo it re-reads is the one the append returned
        if appended is None and once:  # pragma: no mutate
            return await self._find_one(*owned(todo_id, user_id))
        return appended


todo_repository = TodosRepository()
