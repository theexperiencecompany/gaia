"""What each table tells the timeline, declared on its class; a table that says nothing does not load.

Records: its rows are things the user has, so making, changing and deleting one is an entry.
RecordsWork: each row is one attempt at something, so the row's own status is the entry's result.
NotRecorded: nothing here is news to the user, or something else already writes it.

timeline_ddl turns a declaration into the trigger that writes its entries (app/db/tables/timeline.py
holds its function), and scripts/schema_db.py fails when a live trigger and its declaration differ.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from enum import Enum, StrEnum
from functools import cache
import json
import re

from sqlalchemy import (
    ColumnClause,
    Delete,
    Executable,
    Insert,
    Table,
    TextClause,
    Update,
    UpdateBase,
)
from sqlalchemy.dialects import postgresql
from sqlalchemy.sql import visitors

from app.constants.timeline import Kind, Result, Why

TIMELINE_TRIGGER = "timeline"
#: The results key for a state column that says one thing by being set at all, like a timestamp.
ANY_VALUE = "*"
#: The words a hand-written statement that changes rows holds.
_WRITE_WORDS = frozenset({"insert", "update", "delete", "merge"})
_WORD = re.compile(r"\w+")
_quote = postgresql.dialect().identifier_preparer.quote


@dataclass(frozen=True)
class Via:
    """A value read from another table: take, on the row whose key equals this row's column."""

    column: str
    table: str
    take: str = "user_id"
    key: str = "id"


@dataclass(frozen=True)
class NotRecorded:
    """The table writes no entries, and why that loses the user nothing."""

    reason: str


#: What most crons say.
UPKEEP = NotRecorded("upkeep; what it changes for a user is recorded where it changes")


@dataclass(frozen=True)
class Records:
    """Each row is something the user has: noun.created, noun.changed and noun.deleted.

    changes are the columns whose change is an entry, stored before and after; mentions are named
    but never copied (long or private text); schedule columns count only when a person or GAIA
    moved them, not when the schedule itself stepped on. Deleting the row wipes the thing's name,
    values and error words from everything already told about it, so deleted means deleted;
    keeps_name says the name is the catalogue's or a device's, not something the user wrote.
    """

    noun: str
    changes: Sequence[str] = ()
    mentions: Sequence[str] = ()
    schedule: Sequence[str] = ()
    name: str | Via | None = None
    id: str = "id"
    owner: str | Via = "user_id"
    keeps_name: bool = False

    @property
    def kinds(self) -> tuple[str, ...]:
        """The kinds of entry the table writes."""
        return tuple(f"{self.noun}.{verb}" for verb in ("created", "changed", "deleted"))


@dataclass(frozen=True)
class RecordsWork:
    """Each row is one attempt: what it was, and how its columns read as a result and a reason.

    results maps the first state column that is set to a result: "" when none is, ANY_VALUE for one
    that only matters by being set. reasons maps the reason column to a why. Both name every value
    the column admits, so a new status cannot go unread. may_take_seconds is how long an attempt
    may stay open before it is taken for dead; None when it waits on the user. name and details may
    reach into a JSON column with dots.
    """

    what: Kind
    key: Sequence[str]
    state: Sequence[str]
    results: Mapping[str, Result]
    may_take_seconds: int | None
    on: str | None = None
    name: str | Via | None = None
    owner: str | Via = "user_id"
    reason: str | None = None
    reasons: Mapping[str, Why] = field(default_factory=dict)
    state_reasons: Mapping[str, Why] = field(default_factory=dict)
    error: str | None = None
    started: str | None = None
    ended: str | None = None
    due: str | None = None
    details: Sequence[str] = ()
    #: A boolean column that, when true, makes the result this whatever the state says.
    overruled: tuple[str, Result] | None = None
    #: Deleting an open row ends it: answered, or never answered when the system cleaned it up.
    ends_when_deleted: bool = False
    #: A column and the values it must hold for the row to be this kind of attempt.
    only: tuple[str, Sequence[str]] | None = None

    @property
    def kinds(self) -> tuple[str, ...]:
        """The kinds of entry the table writes."""
        return (self.what,)


TimelineRule = Records | RecordsWork | NotRecorded


def _named(source: str | Via | None) -> dict[str, str] | None:
    if source is None:
        return None
    if isinstance(source, str):
        return {"column": source}
    return {"column": source.column, "table": source.table, "take": source.take, "key": source.key}


def _values(mapping: Mapping[str, StrEnum]) -> dict[str, str]:
    return {
        str(key.value if isinstance(key, Enum) else key): member.value
        for key, member in mapping.items()
    }


