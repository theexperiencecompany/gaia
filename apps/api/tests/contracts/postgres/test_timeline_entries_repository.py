"""Each statement of the timeline's repository on real Postgres: what it touches, and what sits right beside it untouched."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import TypedDict, Unpack

from pydantic import JsonValue
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser

from app.constants.timeline import Kind, Result, Who, Why
from app.db.postgresql import Base
from app.db.repositories.bot_sessions import bot_session_repository
from app.db.repositories.conversations import conversation_repository
from app.db.repositories.timeline_entries import (
    TimelineFilter,
    timeline_entries_repository as repo,
)
from app.db.repositories.todos import todo_repository
from app.db.tables.automation import WorkflowExecutionRow
from app.db.tables.productivity import ReminderRow, TodoSubtaskRow
from app.db.tables.timeline import TimelineEntryRow
from app.models.timeline_models import Attempt, Outcome, TimelineEntry, done, failed, nothing
from app.models.todo_models import TodoDocument

USER = "6812f0b3c9a14e2b7d5a9e01"
OTHER = "6812f0b3c9a14e2b7d5a9e02"
NOW = datetime(2026, 12, 28, 10, tzinfo=UTC)
HOUR, DAY = timedelta(hours=1), timedelta(days=1)
SENT, RAN = Kind.MESSAGE_SENT, Kind.WORKFLOW_RAN


@pytest.fixture(autouse=True)
async def _people(pg_engine: AsyncEngine, make_user: MakeUser) -> None:
    await make_user(USER)
    await make_user(OTHER)
    await _run(pg_engine, "DELETE FROM timeline_entries")


async def _run(engine: AsyncEngine, statement: str, **values: object) -> None:
    async with engine.begin() as connection:
        await connection.execute(text(statement), values)


class Written(TypedDict, total=False):
    """What a test says of an entry; the rest is a run of USER's, at NOW, still open."""

    what: str
    user: str
    at: datetime
    outcome: Outcome
    on_id: str | None
    on_name: str
    cause: str
    ends_by: datetime
    about: dict[str, JsonValue]


class Book:
    """Writes entries at chosen times and reads their results back by key."""

    def __init__(self, engine: AsyncEngine) -> None:
        self.engine = engine

    async def add(self, key: str, **written: Unpack[Written]) -> None:
        user, outcome = written.get("user", USER), written.get("outcome")
        attempt = Attempt(
            Kind.WORKFLOW_RAN,
            key,
            Who.GAIA,
            on_id=written.get("on_id"),
            on_name=written.get("on_name"),
            cause=written.get("cause"),
            ends_by=written.get("ends_by"),
            about=written.get("about", {}),
        )
        if outcome is None:
            await repo.start(user, attempt)
        else:
            await repo.tell(user, attempt, outcome)
        await _run(
            self.engine,
            "UPDATE timeline_entries SET at = :at, what = :what WHERE user_id = :user AND key = :key",
            at=written.get("at", NOW),
            what=written.get("what", RAN),
            user=user,
            key=key,
        )

    async def settle(self) -> None:
        """Let Postgres see how small the table is, so it reads rows as they lie and only an ORDER BY orders them."""
        await _run(self.engine, "ANALYZE timeline_entries")

    async def results(self) -> dict[str, str]:
        async with self.engine.connect() as connection:
            rows = await connection.execute(
                text("SELECT user_id = :user AS mine, key, result FROM timeline_entries"),
                {"user": USER},
            )
            return {key if mine else f"other {key}": result for mine, key, result in rows}


@pytest.fixture
def book(pg_engine: AsyncEngine) -> Book:
    return Book(pg_engine)


def _keys(entries: Sequence[TimelineEntry]) -> list[str]:
    return [entry.key for entry in entries]


