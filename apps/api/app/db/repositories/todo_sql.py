"""SQL builders for TodosRepository: list filters, dashboard aggregates, JSONB merges and watch matching.

Kept apart from the repository so it holds statements and their mapping only. Every builder
returns a SQLAlchemy expression over todos and its child tables.
"""

from collections.abc import Sequence
from datetime import datetime
import json
from typing import cast as typing_cast

from pydantic_core import to_jsonable_python
from sqlalchemy import (
    ColumnClause,
    ColumnElement,
    Select,
    Text,
    and_,
    cast,
    exists,
    func,
    literal,
    literal_column,
    null,
    or_,
    select,
)
from sqlalchemy.dialects.postgresql import JSONB, aggregate_order_by
from sqlalchemy.orm import QueryableAttribute

from app.constants.todos import GAIA_TRACKED_LABEL
from app.db.repositories.gate_skips import WATCH_SKIPS, stored_gate
from app.db.tables.productivity import (
    TodoInboxDeskAccountRow,
    TodoInboxDeskQuestionRow,
    TodoReferenceRow,
    TodoRow,
    TodoSubtaskRow,
    TodoTriggerSubscriptionRow,
    TodoWatchRepeatClaimRow,
)
from app.db.typed_sql import typed_sql
from app.models.todo_models import (
    ExternalRef,
    ExternalRefSource,
    SearchMode,
    TodoDayWindow,
    TodoSearchParams,
)
from app.models.trigger_subscription_models import TriggerSubscription, TriggerSubscriptionStatus

Todo = TodoRow
Subtask = TodoSubtaskRow
Watch = TodoTriggerSubscriptionRow
RepeatHold = TodoWatchRepeatClaimRow
Reference = TodoReferenceRow
DeskAccount = TodoInboxDeskAccountRow
DeskQuestion = TodoInboxDeskQuestionRow
#: The enclosing statement's todos.id, named outright: a child subquery in an INSERT's or
#: UPDATE's RETURNING list is not auto-correlated.
OUTER_TODO_ID: ColumnClause[str] = literal_column(f"{TodoRow.__tablename__}.id", Text)
JSON_EMPTY_OBJECT = cast(literal("{}"), JSONB)
JSON_EMPTY_ARRAY = cast(literal("[]"), JSONB)
#: The watch fields stored as JSONB, so written in JSON mode.
WATCH_JSON_FIELDS = frozenset({"conditions", "trigger_data", "repeat_cooldown"})


def _json(value: object) -> ColumnElement[object]:
    return cast(literal(json.dumps(value)), JSONB)


# ------------------------------------------------------------------ composing a document


def _child_column(
    row: type[TodoSubtaskRow] | type[TodoTriggerSubscriptionRow], name: str
) -> ColumnElement[object]:
    """Return a child row's column, a watch's gate with its skips put back."""
    if row is Watch and name == "gate":
        return WATCH_SKIPS.composed(Watch.gate, Watch.gate_skipped_count, [Watch.todo_id, Watch.id])
    column = typing_cast("ColumnElement[object]", getattr(row, name))
    return column


def child_object(
    row: type[TodoSubtaskRow] | type[TodoTriggerSubscriptionRow], fields: Sequence[str]
) -> ColumnElement[object]:
    """Return one child row as a JSON object of fields, the shape its document model reads."""
    pairs: list[object] = []
    for name in fields:
        pairs.extend((name, _child_column(row, name)))
    return typed_sql(func.jsonb_build_object(*pairs))


def children_json(
    row: type[TodoSubtaskRow] | type[TodoTriggerSubscriptionRow],
    fields: Sequence[str],
    *order: QueryableAttribute[object],
    label: str,
) -> ColumnElement[object]:
    """Return the todo's child rows as one ordered JSON array, NULL when it has none."""
    return typed_sql(
        select(func.jsonb_agg(aggregate_order_by(child_object(row, fields), *order)))
        .where(row.todo_id == OUTER_TODO_ID)
        .scalar_subquery()
        .label(label)
    )


def referenced_ids(label: str) -> ColumnElement[object]:
    """Return the ids of the todos this one references, in the order given, NULL when it has none."""
    return typed_sql(
        select(func.array_agg(aggregate_order_by(Reference.referenced_todo_id, Reference.position)))
        .where(Reference.todo_id == OUTER_TODO_ID)
        .scalar_subquery()
        .label(label)
    )


def desk_cursors(label: str) -> ColumnElement[object]:
    """Return the Inbox desk's account cursors as one JSON object by account, NULL when it has none."""
    return typed_sql(
        select(func.jsonb_object_agg(DeskAccount.account, DeskAccount.processed_at))
        .where(DeskAccount.todo_id == OUTER_TODO_ID)
        .scalar_subquery()
        .label(label)
    )


def desk_questions(label: str) -> ColumnElement[object]:
    """Return the Inbox desk's questions as one JSON object of ISO day by question, NULL when none."""
    return typed_sql(
        select(func.jsonb_object_agg(DeskQuestion.question, cast(DeskQuestion.asked_on, Text)))
        .where(DeskQuestion.todo_id == OUTER_TODO_ID)
        .scalar_subquery()
        .label(label)
    )


