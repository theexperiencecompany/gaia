"""Repository for the timeline: the entries work writes for itself, the sweep of what never ended, and reads.

A plain change is written by its table's trigger, never here. Every statement a user's reader
runs pins user_id; the sweep and the retention fold are the only ones across users.
"""

from collections.abc import Sequence
from datetime import datetime, timedelta

from pydantic import BaseModel, ConfigDict
from sqlalchemy import (
    ColumnElement,
    Date,
    Executable,
    Integer,
    Text,
    case,
    cast,
    delete,
    exists,
    func,
    insert,
    literal,
    null,
    or_,
    select,
    text,
    update as sql_update,
)
from sqlalchemy.dialects.postgresql import JSONB, insert as pg_insert
from sqlalchemy.orm import InstrumentedAttribute, aliased

from app.constants.timeline import (
    PROBLEM_RESULTS,
    REGULAR_KINDS,
    SET_OFF_NOTHING,
    UNMATCHED_FOLD_WINDOW,
    Kind,
    Result,
    Who,
    Why,
)
from app.db.postgresql import Base
from app.db.repositories.postgres_base import ASCENDING, DESCENDING, UserScopedPostgresRepository
from app.db.repositories.todo_sql import hidden_ids
from app.db.tables.conversations import BotSessionRow, ConversationRow
from app.db.tables.identity import UserRow
from app.db.tables.timeline import TimelineEntryRow
from app.db.timeline_rules import Records
from app.db.unit_of_work import unit_of_work
from app.models.timeline_models import Attempt, Outcome, TimelineEntry

_Row = TimelineEntryRow
_OPEN = _Row.result == Result.OPEN.value
_AT = "at"


def _owner_of(conversation_id: str | InstrumentedAttribute[str]) -> ColumnElement[str]:
    owner = select(ConversationRow.user_id).where(
        ConversationRow.conversation_id == conversation_id
    )
    return owner.scalar_subquery()


def _told_to(user_id: str) -> tuple[ColumnElement[bool], ...]:
    """Keep the user's entries, less those about a todo they never see, its chat, or a call its run made."""
    todos = hidden_ids(user_id)
    chats = select(ConversationRow.conversation_id).where(
        ConversationRow.user_id == user_id, ConversationRow.todo_id.in_(todos)
    )
    run = aliased(_Row)
    runs = select(run.key).where(run.user_id == user_id, run.on_id.in_(todos))
    return (
        _Row.user_id == user_id,
        or_(_Row.on_id.is_(None), _Row.on_id.not_in(todos.union_all(chats))),
        or_(_Row.what != Kind.TOOL_CALLED, _Row.cause.is_(None), _Row.cause.not_in(runs)),
    )


class TimelineUpdate(BaseModel):
    """Entries are ended by end(), never patched, so an update names nothing."""

    model_config = ConfigDict(extra="forbid")


class ThingTold(BaseModel):
    """Whose a thing is and what they call it."""

    user_id: str
    name: str | None


class TimelineFilter(BaseModel):
    """What a reader asked the timeline for; every field narrows, none is required."""

    model_config = ConfigDict(frozen=True)

    since: datetime
    until: datetime | None = None
    #: Kinds as noun.verb, or noun.* for everything about a noun.
    what: tuple[str, ...] = ()
    #: An id, or part of the name the user calls it.
    on: str | None = None
    results: tuple[Result, ...] = ()
    why: Why | None = None
    who: Who | None = None


class TimelineCount(BaseModel):
    """How many entries share one kind, name, result and reason, and when the last was."""

    what: str
    on_name: str | None
    result: Result
    why: Why | None
    count: int
    last_at: datetime
    last_id: int