async def test_an_attempt_is_stored_whole_and_trying_it_again_counts() -> None:
    attempt = Attempt(
        RAN,
        "k",
        Who.SCHEDULE,
        on_id="w1",
        on_name="Report",
        cause="log:m1",
        due_at=NOW,
        ends_by=NOW + HOUR,
        why=Why.QUIET_HOURS,
        about={"n": 1},
    )
    first = await repo.start(USER, attempt)
    assert first is not None
    assert first.model_dump(exclude={"id", "at"}) == {
        "user_id": USER,
        "what": "workflow.ran",
        "who": Who.SCHEDULE,
        "on_id": "w1",
        "on_name": "Report",
        "result": Result.OPEN,
        "why": Why.QUIET_HOURS,
        "key": "k",
        "cause": "log:m1",
        "due_at": NOW,
        "ends_by": NOW + HOUR,
        "ended_at": None,
        "tries": 1,
        "details": {"about": {"n": 1}},
    }
    again = await repo.tell(USER, attempt, failed(Why.TIMED_OUT, "slow"))
    assert again is not None
    assert (again.id, again.tries, again.result, again.why, again.ends_by) == (
        first.id,
        2,
        Result.FAILED,
        Why.TIMED_OUT,
        None,
    )
    assert again.ended_at is not None
    assert again.details == {"about": {"n": 1}, "message": "slow"}


async def test_an_end_is_only_that_users_attempt_and_takes_its_deadline_away(book: Book) -> None:
    await book.add("k", ends_by=NOW)
    await book.add("k2")
    await book.add("k", user=OTHER)
    ended = await repo.end(USER, "k", failed(Why.LOST, code="E"))
    assert ended is not None
    assert (ended.ends_by, ended.details) == (None, {"code": "E"})
    assert await book.results() == {"k": "failed", "k2": "open", "other k": "open"}


async def test_only_an_open_attempt_of_that_user_can_be_given_more_time(book: Book) -> None:
    await book.add("k", ends_by=NOW)
    await book.add("over", outcome=done())
    await book.add("k", user=OTHER, ends_by=NOW)
    await book.add("k2", ends_by=NOW)
    assert await repo.postpone(USER, "k", NOW + HOUR, failed(Why.TIMED_OUT, "slow")) == 1
    assert await repo.postpone(USER, "over", NOW + HOUR, done()) == 0
    entry = await repo.get_by_key(USER, "k")
    assert entry is not None
    assert (entry.ends_by, entry.details, entry.result) == (
        NOW + HOUR,
        {"message": "slow"},
        Result.OPEN,
    )
    for user, key in ((OTHER, "k"), (USER, "k2")):
        untouched = await repo.get_by_key(user, key)
        assert untouched is not None
        assert untouched.ends_by == NOW


@pytest.fixture
async def chats(pg_engine: AsyncEngine) -> None:
    """Store a WhatsApp and a Telegram chat of USER's, and OTHER's WhatsApp."""
    for chat, user, platform, there in (
        ("c1", USER, "whatsapp", "1555"),
        ("c2", USER, "telegram", "1555"),
        ("c3", OTHER, "whatsapp", "1666"),
    ):
        await _run(
            pg_engine,
            "INSERT INTO conversations (conversation_id, user_id, source) VALUES (:c, :u, :p)",
            c=chat,
            u=user,
            p=platform,
        )
        await bot_session_repository.claim_session(
            session_key=f"{platform}:{there}",
            platform=platform,
            platform_user_id=there,
            channel_id=None,
            candidate_conversation_id=chat,
        )
    await _run(pg_engine, "DELETE FROM timeline_entries")


@pytest.mark.usefixtures("chats")
async def test_a_chat_app_that_showed_a_message_ends_that_chats_messages_up_to_it(
    book: Book,
) -> None:
    await book.add("shown", what=SENT, on_id="c1", about={"seq": 5})
    await book.add("later", what=SENT, on_id="c1", about={"seq": 6})
    await book.add("another chat", what=SENT, on_id="c2", about={"seq": 5})
    await book.add("not a message", what=RAN, on_id="c1", about={"seq": 5})
    await book.add("failed", what=SENT, on_id="c1", about={"seq": 4}, outcome=failed(Why.LOST))
    await book.add("not theirs", user=OTHER, what=SENT, on_id="c1", about={"seq": 5})
    assert await repo.end_delivered("c1", 5) == 1
    assert await book.results() == {
        "shown": "done",
        "later": "open",
        "another chat": "open",
        "not a message": "open",
        "failed": "failed",
        "other not theirs": "open",
    }