def _spec(rule: Records | RecordsWork) -> dict[str, object]:
    if isinstance(rule, Records):
        spec: dict[str, object] = {
            "form": "change",
            "noun": rule.noun,
            "id": rule.id,
            "values": list(rule.changes),
            "mentions": list(rule.mentions),
            "schedule": list(rule.schedule),
            "keeps_name": rule.keeps_name or None,
        }
    else:
        spec = {
            "form": "work",
            "what": rule.what,
            "key": list(rule.key),
            "id": rule.on,
            "state": list(rule.state),
            "results": _values(rule.results),
            "reason": rule.reason,
            "reasons": _values(rule.reasons),
            "state_reasons": _values(rule.state_reasons),
            "error": rule.error,
            "started": rule.started,
            "ended": rule.ended,
            "due": rule.due,
            "may_take": rule.may_take_seconds,
            "values": list(rule.details),
            "overruled": list(rule.overruled) if rule.overruled else None,
        }
    spec["owner"] = _named(rule.owner)
    spec["name"] = _named(rule.name)
    return {key: value for key, value in spec.items() if value not in (None, [], {})}


def _column(path: str) -> str:
    return path.partition(".")[0]


def _watched(rule: Records | RecordsWork) -> list[str]:
    """Return the columns whose change fires the trigger."""
    if isinstance(rule, Records):
        return [*rule.changes, *rule.mentions, *rule.schedule]
    named = (rule.reason, rule.error, rule.ended, rule.overruled[0] if rule.overruled else None)
    details = (_column(path) for path in rule.details)
    return list(dict.fromkeys([*rule.state, *(c for c in named if c), *details]))


def _source_columns(rule: Records | RecordsWork) -> set[str]:
    columns = {*_watched(rule)}
    for source in (rule.owner, rule.name):
        if source is not None:
            columns.add(_column(source) if isinstance(source, str) else source.column)
    if isinstance(rule, Records):
        return columns | {rule.id}
    optional = (rule.on, rule.started, rule.due, rule.only[0] if rule.only else None)
    return columns | {*rule.key, *(c for c in optional if c)}


#: Each table whose writes are recorded, with the columns an update must set for its trigger to fire.
_RECORDED: dict[str, frozenset[str]] = {}


def register_rule(table: Table, rule: TimelineRule) -> None:
    """Keep what table declares; raise when it names a column table does not have."""
    if isinstance(rule, NotRecorded):
        return
    unknown = _source_columns(rule) - set(table.columns.keys())
    if unknown:
        raise TypeError(f"{table.name}.timeline names no such column: {', '.join(sorted(unknown))}")
    _RECORDED[table.name] = frozenset(_watched(rule))


@cache
def _emptied_with(table: Table) -> frozenset[str]:
    """Return table and every table whose rows a delete from it also deletes or unlinks."""
    reached = {table}
    frontier = [table]
    while frontier:
        parent = frontier.pop()
        for child in parent.metadata.tables.values():
            if child not in reached and any(
                key.referred_table is parent for key in child.foreign_key_constraints
            ):
                reached.add(child)
                frontier.append(child)
    return frozenset(found.name for found in reached)


def reaches_timeline(statement: Executable) -> bool:
    """Whether statement can fire a timeline trigger, so must be preceded by who acts and why.

    A chat turn writes a dozen rows nobody records; telling Postgres who acts before each of them
    was a third more round trips.
    """
    if isinstance(statement, TextClause):
        words = set(_WORD.findall(statement.text.lower()))
        return not _WRITE_WORDS.isdisjoint(words) and not _RECORDED.keys().isdisjoint(words)
    if not isinstance(statement, Insert | Update | Delete):
        return False
    # A CTE of its own may write too; a table it only reads fires nothing.
    writes = [part for part in visitors.iterate(statement) if isinstance(part, UpdateBase)]
    written = {
        name
        for write in writes
        if isinstance(write.table, Table)
        for name in (
            _emptied_with(write.table) if isinstance(write, Delete) else [write.table.name]
        )
    }
    recorded = written & _RECORDED.keys()
    target = statement.table
    if isinstance(statement, Update) and isinstance(target, Table) and recorded == {target.name}:
        # Its children are the columns it sets and what it sets them to.
        sets = {part.name for part in statement.get_children() if isinstance(part, ColumnClause)}
        return not sets.isdisjoint(_RECORDED[target.name])
    return bool(recorded)


def timeline_ddl(table: str, rule: TimelineRule) -> str | None:
    """Return the DDL of the trigger table's declaration asks for; None when it records nothing."""
    if isinstance(rule, NotRecorded):
        return None
    # A space after each colon: SQLAlchemy reads ":1800" in a statement as a parameter.
    argument = json.dumps(_spec(rule), sort_keys=True, separators=(",", ": ")).replace("'", "''")
    events, when = ["INSERT"], ""
    if watched := _watched(rule):
        events.append(f"UPDATE OF {', '.join(_quote(name) for name in watched)}")
    if isinstance(rule, Records) or rule.ends_when_deleted:
        events.append("DELETE")
    if isinstance(rule, RecordsWork) and rule.only is not None:
        column, values = rule.only
        admitted = ", ".join(f"'{value}'" for value in values)
        when = f"WHEN (NEW.{_quote(column)} IN ({admitted})) "
    return (
        f"CREATE TRIGGER {TIMELINE_TRIGGER} AFTER {' OR '.join(events)} ON {table} "
        f"FOR EACH ROW {when}EXECUTE FUNCTION {TIMELINE_TRIGGER}_record('{argument}')"
    )
