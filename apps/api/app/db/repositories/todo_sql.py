"""SQL builders for TodosRepository: list filters, dashboard aggregates, JSONB merges and watch matching.

Kept apart from the repository so it holds statements and their mapping only. Every builder
returns a SQLAlchemy expression over todos and its child tables.
"""

from collections.abc import Mapping, Sequence
from datetime import datetime
import json

from sqlalchemy import (
    ARRAY,
    BigInteger,
    ColumnClause,
    ColumnElement,
    Integer,
    Text,
    and_,
    cast,
    column,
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
from app.constants.trigger_gates import GATE_RECENT_SKIPS_KEPT
from app.db.tables.productivity import TodoRow, TodoSubtaskRow, TodoTriggerSubscriptionRow
from app.models.todo_models import ExternalRef, SearchMode, TodoDayWindow, TodoSearchParams
from app.models.trigger_gate_models import GateSkipRecord
from app.models.trigger_subscription_models import TriggerSubscription, TriggerSubscriptionStatus

Todo = TodoRow
Subtask = TodoSubtaskRow
Watch = TodoTriggerSubscriptionRow
#: The enclosing statement's todos.id, named outright: a child subquery in an INSERT's or
#: UPDATE's RETURNING list is not auto-correlated.
OUTER_TODO_ID: ColumnClause[str] = literal_column(f"{TodoRow.__tablename__}.id", Text)
JSON_EMPTY_OBJECT = cast(literal("{}"), JSONB)
JSON_EMPTY_ARRAY = cast(literal("[]"), JSONB)
#: The watch fields stored as JSONB, so written in JSON mode.
WATCH_JSON_FIELDS = frozenset({"conditions", "trigger_data", "gate"})


def _json(value: object) -> ColumnElement[object]:
    return cast(literal(json.dumps(value)), JSONB)


def _path(key: str) -> ColumnElement[Sequence[str]]:
    return cast([key], ARRAY(Text))


# ------------------------------------------------------------------ composing a document


def children_json(
    row: type[TodoSubtaskRow] | type[TodoTriggerSubscriptionRow],
    fields: Sequence[str],
    *order: QueryableAttribute[object],
    label: str,
) -> ColumnElement[object]:
    """Return the todo's child rows as one ordered JSON array, NULL when it has none."""
    pairs: list[object] = []
    for name in fields:
        pairs.extend((name, getattr(row, name)))
    return (
        select(func.jsonb_agg(aggregate_order_by(func.jsonb_build_object(*pairs), *order)))
        .where(row.todo_id == OUTER_TODO_ID)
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


def about(ref: ExternalRef) -> tuple[ColumnElement[bool], ...]:
    return Todo.external_ref_source == ref.source.value, Todo.external_ref_id == ref.id


def open_or_completed_since(since: datetime) -> ColumnElement[bool]:
    return or_(Todo.completed.is_(False), Todo.completed_at >= since)


def watching(*where: ColumnElement[bool]) -> ColumnElement[bool]:
    """Whether the todo holds a watch matching where (the $elemMatch on trigger_subscriptions)."""
    return exists().where(Watch.todo_id == Todo.id, *where)


def watch_in_status(trigger_name: str, status: TriggerSubscriptionStatus) -> ColumnElement[bool]:
    return watching(Watch.trigger_name == trigger_name, Watch.status == status.value)


def list_filter(
    user_id: str, params: TodoSearchParams, inbox_project_id: str | None
) -> list[ColumnElement[bool]]:
    """Return the WHERE clauses of a filtered or text list query.

    Clauses are keyed by the field they constrain, so a later rule replaces an earlier one on
    that field as the Mongo filter's keys did: a due range replaces has_due_date, and
    overdue=True replaces the completed and due-date filters.
    """
    by_field: dict[str, ColumnElement[bool]] = {
        "user_id": Todo.user_id == user_id,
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
        "text": or_(
            Todo.title.regexp_match(params.q, "i"),
            Todo.description.regexp_match(params.q, "i"),
            labelled(params.q),
        )
        if params.q and params.mode == SearchMode.TEXT
        else None,
        "project_id": None if project_id is None else Todo.project_id == project_id,
        "completed": None if params.completed is None else Todo.completed.is_(params.completed),
        "priority": Todo.priority == params.priority.value if params.priority else None,
        "labels": Todo.labels.overlap(params.labels) if params.labels else None,
        "parent_todo_id": Todo.parent_todo_id == params.parent_todo_id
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
        by_field["completed_at"] = Todo.completed_at >= params.completed_after
    if params.overdue is True:
        by_field["completed"], by_field["due_date"] = overdue(params.required_day_window)
    elif params.overdue is False and params.has_due_date is not False:
        by_field["not_overdue"] = or_(
            Todo.due_date.is_(None), Todo.due_date >= params.required_day_window.today_start
        )
    return by_field


# ------------------------------------------------------------------ aggregates


def count_where(*where: ColumnElement[bool]) -> ColumnElement[int]:
    return func.count().filter(*where)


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
    return (
        select(func.coalesce(func.jsonb_object_agg(grouped.c.key, grouped.c.n), JSON_EMPTY_OBJECT))
        .correlate(None)
        .scalar_subquery()
    )


def top_labels(user_id: str, limit: int) -> ColumnElement[object]:
    """Return [{name, count}] of the labels on the user's open todos, most used first."""
    name = func.unnest(Todo.labels).label("name")
    counted = (
        select(name, func.count().label("count"))
        .where(Todo.user_id == user_id, Todo.completed.is_(False))
        .group_by(literal_column("name"))
        .order_by(literal_column("count").desc(), literal_column("name"))
        .limit(limit)
        .correlate(None)
        .subquery()
    )
    pair = func.jsonb_build_object("name", counted.c.name, "count", counted.c.count)
    ordered = aggregate_order_by(pair, counted.c.count.desc(), counted.c.name)
    return (
        select(func.coalesce(func.jsonb_agg(ordered), JSON_EMPTY_ARRAY))
        .correlate(None)
        .scalar_subquery()
    )


# ------------------------------------------------------------------ JSONB writes


def raised_counters(
    map_column: QueryableAttribute[dict[str, object] | None], values: Mapping[str, int]
) -> ColumnElement[object]:
    """Return map_column with each key raised to its value when higher ($max), one jsonb_set each."""
    merged: ColumnElement[object] = func.coalesce(map_column, JSON_EMPTY_OBJECT)
    for key, value in values.items():
        stored = cast(map_column.op("->>")(key), BigInteger)
        highest = func.greatest(stored, literal(value, BigInteger))
        merged = func.jsonb_set(merged, _path(key), func.to_jsonb(highest))
    return merged


def lowered_days(
    map_column: QueryableAttribute[dict[str, object] | None], values: Mapping[str, str]
) -> ColumnElement[object]:
    """Return map_column with each key kept at its earliest ISO day ($min), one jsonb_set each."""
    merged: ColumnElement[object] = func.coalesce(map_column, JSON_EMPTY_OBJECT)
    for key, value in values.items():
        earliest = func.least(map_column.op("->>")(key), literal(value, Text))
        merged = func.jsonb_set(merged, _path(key), func.to_jsonb(earliest))
    return merged


def gate_with_skip(skip: GateSkipRecord) -> ColumnElement[object]:
    """Return the watch's gate with skip counted and kept among its newest GATE_RECENT_SKIPS_KEPT."""
    gate = Watch.gate
    count = func.coalesce(cast(gate.op("->>")("skipped_count"), Integer), 0) + 1
    appended = func.coalesce(gate.op("->")("recent_skips"), JSON_EMPTY_ARRAY).op("||")(
        func.jsonb_build_array(cast(literal(skip.model_dump_json()), JSONB))
    )
    element = (
        func.jsonb_array_elements(appended)
        .table_valued(column("value", JSONB), with_ordinality="position")
        .render_derived("skip")
    )
    newest = (
        select(
            func.coalesce(
                func.jsonb_agg(aggregate_order_by(element.c.value, element.c.position)),
                JSON_EMPTY_ARRAY,
            )
        )
        .where(element.c.position > func.jsonb_array_length(appended) - GATE_RECENT_SKIPS_KEPT)
        .scalar_subquery()
    )
    counted = func.jsonb_set(gate, _path("skipped_count"), func.to_jsonb(count))
    return func.jsonb_set(counted, _path("recent_skips"), newest)


# ------------------------------------------------------------------ watches


def watch_values(todo_id: str, subscription: TriggerSubscription) -> dict[str, object]:
    """Return the todo_trigger_subscriptions row values of subscription on todo_id."""
    values = subscription.model_dump(exclude=set(WATCH_JSON_FIELDS))
    as_json = subscription.model_dump(mode="json", include=set(WATCH_JSON_FIELDS))
    values.update({name: null() if value is None else value for name, value in as_json.items()})
    return {"todo_id": todo_id, **values}


def same_active_watch(todo_id: str, subscription: TriggerSubscription) -> ColumnElement[bool]:
    """Whether todo_id holds an active twin of subscription: the service's _same_watch, in SQL.

    Conditions compare as sets and trigger_data ignores key order, as Python equality does.
    """
    stored = subscription.model_dump(mode="json", include={"conditions", "trigger_data"})
    conditions = _json(stored["conditions"])
    return exists().where(
        Watch.todo_id == todo_id,
        Watch.trigger_name == subscription.trigger_name,
        Watch.account_id.is_not_distinct_from(subscription.account_id),
        Watch.action == subscription.action.value,
        Watch.match == subscription.match.value,
        Watch.cooldown_seconds == subscription.cooldown_seconds,
        Watch.status == TriggerSubscriptionStatus.ACTIVE.value,
        Watch.conditions.op("@>")(conditions),
        Watch.conditions.op("<@")(conditions),
        Watch.trigger_data == _json(stored["trigger_data"]),
    )