@pytest.mark.usefixtures("chats")
async def test_a_refused_message_is_the_newest_the_app_still_owes_that_person(book: Book) -> None:
    await book.add("owed", what=SENT, on_id="c1")
    await book.add("owed too", what=SENT, on_id="c1")
    await book.add("newer, taken", what=SENT, on_id="c1", outcome=done())
    await book.add("telegram", what=SENT, on_id="c2")
    await book.add("not a message", what=RAN, on_id="c1")
    await book.add("someone else", user=OTHER, what=SENT, on_id="c3")
    await book.add("not theirs", user=OTHER, what=SENT, on_id="c1")
    before = await book.results()
    assert await repo.fail_newest_message("whatsapp", "1555", failed(Why.SERVICE_REJECTED)) == 1
    assert await book.results() == {**before, "owed too": "failed"}
    await repo.fail_newest_message("whatsapp", "1555", failed(Why.SERVICE_REJECTED))
    await repo.fail_newest_message("whatsapp", "1555", failed(Why.SERVICE_REJECTED))
    # Nothing is owed any more, so it is the last one the app had taken.
    assert await book.results() == {
        **before,
        "owed": "failed",
        "owed too": "failed",
        "newer, taken": "failed",
    }


@pytest.mark.parametrize(
    ("entry", "proves"),
    [
        ({"outcome": done()}, True),
        ({}, True),
        ({"outcome": nothing(Why.NOTHING_NEW)}, True),
        ({"outcome": failed(Why.LOST)}, False),
        ({"outcome": Outcome(Result.DIED)}, False),
        ({"outcome": Outcome(Result.REFUSED)}, False),
        ({"cause": "another job"}, False),
        ({"what": Kind.TODO_RAN}, False),
        ({"user": OTHER}, False),
    ],
)
async def test_only_a_users_own_unfailed_entry_from_that_job_proves_it(
    book: Book, entry: Written, proves: bool
) -> None:
    from_the_job: Written = {"what": SENT, "cause": "job", **entry}
    await book.add("p", **from_the_job)
    assert await repo.caused(USER, "job", [SENT]) is proves


async def test_a_thing_is_told_by_the_columns_its_table_names(pg_engine: AsyncEngine) -> None:
    await _run(
        pg_engine,
        "INSERT INTO reminders (id, user_id, payload) VALUES ('66f000000000000000000001', :user,"
        " jsonb_build_object('title', 'Pay rent', 'body', 'Now'))",
        user=USER,
    )
    told = await repo.told_as(ReminderRow, "66f000000000000000000001")
    assert told is not None
    assert (told.user_id, told.name) == (USER, "Pay rent")
    assert await repo.told_as(ReminderRow, "66f000000000000000000002") is None


@pytest.mark.parametrize("table", [WorkflowExecutionRow, TodoSubtaskRow, TimelineEntryRow])
async def test_a_table_that_does_not_name_its_owner_itself_is_refused(table: type[Base]) -> None:
    with pytest.raises(TypeError) as refused:
        await repo.told_as(table, "x")
    assert str(refused.value) == (
        f"{table.__name__} does not name its owner and itself in its own columns"
    )


async def test_the_sweep_ends_the_longest_overdue_first_and_leaves_what_waits_on_a_person(
    book: Book,
) -> None:
    await book.add("older", ends_by=NOW - HOUR * 2)
    await book.add("oldest", ends_by=NOW - HOUR * 3)
    await book.add("exactly now", ends_by=NOW)
    await book.add("no deadline")
    await book.add("over", outcome=done())
    await _run(
        book.engine,
        "UPDATE timeline_entries SET ends_by = :at WHERE key = 'over'",
        at=NOW - DAY,
    )
    await book.add("asks", ends_by=NOW - HOUR * 5)
    await book.add("the ask", cause="asks")
    # Each of these looks like an open ask of "older" and is not one.
    await book.add("answered", cause="older", outcome=done())
    await book.add("has a deadline", cause="older", ends_by=NOW + HOUR)
    await book.add("not theirs", user=OTHER, cause="older")
    await book.settle()
    assert _keys(await repo.end_overdue(NOW, 1)) == ["oldest"]
    [older] = await repo.end_overdue(NOW, 10)
    assert (older.key, older.result, older.why, older.ends_by) == (
        "older",
        Result.DIED,
        Why.LOST,
        None,
    )
    assert await repo.end_overdue(NOW, 10) == []