# ------------------------------------------------------------------ filters


def owned(todo_id: str, user_id: str) -> tuple[ColumnElement[bool], ...]:
    return Todo.id == todo_id, Todo.user_id == user_id


def labelled(*labels: str) -> ColumnElement[bool]:
    return Todo.labels.contains(list(labels))


def not_tracked() -> ColumnElement[bool]:
    return ~labelled(GAIA_TRACKED_LABEL)


def overdue(window: TodoDayWindow) -> tuple[ColumnElement[bool], ColumnElement[bool]]:
    """Open todos due before the user's local today: the overdue rule."""
    return Todo.completed.is_(False), Todo.due_date < window.today_start


def due_between(start: datetime, end: datetime) -> ColumnElement[bool]:
    return Todo.due_date.between(start, end)


def shown() -> ColumnElement[bool]:
    """Every todo but GAIA's own bookkeeping ones; a todo about nothing outside has no source."""
    hidden = [source.value for source in ExternalRefSource if source.hidden]
    return or_(Todo.external_ref_source.is_(None), Todo.external_ref_source.not_in(hidden))


def hidden_ids(user_id: str) -> Select[tuple[str]]:
    """Return the ids of the user's todos that are GAIA's own bookkeeping."""
    return select(Todo.id).where(Todo.user_id == user_id, ~shown())


def about(ref: ExternalRef) -> tuple[ColumnElement[bool], ...]:
    return Todo.external_ref_source == ref.source.value, Todo.external_ref_id == ref.id


def open_or_completed_since(since: datetime) -> ColumnElement[bool]:
    return or_(Todo.completed.is_(False), Todo.completed_at >= since)


def watching(*where: ColumnElement[bool]) -> ColumnElement[bool]:
    """Whether the todo holds a watch matching where (a row of its trigger subscriptions)."""
    return exists().where(Watch.todo_id == Todo.id, *where)


def watch_in_status(trigger_name: str, status: TriggerSubscriptionStatus) -> ColumnElement[bool]:
    return watching(Watch.trigger_name == trigger_name, Watch.status == status.value)


def list_filter(
    user_id: str, params: TodoSearchParams, inbox_project_id: str | None
) -> list[ColumnElement[bool]]:
    """Return the WHERE clauses of a filtered or text list query.

    Clauses are keyed by the field they constrain, so a later rule replaces an earlier one on
    that field: a due range replaces has_due_date, and
    overdue=True replaces the completed and due-date filters.
    """
    by_field: dict[str, ColumnElement[bool]] = {
        # no mutate: a dict key nothing else writes or reads by name
        "user_id": Todo.user_id == user_id,  # pragma: no mutate
        "shown": shown(),  # pragma: no mutate
        **_attribute_filters(params, inbox_project_id),
    }
    by_field.update(_date_filters(params))
    return list(by_field.values())


def _attribute_filters(
    params: TodoSearchParams, inbox_project_id: str | None
) -> dict[str, ColumnElement[bool]]:
    """Return the text, project, state and tag clauses of a list query, keyed by field."""
    project_id = params.project_id
    if project_id is None and params.defaults_to_inbox:
        project_id = inbox_project_id
    candidates: dict[str, ColumnElement[bool] | None] = {
        # no mutate: a dict key nothing else writes or reads by name
        "text": or_(  # pragma: no mutate
            Todo.title.regexp_match(params.q, "i"),
            Todo.description.regexp_match(params.q, "i"),
            # no mutate: trailing comma
            labelled(params.q),  # pragma: no mutate
        )
        if params.q and params.mode == SearchMode.TEXT
        else None,
        # no mutate: a dict key nothing else writes or reads by name
        "project_id": None  # pragma: no mutate
        if project_id is None
        else Todo.project_id == project_id,
        "completed": None if params.completed is None else Todo.completed.is_(params.completed),
        # no mutate: a dict key nothing else writes or reads by name
        "priority": Todo.priority == params.priority.value  # pragma: no mutate
        if params.priority
        else None,
        # no mutate: a dict key nothing else writes or reads by name
        "labels": Todo.labels.overlap(params.labels)  # pragma: no mutate
        if params.labels
        else None,
        # no mutate: a dict key nothing else writes or reads by name
        "parent_todo_id": Todo.parent_todo_id == params.parent_todo_id  # pragma: no mutate
        if params.parent_todo_id
        else None,
    }
    return {field: clause for field, clause in candidates.items() if clause is not None}