class TimelineEntriesRepository(UserScopedPostgresRepository[TimelineEntry, TimelineUpdate]):
    table = TimelineEntryRow
    document_model = TimelineEntry
    update_model = TimelineUpdate
    uses_object_id = False

    async def start(self, user_id: str, attempt: Attempt) -> TimelineEntry | None:
        """Write the attempt as open; the same key again is another try of it. None when the user is gone."""
        return await self._write(user_id, attempt, None)

    async def tell(self, user_id: str, attempt: Attempt, outcome: Outcome) -> TimelineEntry | None:
        """Write an attempt that already ended, in one statement; None when the user is gone."""
        return await self._write(user_id, attempt, outcome)

    async def _write(
        self, user_id: str, attempt: Attempt, outcome: Outcome | None
    ) -> TimelineEntry | None:
        details = {
            **({"about": dict(attempt.about)} if attempt.about else {}),
            **(outcome.details if outcome else {}),
        }
        values = {
            "user_id": UserRow.id,
            "what": literal(attempt.what),
            "who": literal(attempt.who.value),
            "on_id": literal(attempt.on_id),
            "on_name": literal(attempt.on_name),
            "result": literal((outcome.result if outcome else Result.OPEN).value),
            "why": literal(outcome.why if outcome else attempt.why),
            "key": literal(attempt.key),
            "cause": literal(attempt.cause),
            "due_at": literal(attempt.due_at),
            "ends_by": null() if outcome else literal(attempt.ends_by),
            "ended_at": func.now() if outcome else null(),
            "details": literal(details, JSONB),
        }
        statement = pg_insert(_Row).from_select(
            list(values), select(*values.values()).where(UserRow.id == user_id)
        )
        excluded = statement.excluded
        return await self._one(
            statement.on_conflict_do_update(
                index_elements=[_Row.user_id, _Row.key],
                set_={
                    "tries": _Row.tries + 1,
                    "result": excluded.result,
                    "why": excluded.why,
                    "ends_by": excluded.ends_by,
                    "ended_at": excluded.ended_at,
                    "details": _Row.details.op("||")(excluded.details),
                },
            ).returning(*self._document_columns())
        )

    async def end(self, user_id: str, key: str, outcome: Outcome) -> TimelineEntry | None:
        """End the attempt, even one the sweep already took for dead; None when nothing started it."""
        return await self._one(self._ending(outcome, _Row.user_id == user_id, _Row.key == key))

    async def postpone(self, user_id: str, key: str, ends_by: datetime, last: Outcome) -> int:
        """Give an open attempt until ends_by, keeping what went wrong on its last try."""
        return await self._rowcount(
            sql_update(_Row)
            .where(_Row.user_id == user_id, _Row.key == key, _OPEN)
            .values(ends_by=ends_by, details=_Row.details.op("||")(last.details))
        )

    async def end_open(self, user_id: str, what: Kind, on_id: str, outcome: Outcome) -> int:
        """End what is open of this kind on this thing, for work that runs one at a time per thing."""
        ended = self._ending(
            outcome, _Row.user_id == user_id, _Row.on_id == on_id, _Row.what == what, _OPEN
        )
        return len(await self._all(ended))

    async def end_delivered(self, conversation_id: str, through_seq: int) -> int:
        """End as done the messages a chat app has shown, up to through_seq of the conversation."""
        seq = cast(_Row.details[("about", "seq")].astext, Integer)
        ended = self._ending(
            Outcome(Result.DONE),
            _Row.user_id == _owner_of(conversation_id),
            _Row.on_id == conversation_id,
            _Row.what == Kind.MESSAGE_SENT,
            _OPEN,
            seq <= through_seq,
        )
        return len(await self._all(ended))

    async def fail_newest_message(
        self, platform: str, platform_user_id: str, outcome: Outcome
    ) -> int:
        """End as failed what the chat app still owed this account, or the last message it had taken."""
        chat = aliased(BotSessionRow)
        newest = (
            select(_Row.id)
            .join(chat, chat.conversation_id == _Row.on_id)
            .where(
                chat.platform == platform,
                chat.platform_user_id == platform_user_id,
                or_(chat.channel_id.is_(None), chat.channel_id == chat.platform_user_id),
                _Row.user_id == _owner_of(chat.conversation_id),
                _Row.what == Kind.MESSAGE_SENT,
            )
            .order_by(_OPEN.desc(), _Row.id.desc())
            .limit(1)
        )
        return len(await self._all(self._ending(outcome, _Row.id.in_(newest))))

    def _ending(self, outcome: Outcome, *where: ColumnElement[bool]) -> Executable:
        return (
            sql_update(_Row)
            .where(*where)
            .values(
                result=outcome.result.value,
                why=outcome.why.value if outcome.why else None,
                ended_at=func.now(),
                ends_by=None,
                details=_Row.details.op("||")(outcome.details),
            )
            .returning(*self._document_columns())
        )

    async def caused(self, user_id: str, key: str, whats: Sequence[Kind]) -> bool:
        """Whether the attempt led to an entry of one of these kinds that did not fail."""
        failed = [Result.FAILED.value, Result.DIED.value, Result.REFUSED.value]
        return await self._exists(
            _Row.user_id == user_id,
            _Row.cause == key,
            _Row.what.in_(whats),
            _Row.result.not_in(failed),
        )

    async def told_as(self, thing: type[Base], thing_id: str) -> ThingTold | None:
        """Read whose thing it is and its name, from the columns its own timeline rule names."""
        rule = thing.timeline
        if not isinstance(rule, Records) or not isinstance(rule.owner, str):
            raise TypeError(
                f"{thing.__name__} does not name its owner and itself in its own columns"
            )
        columns = thing.__table__.columns
        name = columns[rule.name] if isinstance(rule.name, str) else null()
        rows = await self._rows(
            select(columns[rule.owner].label("user_id"), name.label("name")).where(
                columns[rule.id] == thing_id
            )
        )
        return ThingTold.model_validate(dict(rows[0])) if rows else None

    # ---- the sweep and the fold: across users, run by crons only ----

    @unit_of_work
    async def end_overdue(self, before: datetime, limit: int) -> list[TimelineEntry]:
        """Take for dead what should have ended by before, unless something it caused is still open."""
        child = aliased(_Row)
        waits_on_a_child = exists().where(
            child.user_id == _Row.user_id,
            child.cause == _Row.key,
            child.result == Result.OPEN.value,
            child.ends_by.is_(None),
        )
        overdue = (
            select(_Row.id)
            .where(_OPEN, _Row.ends_by < before, ~waits_on_a_child)
            .order_by(_Row.ends_by)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        return await self._all(self._ending(Outcome(Result.DIED, Why.LOST), _Row.id.in_(overdue)))

    async def note_missed(self, before: datetime, now: datetime) -> int:
        """Write an entry for each run that was due before that time and has not started; once per due time."""
        return await self._rowcount(text(_NOTE_MISSED).bindparams(before=before, now=now))

    @unit_of_work
    async def fold_unmatched(self, before: datetime) -> int:
        """Replace events that set nothing off before then with one daily count each, a rule's kept per thing."""
        unmatched = [
            _Row.what.in_(SET_OFF_NOTHING),
            _Row.result == Result.NOTHING.value,
            _Row.at < before,
            _Row.at >= before - UNMATCHED_FOLD_WINDOW,
            ~_Row.details.has_key("folded"),
        ]
        day = cast(_Row.at, Date)
        # An event's own id is new each time; what a rule belongs to is the same every day.
        thing = case((_Row.what != Kind.EVENT_RECEIVED, _Row.on_id))
        folded = select(
            _Row.user_id,
            func.max(_Row.at),
            _Row.what,
            func.max(_Row.who),
            thing,
            _Row.on_name,
            _Row.result,
            _Row.why,
            func.max(_Row.ended_at),
            literal("folded:").concat(cast(func.gen_random_uuid(), Text)),
            func.jsonb_build_object("folded", func.count()),
        ).where(*unmatched)
        await self._rowcount(
            insert(_Row).from_select(
                [
                    "user_id",
                    "at",
                    "what",
                    "who",
                    "on_id",
                    "on_name",
                    "result",
                    "why",
                    "ended_at",
                    "key",
                    "details",
                ],
                folded.group_by(
                    _Row.user_id, day, _Row.what, thing, _Row.on_name, _Row.result, _Row.why
                ),
            )
        )
        return await self._rowcount(delete(_Row).where(*unmatched))

    # What a user's reader asks.

    def _asked(self, user_id: str, asked: TimelineFilter) -> list[ColumnElement[bool]]:
        where: list[ColumnElement[bool]] = [*_told_to(user_id), _Row.at >= asked.since]
        if asked.until is not None:
            where.append(_Row.at < asked.until)
        if asked.what:
            where.append(
                or_(
                    *(
                        _Row.what.startswith(what.removesuffix("*"), autoescape=True)
                        if what.endswith("*")
                        else _Row.what == what
                        for what in asked.what
                    )
                )
            )
        if asked.on:
            where.append(
                or_(_Row.on_id == asked.on, _Row.on_name.icontains(asked.on, autoescape=True))
            )
        if asked.results:
            where.append(_Row.result.in_([result.value for result in asked.results]))
        if asked.why is not None:
            where.append(_Row.why == asked.why.value)
        if asked.who is not None:
            where.append(_Row.who == asked.who.value)
        return where

    async def list_asked(
        self, user_id: str, asked: TimelineFilter, *, limit: int
    ) -> list[TimelineEntry]:
        """List the newest entries the filter keeps, newest first."""
        return await self._find(
            *self._asked(user_id, asked), sort=[(_AT, DESCENDING), ("id", DESCENDING)], limit=limit
        )

    async def count_asked(self, user_id: str, asked: TimelineFilter) -> list[TimelineCount]:
        """Count what the filter keeps by kind, name, result and reason, most first."""
        grouped = (_Row.what, _Row.on_name, _Row.result, _Row.why)
        count = func.sum(func.coalesce(cast(_Row.details[("folded",)].astext, Integer), 1))
        rows = await self._rows(
            select(
                *grouped,
                count.label("count"),
                func.max(_Row.at).label("last_at"),
                func.max(_Row.id).label("last_id"),
            )
            .where(*self._asked(user_id, asked))
            .group_by(*grouped)
            .order_by(count.desc(), func.max(_Row.at).desc())
        )
        return [TimelineCount.model_validate(dict(row)) for row in rows]

    async def get_entry(self, user_id: str, entry_id: int) -> TimelineEntry | None:
        """Return one of the user's entries."""
        return await self._find_one(*_told_to(user_id), _Row.id == entry_id)

    async def get_by_key(self, user_id: str, key: str) -> TimelineEntry | None:
        """Return the user's entry known by key."""
        return await self._find_one(*_told_to(user_id), _Row.key == key)

    async def list_caused(self, user_id: str, key: str, *, limit: int) -> list[TimelineEntry]:
        """List what the entry known by key caused, oldest first."""
        return await self._find(
            *_told_to(user_id), _Row.cause == key, sort=[("id", ASCENDING)], limit=limit
        )

    async def list_open(self, user_id: str, *, limit: int) -> list[TimelineEntry]:
        """List what has started and not ended, oldest first."""
        return await self._find(*_told_to(user_id), _OPEN, sort=[(_AT, ASCENDING)], limit=limit)

    async def list_problems(
        self, user_id: str, since: datetime, *, limit: int
    ) -> list[TimelineEntry]:
        """List the newest entries that left the user without what they asked for, and have not worked since."""
        later = aliased(_Row)
        worked_since = exists().where(
            later.user_id == _Row.user_id,
            later.on_id == _Row.on_id,
            later.what == _Row.what,
            later.at > _Row.at,
            later.result == Result.DONE.value,
        )
        return await self._find(
            *_told_to(user_id),
            _Row.at >= since,
            _Row.result.in_([result.value for result in PROBLEM_RESULTS]),
            ~worked_since,
            sort=[(_AT, DESCENDING)],
            limit=limit,
        )

    async def usual_gaps(self, user_id: str, since: datetime) -> list["UsualGap"]:
        """Read how far apart each regular thing normally succeeds and when it last did, less those deleted."""
        gone = aliased(_Row)
        deleted = exists().where(
            gone.user_id == _Row.user_id,
            gone.on_id == _Row.on_id,
            gone.what == func.split_part(_Row.what, ".", 1).concat(".deleted"),
        )
        gaps = (
            select(
                _Row.what,
                _Row.on_id,
                _Row.on_name,
                _Row.at,
                (
                    _Row.at
                    - func.lag(_Row.at).over(partition_by=(_Row.what, _Row.on_id), order_by=_Row.at)
                ).label("gap"),
            )
            .where(
                *_told_to(user_id),
                _Row.at >= since,
                _Row.result == Result.DONE.value,
                _Row.on_id.is_not(None),
                _Row.what.in_(REGULAR_KINDS),
                ~deleted,
            )
            .subquery()
        )
        rows = await self._rows(
            select(
                gaps.c.what,
                gaps.c.on_id,
                func.max(gaps.c.on_name).label("on_name"),
                func.count().label("times"),
                func.max(gaps.c.at).label("last_at"),
                func.percentile_cont(0.5).within_group(gaps.c.gap).label("usual_gap"),
            )
            .group_by(gaps.c.what, gaps.c.on_id)
            .having(func.count() >= _ENOUGH_TIMES)
        )
        return [UsualGap.model_validate(dict(row)) for row in rows]


#: How often a thing must have worked before its rhythm says anything.
_ENOUGH_TIMES = 4


class UsualGap(BaseModel):
    """One repeated thing's rhythm."""

    what: str
    on_id: str
    on_name: str | None
    times: int
    last_at: datetime
    usual_gap: timedelta


# A run is due when its thing is switched on and its time has passed; the entry its own start
# would have written carries the same key, so a run that is only late is never told as missed twice.
_NOTE_MISSED = """
WITH due AS (
    SELECT user_id, 'workflow' AS noun, 'ran' AS verb, id, title, trigger_next_run AS due
    FROM workflows WHERE activated AND trigger_next_run < :before AND user_id IS NOT NULL
    UNION ALL
    SELECT user_id, 'reminder', 'sent', id, title, scheduled_at
    FROM reminders WHERE status = 'scheduled' AND scheduled_at < :before
    UNION ALL
    SELECT user_id, 'todo', 'ran', id, title, scheduled_at
    FROM todos WHERE NOT completed AND pause_reason IS NULL AND scheduled_at < :before
)
INSERT INTO timeline_entries
    (user_id, at, what, who, on_id, on_name, result, why, key, due_at, ended_at)
SELECT due.user_id, :now, noun || '.' || verb, 'schedule', due.id, due.title, 'missed', 'never_queued',
    'missed:' || noun || ':' || due.id || ':' || extract(epoch FROM due.due)::bigint, due.due, :now
FROM due JOIN users ON users.id = due.user_id
ON CONFLICT (user_id, key) DO NOTHING
"""

timeline_entries_repository = TimelineEntriesRepository()