async def test_two_sweeps_at_once_do_not_wait_for_each_other(
    book: Book, pg_engine: AsyncEngine
) -> None:
    await book.add("held", ends_by=NOW - HOUR * 2)
    await book.add("free", ends_by=NOW - HOUR)
    async with pg_engine.begin() as connection:
        await connection.execute(
            text("SELECT id FROM timeline_entries WHERE key = 'held' FOR UPDATE")
        )
        assert _keys(await repo.end_overdue(NOW, 10)) == ["free"]


async def test_the_fold_takes_a_week_of_what_set_nothing_off_and_counts_it_by_day_and_reason(
    book: Book,
) -> None:
    quiet, gone = nothing(Why.NO_MATCH), nothing(Why.FILTERED_OUT)
    event, skipped = Kind.EVENT_RECEIVED, Kind.WORKFLOW_SKIPPED
    noon = NOW.replace(hour=12)
    for key, what, at, outcome, thing in (
        ("a1", event, noon - DAY * 3, quiet, "ev1"),
        ("a2", event, noon - DAY * 3 + HOUR, quiet, "ev2"),
        ("a3", event, noon - DAY * 3, gone, "ev3"),
        ("b1", event, noon - DAY * 4, quiet, "ev4"),
        ("s1", skipped, noon - DAY * 3, gone, "w1"),
        ("s2", skipped, noon - DAY * 3, gone, "w1"),
        ("s3", skipped, noon - DAY * 3, gone, "w2"),
        ("too new", event, NOW, quiet, "ev5"),
        ("oldest taken", event, NOW - DAY * 7, quiet, "ev6"),
        ("too old", event, NOW - DAY * 7 - HOUR, quiet, "ev7"),
        ("ran", event, noon - DAY * 3, done(), "ev8"),
        ("a run", RAN, noon - DAY * 3, quiet, "w1"),
    ):
        await book.add(key, what=what, at=at, outcome=outcome, on_id=thing, on_name="new_email")
    assert await repo.fold_unmatched(NOW) == 8
    async with book.engine.connect() as connection:
        rows = await connection.execute(
            text(
                "SELECT what, CAST(at AT TIME ZONE 'UTC' AS date)::text, on_id, why, user_id,"
                " (details ->> 'folded')::int, key LIKE 'folded:%' AND length(key) = 43"
                " FROM timeline_entries WHERE details ? 'folded' ORDER BY 1, 2, 4, 3"
            )
        )
        folded = [tuple(row) for row in rows]
    assert folded == [
        ("event.received", "2026-12-21", None, "no_match", USER, 1, True),
        ("event.received", "2026-12-24", None, "no_match", USER, 1, True),
        ("event.received", "2026-12-25", None, "filtered_out", USER, 1, True),
        ("event.received", "2026-12-25", None, "no_match", USER, 2, True),
        ("workflow.skipped", "2026-12-25", "w1", "filtered_out", USER, 2, True),
        ("workflow.skipped", "2026-12-25", "w2", "filtered_out", USER, 1, True),
    ]
    assert {"too new", "too old", "ran", "a run"} < (await book.results()).keys()


@pytest.mark.parametrize(
    ("asked", "kept"),
    [
        ({"since": NOW - HOUR}, ["b", "a"]),
        ({"until": NOW}, ["a", "z"]),
        ({"what": ("workflow.ran",)}, ["b"]),
        ({"what": ("workflow.*",)}, ["b", "z"]),
        ({"what": ("workf%.*",)}, []),
        ({"on": "id_b"}, ["b"]),
        ({"on": "50% OFF"}, ["a"]),
        ({"on": "5_%"}, []),
        ({"results": (Result.DONE, Result.FAILED)}, ["b", "a"]),
        ({"why": Why.LOST}, ["a"]),
        ({"who": Who.APP}, ["z"]),
        ({"who": Who.GAIA}, ["b", "a"]),
    ],
)
async def test_each_filter_keeps_exactly_what_it_names(
    book: Book, pg_engine: AsyncEngine, asked: dict[str, object], kept: list[str]
) -> None:
    await book.add("b", at=NOW, on_id="id_b", outcome=done())
    await book.add("a", what=SENT, at=NOW - HOUR, on_name="Deals 50% off", outcome=failed(Why.LOST))
    await book.add("z", what="workflow.changed", at=NOW - DAY)
    await _run(pg_engine, "UPDATE timeline_entries SET who = 'app' WHERE key = 'z'")
    await book.add("b", user=OTHER, on_id="id_b", outcome=done())
    wanted = TimelineFilter.model_validate({"since": NOW - DAY, **asked})
    assert _keys(await repo.list_asked(USER, wanted, limit=10)) == kept
    assert sorted(count.what for count in await repo.count_asked(USER, wanted)) == sorted(
        {"b": "workflow.ran", "a": "message.sent", "z": "workflow.changed"}[key] for key in kept
    )