def _date_filters(params: TodoSearchParams) -> dict[str, ColumnElement[bool]]:
    """Return the due, completion and overdue clauses of a list query, keyed by field."""
    by_field: dict[str, ColumnElement[bool]] = {}
    if params.has_due_date is not None:
        by_field["due_date"] = (
            Todo.due_date.is_not(None) if params.has_due_date else Todo.due_date.is_(None)
        )
    bounds = [
        *([Todo.due_date >= params.due_date_start] if params.due_date_start else []),
        *([Todo.due_date <= params.due_date_end] if params.due_date_end else []),
    ]
    if bounds:
        by_field["due_date"] = and_(*bounds)
    if params.completed_after:
        # no mutate: a dict key nothing else writes or reads by name
        by_field["completed_at"] = Todo.completed_at >= params.completed_after  # pragma: no mutate
    if params.overdue is True:
        by_field["completed"], by_field["due_date"] = overdue(params.required_day_window)
    elif params.overdue is False and params.has_due_date is not False:
        # no mutate: a dict key nothing else writes or reads by name
        by_field["not_overdue"] = or_(  # pragma: no mutate
            Todo.due_date.is_(None), Todo.due_date >= params.required_day_window.today_start
        )
    return by_field


# ------------------------------------------------------------------ aggregates


def count_where(*where: ColumnElement[bool]) -> ColumnElement[int]:
    return typed_sql(func.count().filter(*where))


def counts_by(
    key: QueryableAttribute[str] | QueryableAttribute[str | None], *where: ColumnElement[bool]
) -> ColumnElement[object]:
    """Return {key: count} over the todos matching where, skipping a null key."""
    grouped = (
        select(key.label("key"), func.count().label("n"))
        .where(key.is_not(None), *where)
        .group_by(key)
        .correlate(None)
        .subquery()
    )
    return typed_sql(
        select(func.coalesce(func.jsonb_object_agg(grouped.c.key, grouped.c.n), JSON_EMPTY_OBJECT))
        .correlate(None)
        .scalar_subquery()
    )


def top_labels(user_id: str, limit: int) -> ColumnElement[object]:
    """Return [{name, count}] of the labels on the user's open todos, most used first."""
    name = func.unnest(Todo.labels).label("name")
    counted = (
        select(name, func.count().label("count"))
        .where(Todo.user_id == user_id, Todo.completed.is_(False), shown())
        # no mutate: unquoted SQL names fold to lower case
        .group_by(literal_column("name"))  # pragma: no mutate
        # no mutate: unquoted SQL names fold to lower case
        .order_by(literal_column("count").desc(), literal_column("name"))  # pragma: no mutate
        .limit(limit)
        .correlate(None)
        .subquery()
    )
    pair = func.jsonb_build_object("name", counted.c.name, "count", counted.c.count)
    # no mutate: repeats the order of the subquery it reads
    ordered = aggregate_order_by(pair, counted.c.count.desc(), counted.c.name)  # pragma: no mutate
    return typed_sql(
        select(func.coalesce(func.jsonb_agg(ordered), JSON_EMPTY_ARRAY))
        .correlate(None)
        .scalar_subquery()
    )


# ------------------------------------------------------------------ watches


def watch_values(todo_id: str, subscription: TriggerSubscription) -> dict[str, object]:
    """Return the todo_trigger_subscriptions row values of subscription on todo_id."""
    # Unmutated: gate and the json fields are overwritten right after.
    plain = subscription.model_dump(exclude={*WATCH_JSON_FIELDS, "gate"})  # pragma: no mutate
    values = typing_cast("dict[str, object]", plain)
    as_json = subscription.model_dump(mode="json", include=set(WATCH_JSON_FIELDS))
    values.update({name: null() if value is None else value for name, value in as_json.items()})
    gate = subscription.gate
    return {
        "todo_id": todo_id,
        **values,
        "gate": stored_gate(gate),
        "gate_skipped_count": 0 if gate is None else gate.skipped_count,
    }


def _repeat_cooldown_json(subscription: TriggerSubscription) -> ColumnElement[object] | None:
    repeat = subscription.repeat_cooldown
    return None if repeat is None else _json(to_jsonable_python(repeat))


def same_active_watch(todo_id: str, subscription: TriggerSubscription) -> ColumnElement[bool]:
    """Whether todo_id holds an active twin of subscription: the service's _same_watch, in SQL.

    Conditions compare as sets and trigger_data ignores key order, as Python equality does.
    """
    # a value with no JSON form must raise, not be stored through a fallback
    conditions = _json(to_jsonable_python(subscription.conditions))  # NOSONAR python:S8966
    trigger_data = _json(to_jsonable_python(subscription.trigger_data))  # NOSONAR python:S8966
    return exists().where(
        Watch.todo_id == todo_id,
        Watch.trigger_name == subscription.trigger_name,
        Watch.account_id.is_not_distinct_from(subscription.account_id),
        Watch.action == subscription.action.value,
        Watch.match == subscription.match.value,
        Watch.cooldown_seconds == subscription.cooldown_seconds,
        Watch.repeat_cooldown.is_not_distinct_from(_repeat_cooldown_json(subscription)),
        Watch.status == TriggerSubscriptionStatus.ACTIVE.value,
        Watch.conditions.op("@>")(conditions),
        Watch.conditions.op("<@")(conditions),
        Watch.trigger_data == trigger_data,
    )