async def test_a_list_is_the_newest_and_of_one_moment_the_last_written(book: Book) -> None:
    for key in ("first", "second", "third"):
        await book.add(key, at=NOW)
    asked = TimelineFilter(since=NOW - DAY)
    assert _keys(await repo.list_asked(USER, asked, limit=2)) == ["third", "second"]


async def test_counts_put_the_most_first_and_of_equals_the_latest(book: Book) -> None:
    await book.add("a", what="goal.made", at=NOW - HOUR * 5, outcome=done())
    await book.add("b", what="note.made", at=NOW - HOUR, outcome=done())
    await book.add("e", what="todo.made", at=NOW - HOUR * 3, outcome=done())
    for key in ("c", "d"):
        await book.add(key, what="link.made", at=NOW - HOUR * 9, outcome=done())
    counts = await repo.count_asked(USER, TimelineFilter(since=NOW - DAY))
    assert [(count.what, count.count) for count in counts] == [
        ("link.made", 2),
        ("note.made", 1),
        ("todo.made", 1),
        ("goal.made", 1),
    ]


async def test_what_one_entry_caused_and_what_is_open_are_the_users_own_oldest_first(
    book: Book,
) -> None:
    await book.add("one", cause="k", at=NOW)
    await book.add("two", cause="k", at=NOW - HOUR)
    await book.add("three", cause="k", at=NOW - DAY)
    await book.add("unrelated", outcome=done())
    await book.add("four", user=OTHER, cause="k")
    assert _keys(await repo.list_caused(USER, "k", limit=2)) == ["one", "two"]
    assert len(await repo.list_caused(USER, "k", limit=9)) == 3
    assert _keys(await repo.list_open(USER, limit=2)) == ["three", "two"]
    assert len(await repo.list_open(USER, limit=9)) == 3
    assert await repo.get_by_key(USER, "four") is None


async def test_a_problem_stands_until_the_same_thing_of_the_same_kind_works_later(
    book: Book,
) -> None:
    bad = failed(Why.LOST)
    await book.add("fixed", on_id="w1", at=NOW, outcome=bad)
    await book.add("fix", on_id="w1", at=NOW + HOUR, outcome=done())
    # Each of these has a success beside it that proves nothing about it.
    await book.add("worked before", on_id="w2", at=NOW, outcome=bad)
    await book.add("before", on_id="w2", at=NOW - HOUR, outcome=done())
    await book.add("at once", on_id="w3", at=NOW, outcome=bad)
    await book.add("same moment", on_id="w3", at=NOW, outcome=done())
    await book.add("other kind", on_id="w4", at=NOW, outcome=bad)
    await book.add("kind", what=SENT, on_id="w4", at=NOW + HOUR, outcome=done())
    await book.add("other user", on_id="w5", at=NOW, outcome=bad)
    await book.add("user", user=OTHER, on_id="w5", at=NOW + HOUR, outcome=done())
    await book.add("on nothing", at=NOW, outcome=bad)
    await book.add("nothing", at=NOW + HOUR, outcome=done())
    await book.add("oldest", on_id="w6", at=NOW - DAY, outcome=bad)
    await book.add("too old", on_id="w7", at=NOW - DAY - HOUR, outcome=bad)
    await book.add("open", on_id="w8", at=NOW)
    problems = await repo.list_problems(USER, NOW - DAY, limit=10)
    assert set(_keys(problems)) == {
        "worked before",
        "at once",
        "other kind",
        "other user",
        "on nothing",
        "oldest",
    }
    assert problems[-1].key == "oldest"
    assert len(await repo.list_problems(USER, NOW - DAY, limit=2)) == 2


async def test_a_rhythm_is_read_from_a_things_own_successes_in_the_time_asked(book: Book) -> None:
    async def runs(thing: str | None, *hours: int, **about: Unpack[Written]) -> None:
        for hour in hours:
            run: Written = {
                "on_id": thing,
                "at": NOW - HOUR * hour,
                "outcome": done(),
                **about,
            }
            await book.add(f"{thing}:{hour}", **run)

    # Written out of order: the gaps are between moments, not rows.
    await runs("hourly", 1, 3, 2, 4)
    await runs("daily", 24, 48, 72, 96)
    # Each falls between two runs of the other.
    await runs("ten", 10, 30, 20, 40)
    await runs("fifteen", 15, 35, 25, 45)
    await runs("thrice", 1, 2, 3)
    await runs("partly too old", 1, 2, 3, 101)
    await runs("exactly", 1, 2, 3, 100)
    await runs("failing", 1, 2, 3, 4, outcome=failed(Why.LOST))
    await runs("theirs", 1, 2, 3, 4, user=OTHER)
    await runs(None, 1, 2, 3, 4)
    await runs("gone", 1, 2, 3, 4)
    await book.add("deleted", what="workflow.deleted", on_id="gone", outcome=done())
    await book.add("deleted", what="workflow.deleted", on_id="hourly", user=OTHER, outcome=done())
    await book.settle()
    gaps = {gap.on_id: gap for gap in await repo.usual_gaps(USER, NOW - HOUR * 100)}
    assert set(gaps) == {"hourly", "daily", "ten", "fifteen", "exactly"}
    assert (gaps["hourly"].usual_gap, gaps["hourly"].last_at, gaps["hourly"].times) == (
        HOUR,
        NOW - HOUR,
        4,
    )
    assert gaps["daily"].usual_gap == DAY
    assert gaps["ten"].usual_gap == gaps["fifteen"].usual_gap == HOUR * 10


async def test_nothing_about_a_todo_the_user_never_sees_is_told_to_them(
    book: Book, pg_engine: AsyncEngine
) -> None:
    ref = {"source": "day_review", "id": "own_day"}
    hidden = await todo_repository.create(
        TodoDocument.model_validate({"user_id": USER, "title": "Day review", "external_ref": ref})
    )
    seen = await todo_repository.create(TodoDocument(user_id=USER, title="Rent"))
    await _run(
        pg_engine,
        "INSERT INTO conversations (conversation_id, user_id, source, todo_id)"
        " VALUES ('its-chat', :user, 'background', :todo)",
        user=USER,
        todo=hidden.id,
    )
    await _run(pg_engine, "DELETE FROM timeline_entries")
    for thing in (hidden.id, "its-chat", seen.id, None):
        await book.add(f"failed {thing}", on_id=thing, outcome=failed(Why.LOST), cause="c")
        await book.add(f"open {thing}", on_id=thing)
    # A call its run made failed; the same call from a run they know of did too.
    for run in (hidden.id, seen.id):
        await book.add(
            f"call by {run}",
            what=Kind.TOOL_CALLED,
            on_id="GMAIL_FETCH",
            outcome=failed(Why.TIMED_OUT),
            cause=f"open {run}",
        )

    told = {f"failed {seen.id}", "failed None", f"call by {seen.id}"}
    asked = TimelineFilter(since=NOW - DAY, results=(Result.FAILED,))
    assert set(_keys(await repo.list_problems(USER, NOW - DAY, limit=9))) == told
    assert set(_keys(await repo.list_asked(USER, asked, limit=9))) == told
    caused = set(_keys(await repo.list_caused(USER, "c", limit=9)))
    assert caused == {f"failed {seen.id}", "failed None"}
    assert set(_keys(await repo.list_open(USER, limit=9))) == {f"open {seen.id}", "open None"}
    assert await repo.get_by_key(USER, f"failed {hidden.id}") is None
    chats = await conversation_repository.list_for_reading(USER, title=None, source=None, limit=9)
    assert "its-chat" not in [chat.conversation_id for chat in chats]
