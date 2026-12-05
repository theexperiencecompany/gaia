"""The conversation log on real Postgres and Redis: the port's contract, the step's scenarios, and the races only a database has."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Sequence
import contextvars
from datetime import UTC, datetime
from typing import cast
import uuid

from hypothesis import HealthCheck, given, settings, strategies as st
import pytest
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import create_conversation_head
from tests.helpers import shown_items
from tests.hypothesis_profiles import property_examples
from tests.unit.services.conversation.log_helpers import (
    EMPTY,
    asked,
    barge,
    decided,
    finished,
    fired,
    notice,
    opened,
    settled,
    started,
    stop,
    todo_woke,
    user,
    wait_met,
)
from tests.unit.services.conversation.runtime_doubles import (
    CONVERSATION,
    USER,
    FakeClock,
    InMemoryConversationLog,
    LogUnderTest,
    PausingLog,
    Runtime,
)
from tests.unit.services.conversation.test_conversation_log_contract import (
    CID,
    UID,
    ConversationLogContract,
)
from tests.unit.services.conversation.test_step_scenarios import StepScenarios

from app.constants.chat import ConversationSource
from app.db.repositories import conversations as conversations_module
from app.db.repositories.conversation_log import ConversationLogRepository
from app.db.repositories.conversation_step_claim import TakenFrom
from app.db.repositories.conversations import ConversationRepository
from app.db.unit_of_work import unit_of_work
from app.models.chat_models import ConversationSyncItem
from app.models.conversation_frame_models import EntryFrame, state_frame
from app.models.conversation_log_models import (
    CommsPhase,
    ConversationState,
    Entry,
    LoggedEntry,
    Rejected,
    Reply,
    ReplySettled,
    UserMessage,
)
from app.services.conversation.log_store import ConversationLogStore
from app.services.conversation.ports import ClaimLost, EntryRejected
from app.services.conversation.reducer import reduce
from shared.py.conversation_wire import ReplyItem, ReplyOutcome
from shared.py.ids import new_object_id


def _stored(
    engine: AsyncEngine, redis: Redis, conversation_id: str, user_id: str
) -> Callable[[FakeClock], LogUnderTest]:
    def make(clock: FakeClock) -> LogUnderTest:
        log = PausingLog(ConversationLogStore(ConversationLogRepository(), clock))

        async def lapse() -> None:
            async with engine.connect() as connection:
                key = (
                    await connection.execute(
                        text(
                            "SELECT runner_alive_key FROM conversations"
                            " WHERE conversation_id = :c AND user_id = :u"
                        ),
                        {"c": conversation_id, "u": user_id},
                    )
                ).scalar_one()
            await redis.delete(key)

        return LogUnderTest(log=log, lapse=lapse)

    return make


class TestConversationLogStore(ConversationLogContract):
    @pytest.fixture
    async def subject(self, pg_engine: AsyncEngine, redis: Redis) -> LogUnderTest:
        await create_conversation_head(pg_engine, CID, UID)
        return _stored(pg_engine, redis, CID, UID)(FakeClock())


class TestStepScenariosOnPostgres(StepScenarios):
    @pytest.fixture
    async def rt(self, pg_engine: AsyncEngine, redis: Redis) -> Runtime:
        await create_conversation_head(pg_engine, CONVERSATION, USER)
        return Runtime(make_log=_stored(pg_engine, redis, CONVERSATION, USER))


async def _scalar(engine: AsyncEngine, sql: str, **params: object) -> object:
    async with engine.connect() as connection:
        return (await connection.execute(text(sql), params)).scalar()


async def _await_lock_wait(engine: AsyncEngine) -> None:
    """Return once some other session of this database is blocked on a row lock."""
    for _ in range(200):
        waiting = await _scalar(
            engine,
            "SELECT count(*) FROM pg_stat_activity"
            " WHERE datname = current_database() AND wait_event_type = 'Lock'",
        )
        if waiting:
            return
        await asyncio.sleep(0.01)
    raise AssertionError("no session ever waited on a lock")


# ---- the concurrency the head's row lock serializes ----


async def test_two_appends_racing_on_one_head_serialize_without_losing_or_duplicating(
    log: ConversationLogStore, conversation: str, pg_engine: AsyncEngine
) -> None:
    committed = asyncio.Event()
    release = asyncio.Event()

    async def first() -> None:
        async with unit_of_work():
            await log.append(conversation, UID, user("u1"))
            committed.set()
            await release.wait()

    holder = asyncio.create_task(first())
    await committed.wait()
    second = asyncio.create_task(log.append(conversation, UID, user("u2")))
    # u2 read the head at seq 0 and its guarded UPDATE now waits on u1's open transaction.
    await _await_lock_wait(pg_engine)
    release.set()
    await holder
    appended = await second

    assert appended.logged.seq == 2
    stored = await log.read_after(conversation, UID, 0)
    assert [(logged.seq, logged.entry.id) for logged in stored] == [(1, "u1"), (2, "u2")]
    assert (await log.state(conversation, UID)).unsettled_waking == (1, 2)


async def test_many_concurrent_appends_take_consecutive_seqs_and_each_is_stored_once(
    log: ConversationLogStore, conversation: str, pg_engine: AsyncEngine
) -> None:
    ids = [f"u{n}" for n in range(12)]
    results = await asyncio.gather(*(log.append(conversation, UID, user(i)) for i in ids))

    assert sorted(result.logged.seq for result in results) == list(range(1, 13))
    stored = await log.read_after(conversation, UID, 0)
    assert sorted(logged.entry.id for logged in stored) == sorted(ids)
    assert [logged.seq for logged in stored] == list(range(1, 13))
    rows = await _scalar(
        pg_engine,
        "SELECT count(*) FROM conversation_entries WHERE conversation_id = :c",
        c=conversation,
    )
    assert rows == 12
    assert (await log.state(conversation, UID)).head == 12


async def test_the_same_id_appended_by_two_tasks_at_once_is_stored_once(
    log: ConversationLogStore, conversation: str, pg_engine: AsyncEngine
) -> None:
    results = await asyncio.gather(*(log.append(conversation, UID, user("u1")) for _ in range(4)))

    assert sorted(result.duplicate for result in results) == [False, True, True, True]
    assert {result.logged for result in results} == {results[0].logged}
    rows = await _scalar(
        pg_engine,
        "SELECT count(*) FROM conversation_entries WHERE conversation_id = :c",
        c=conversation,
    )
    assert rows == 1


async def test_two_runners_taking_one_step_at_once_leave_exactly_one_holder(
    conversation: str, pg_engine: AsyncEngine
) -> None:
    repository = ConversationLogRepository()
    holding = asyncio.Event()
    release = asyncio.Event()
    taken: list[TakenFrom | None] = []

    async def first() -> None:
        async with unit_of_work():
            taken.append(
                await repository.take_runner(
                    conversation, user_id=UID, runner_epoch=0, alive_key="first"
                )
            )
            holding.set()
            await release.wait()

    holder = asyncio.create_task(first())
    await holding.wait()
    second = asyncio.create_task(
        repository.take_runner(conversation, user_id=UID, runner_epoch=0, alive_key="second")
    )
    await _await_lock_wait(pg_engine)
    release.set()
    await holder
    taken.append(await second)

    assert taken == [TakenFrom(holder=None), None]
    head = await repository.read_log_head(conversation, user_id=UID)
    assert head is not None and (head.holder, head.runner_epoch) == (1, 1)
    key = await _scalar(
        pg_engine,
        "SELECT runner_alive_key FROM conversations WHERE conversation_id = :c",
        c=conversation,
    )
    assert key == "first"


async def test_of_many_concurrent_claimers_exactly_one_wins(
    log: ConversationLogStore, conversation: str
) -> None:
    claims = await asyncio.gather(*(log.claim(conversation, UID) for _ in range(10)))
    won = [claim for claim in claims if claim is not None]
    assert len(won) == 1
    assert (await log.hint(conversation, UID)).epoch == won[0].epoch


class _EntryThenPause(ConversationLogRepository):
    """Runs pause once, right after the next locked entry read: an amend between its fence and its write."""

    def __init__(self) -> None:
        self.pause: Callable[[], Awaitable[None]] | None = None

    async def entry_for_update(
        self, conversation_id: str, *, user_id: str, entry_id: str
    ) -> LoggedEntry | None:
        found = await super().entry_for_update(conversation_id, user_id=user_id, entry_id=entry_id)
        pause, self.pause = self.pause, None
        if pause is not None:
            await pause()
        return found


async def test_a_takeover_waits_for_the_fenced_amend_in_flight_and_a_late_one_is_refused(
    conversation: str, redis: Redis, pg_engine: AsyncEngine
) -> None:
    pausing = _EntryThenPause()
    stale = ConversationLogStore(pausing, FakeClock())
    fresh = ConversationLogStore(ConversationLogRepository(), FakeClock())
    await fresh.append(conversation, UID, user("u1"))
    old = await stale.claim(conversation, UID)
    assert old is not None
    reply = opened("o", "r1")
    await stale.append_fenced(old, reply)
    takeover: list[asyncio.Task[object]] = []

    async def take_over_while_amending() -> None:
        await redis.flushdb()
        # A fresh context: another process's claim, outside the amend's unit of work.
        claim = fresh.claim(conversation, UID)
        takeover.append(asyncio.create_task(claim, context=contextvars.Context()))
        # The new claimer's head lock waits for the amend holding the head FOR SHARE.
        await _await_lock_wait(pg_engine)

    pausing.pause = take_over_while_amending
    landed = await stale.amend(old, reply.model_copy(update={"text": "shown"}))
    new = await takeover[0]
    assert new is not None
    with pytest.raises(ClaimLost):
        await stale.amend(old, reply.model_copy(update={"text": "shown, late"}))

    [stored] = [i for i in await fresh.read_after(conversation, UID, 0) if i.entry.id == "o"]
    assert stored == landed
    assert stored.entry == reply.model_copy(update={"text": "shown", "revision": 1})


# ---- the log's behaviour on the stored head ----


async def test_a_wake_appended_after_the_step_read_nothing_keeps_it_from_releasing(
    log: ConversationLogStore, conversation: str
) -> None:
    claim = await log.claim(conversation, UID)
    assert claim is not None
    assert (await log.state(conversation, UID)).unsettled_waking == ()
    await log.append(conversation, UID, user("u1"))
    assert not await log.release_if_caught_up(claim)
    assert await log.claim(conversation, UID) is None
    assert (await log.state(conversation, UID)).unsettled_waking == (1,)


async def test_a_conversation_with_no_log_yet_is_claimed_and_released(
    log: ConversationLogStore, conversation: str, redis: Redis
) -> None:
    assert await log.state(conversation, UID) == EMPTY
    claim = await log.claim(conversation, UID)
    assert claim is not None
    assert await redis.ttl(f"conv:alive:{UID}:{conversation}:{claim.epoch}") > 0
    assert await log.release_if_caught_up(claim)
    again = await log.claim(conversation, UID)
    assert again is not None and again.epoch == claim.epoch + 1


async def _set_hint_epoch(redis: Redis, hint_key: str, epoch: int) -> None:
    await cast(Awaitable[int], redis.hset(hint_key, "epoch", str(epoch)))


async def test_a_stale_epoch_cannot_amend_and_a_released_one_cannot_beat(
    log: ConversationLogStore, conversation: str, redis: Redis
) -> None:
    await log.append(conversation, UID, user("u1"))
    old = await log.claim(conversation, UID)
    assert old is not None
    reply = opened("o", "r1")
    await log.append_fenced(old, reply)
    await redis.flushdb()
    new = await log.claim(conversation, UID)
    assert new is not None and new.epoch == old.epoch + 1
    with pytest.raises(ClaimLost):
        await log.amend(old, reply.model_copy(update={"text": "late"}))
    assert not await log.beat(old)
    await log.append_fenced(new, settled("s", ["u1"], 1))
    assert await log.release_if_caught_up(new)
    assert not await log.beat(new)
    [stored] = [item for item in await log.read_after(conversation, UID, 0) if item.entry.id == "o"]
    assert stored.entry == reply


async def test_amends_rewrite_the_one_entry_in_place(
    log: ConversationLogStore, conversation: str, pg_engine: AsyncEngine
) -> None:
    await log.append(conversation, UID, user("u1"))
    claim = await log.claim(conversation, UID)
    assert claim is not None
    reply = opened("o", "r1")
    await log.append_fenced(claim, reply)
    amended = await log.amend(claim, reply.model_copy(update={"text": "hello"}))
    await log.amend(claim, reply.model_copy(update={"text": "hello again"}))

    [stored] = await log.read_after(conversation, UID, 1)
    assert isinstance(amended.entry, Reply)
    assert (amended.seq, amended.entry.revision) == (2, 1)
    assert stored.entry == reply.model_copy(update={"text": "hello again", "revision": 2})
    row = await _scalar(
        pg_engine,
        "SELECT count(*) FROM conversation_entries WHERE conversation_id = :c AND entry_id = 'o'",
        c=conversation,
    )
    assert row == 1


async def test_a_pin_set_beside_the_step_survives_its_fill(
    log: ConversationLogStore, conversation: str
) -> None:
    await log.append(conversation, UID, user("u1"))
    claim = await log.claim(conversation, UID)
    assert claim is not None
    reply = opened("o", "r1")
    await log.append_fenced(claim, reply)
    assert await ConversationLogRepository().set_pinned(
        conversation, user_id=UID, message_id="r1", pinned=True
    )
    await log.amend(claim, reply.model_copy(update={"text": "filled"}))

    [stored] = await log.read_after(conversation, UID, 1)
    assert isinstance(stored.entry, Reply)
    assert (stored.entry.text, stored.entry.pinned, stored.entry.revision) == ("filled", True, 2)
    assert [logged.entry.id for logged in await log.pinned(conversation, UID)] == ["o"]


async def test_an_append_reduced_before_the_comms_phase_changed_does_not_undo_it(
    log: ConversationLogStore, conversation: str
) -> None:
    repository = ConversationLogRepository()
    await log.append(conversation, UID, user("u1"))
    claim = await log.claim(conversation, UID)
    assert claim is not None
    read = await repository.read_log_head(conversation, user_id=UID)
    assert read is not None
    await log.set_comms(claim, CommsPhase.THINKING)
    late = LoggedEntry(seq=2, at=datetime.now(UTC), entry=user("u2"))
    result = reduce(read.state, late)
    assert not isinstance(result, Rejected)
    assert not await repository.commit_log_entry(read, late, result.state, epoch=None)
    await log.append(conversation, UID, user("u2"))
    state = await log.state(conversation, UID)
    assert (state.head, state.comms) == (2, CommsPhase.THINKING)


async def test_a_stale_hint_epoch_never_takes_a_live_step_and_loses_no_entry(
    log: ConversationLogStore, conversation: str, redis: Redis
) -> None:
    holder = await log.claim(conversation, UID)
    assert holder is not None
    await log.append(conversation, UID, user("u1"))
    hint_key = f"conv:hint:{UID}:{conversation}"
    repository = ConversationLogRepository()
    for stale in (holder.epoch, holder.epoch - 1, holder.epoch + 5):
        await _set_hint_epoch(redis, hint_key, stale)
        assert await log.claim(conversation, UID) is None
        assert await redis.exists(f"conv:alive:{UID}:{conversation}:{stale + 1}") == (
            stale + 1 == holder.epoch
        )
        head = await repository.read_log_head(conversation, user_id=UID)
        assert head is not None and (head.runner_epoch, head.holder) == (holder.epoch, holder.epoch)
    await redis.delete(f"conv:alive:{UID}:{conversation}:{holder.epoch}")
    await _set_hint_epoch(redis, hint_key, holder.epoch - 1)
    taker = await log.claim(conversation, UID)
    assert taker is not None and (taker.epoch, taker.took_over) == (holder.epoch + 1, True)
    with pytest.raises(ClaimLost):
        await log.append_fenced(holder, opened("o"))
    assert [logged.entry.id for logged in await log.read_after(conversation, UID, 0)] == ["u1"]
    assert (await log.unsettled(conversation, UID)).state.unsettled_waking == (1,)


async def test_a_released_step_is_claimed_from_the_hint_and_was_not_taken_over(
    log: ConversationLogStore, conversation: str
) -> None:
    first = await log.claim(conversation, UID)
    assert first is not None and await log.release_if_caught_up(first)
    second = await log.claim(conversation, UID)
    assert second is not None and (second.epoch, second.took_over) == (first.epoch + 1, False)


async def test_the_unsettled_read_returns_the_current_content_of_each_entry(
    log: ConversationLogStore, conversation: str
) -> None:
    claim = await log.claim(conversation, UID)
    assert claim is not None
    await log.append(conversation, UID, user("u1"))
    reply = opened("o", "r1")
    await log.append_fenced(claim, reply)
    amended = await log.amend(claim, reply.model_copy(update={"text": "hello"}))
    unsettled = await log.unsettled(conversation, UID)
    assert [logged.entry.id for logged in unsettled.entries] == ["u1", "o"]
    assert unsettled.entries[-1] == amended


async def test_a_lost_hint_is_rebuilt_from_the_head(
    log: ConversationLogStore, conversation: str, redis: Redis
) -> None:
    await log.append(conversation, UID, user("u1"))
    claim = await log.claim(conversation, UID)
    assert claim is not None
    await log.append(conversation, UID, stop("s"))
    held = await log.hint(conversation, UID)
    await redis.flushdb()
    assert await log.hint(conversation, UID) == held
    assert (held.head, held.stop_through, held.epoch) == (2, 1, claim.epoch)


_BUILDERS: dict[str, Callable[[str, int, int], Entry]] = {
    "user": lambda entry_id, n, cause: user(entry_id),
    "stop": lambda entry_id, n, cause: stop(entry_id, cause),
    "barge": lambda entry_id, n, cause: barge(entry_id, f"r{n % 3}"),
    "fired": lambda entry_id, n, cause: fired(entry_id),
    "todo": lambda entry_id, n, cause: todo_woke(entry_id),
    "notice": lambda entry_id, n, cause: notice(entry_id),
    "start": lambda entry_id, n, cause: started(entry_id, f"t{n % 3}", max(cause, 1)),
    "ask": lambda entry_id, n, cause: asked(entry_id, f"t{n % 3}", f"ap{n % 3}"),
    "decide": lambda entry_id, n, cause: decided(entry_id, f"ap{n % 3}"),
    "finish": lambda entry_id, n, cause: finished(entry_id, f"t{n % 3}"),
    "open": lambda entry_id, n, cause: opened(entry_id, f"r{n % 3}"),
    "settle": lambda entry_id, n, cause: settled(
        entry_id, ["user1"], max(cause, 1), reply_id=f"r{n % 3}"
    ),
}


def _drawn(kind: str, number: int, cause: int) -> Entry:
    """Build a log entry from a drawn kind; the same draw is the same entry, so repeats are duplicates."""
    return _BUILDERS[kind](f"{kind}{number}", number, cause)


def _fold(entries: Sequence[LoggedEntry]) -> ConversationState:
    state = EMPTY
    for logged in entries:
        result = reduce(state, logged)
        assert not isinstance(result, Rejected), f"seq {logged.seq}: {result.reason}"
        state = result.state
    return state


@settings(
    max_examples=property_examples(40),
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
@given(
    draws=st.lists(
        st.tuples(st.sampled_from(sorted(_BUILDERS)), st.integers(1, 4), st.integers(0, 6)),
        max_size=14,
    )
)
async def test_the_stored_state_is_the_fold_of_the_stored_entries_and_matches_the_in_memory_log(
    pg_engine: AsyncEngine, draws: list[tuple[str, int, int]]
) -> None:
    conversation_id = f"c-{uuid.uuid4().hex}"
    await create_conversation_head(pg_engine, conversation_id, UID)
    clock = FakeClock()
    stored = ConversationLogStore(ConversationLogRepository(), clock)
    memory = InMemoryConversationLog(clock)
    for kind, number, cause in draws:
        entry = _drawn(kind, number, cause)
        outcomes: list[object] = []
        for subject in (stored, memory):
            try:
                appended = await subject.append(conversation_id, UID, entry)
                outcomes.append((appended.logged, appended.state, appended.effects))
            except EntryRejected as rejected:
                outcomes.append(rejected.reason)
        assert outcomes[0] == outcomes[1]
    entries = await stored.read_after(conversation_id, UID, 0)
    assert [item.seq for item in entries] == list(range(1, len(entries) + 1))
    assert await stored.state(conversation_id, UID) == _fold(entries)
    assert entries == await memory.read_after(conversation_id, UID, 0)


def _every_kind() -> list[Entry]:
    """One valid run of every kind the log appends."""
    return [
        user("u1"),
        started("w", "t1", 1),
        asked("a", "t1", "ap1"),
        decided("d", "ap1"),
        opened("o", "r1"),
        barge("b", "r1"),
        settled("s", ["u1"], 1),
        finished("f", "t1"),
        fired("wf"),
        todo_woke("tw"),
        notice("n"),
        wait_met("wm"),
        stop("st"),
    ]


async def test_every_entry_kind_reads_back_exactly_as_it_was_appended(
    log: ConversationLogStore, conversation: str
) -> None:
    appended = [(await log.append(conversation, UID, entry)).logged for entry in _every_kind()]
    assert await log.read_after(conversation, UID, 0) == appended


def _chat() -> list[Entry]:
    """Mix a chat turn, work with an approval, a notice, a workflow run and a todo run."""
    return [
        UserMessage(id="u1", text="find the acme invoice", surface=ConversationSource.WEB),
        started("w", "t1", 1),
        asked("a", "t1", "ap1"),
        decided("d", "ap1"),
        Reply(
            id="o",
            reply_id="r1",
            attempt_id="a1",
            text="found the acme invoice",
            quote_target="u1",
            follow_up_actions=("pay it",),
        ),
        ReplySettled(
            id="s",
            reply_id="r1",
            outcome=ReplyOutcome.ANSWERED,
            answers=("u1",),
            through=1,
            quote_target="u1",
        ),
        finished("f", "t1"),
        notice("n"),
        fired("wf"),
        todo_woke("tw"),
        UserMessage(id="u2", text="thanks", surface=ConversationSource.WEB, reply_to="u1"),
    ]


#: The screen _chat projects to, as (kind, id): work shows at its hand-off, the rest at their own seq.
_SCREEN = [
    ("user", "u1"),
    ("work", "work:t1"),
    ("reply", "r1"),
    ("notice", "n"),
    ("workflow_fired", "wf"),
    ("todo_woke", "tw"),
    ("user", "u2"),
]


async def _mixed_chat(engine: AsyncEngine, log: ConversationLogStore) -> tuple[str, str]:
    user_id, conversation_id = new_object_id(), f"c-{uuid.uuid4().hex}"
    await create_conversation_head(engine, conversation_id, user_id)
    for entry in _chat():
        await log.append(conversation_id, user_id, entry)
    return user_id, conversation_id


async def test_a_load_a_sync_and_recent_reads_are_the_entries_the_events_stream_sends(
    pg_engine: AsyncEngine, log: ConversationLogStore
) -> None:
    repo = ConversationRepository()
    user_id, conversation_id = await _mixed_chat(pg_engine, log)
    logged = [
        EntryFrame(seq=entry.seq, at=entry.at, entry=entry.entry)
        for entry in await log.read_after(conversation_id, user_id, 0)
    ]
    state = state_frame(await log.state(conversation_id, user_id))

    doc = await repo.get(conversation_id, user_id=user_id)
    assert doc is not None
    assert (doc.entries, doc.state, doc.has_older, doc.cursor) == (logged, state, False, None)
    assert [(item.kind, item.id) for item in shown_items(conversation_id, doc)] == _SCREEN
    [synced] = await repo.find_updated_since(
        user_id, [ConversationSyncItem(conversation_id=conversation_id, last_updated=None)]
    )
    assert (synced.entries, synced.state) == (logged, state)
    [recent] = await repo.recent_for_user(user_id, limit=1)
    assert recent.entries == logged
    assert await repo.find_owner_of_message(user_id, "r1") == conversation_id
    assert await repo.find_owner_of_message(user_id, "u1") is None
    assert await repo.has_sent_message(user_id)
    asked_again = await repo.find_user_message(user_id, conversation_id, "u2")
    assert isinstance(asked_again, UserMessage)
    assert (asked_again.id, asked_again.text) == ("u2", "thanks")
    assert await repo.find_user_message(user_id, conversation_id, "o") is None
    assert await repo.find_user_message(user_id, f"c-{uuid.uuid4().hex}", "u2") is None
    assert await repo.find_user_message(new_object_id(), conversation_id, "u2") is None
    assert await repo.get_recent_follow_up_actions(user_id, conversation_id, window=5) == ["pay it"]


async def test_a_page_reaches_back_to_the_task_and_the_reply_its_entries_complete(
    pg_engine: AsyncEngine, log: ConversationLogStore
) -> None:
    repo = ConversationRepository()
    user_id, conversation_id = await _mixed_chat(pg_engine, log)
    finished_seq, settled_seq = 7, 6

    work = await repo.read_entries_before(
        conversation_id, user_id=user_id, before_seq=finished_seq + 1, limit=1
    )
    reply = await repo.read_entries_before(
        conversation_id, user_id=user_id, before_seq=settled_seq + 1, limit=1
    )

    assert work is not None and reply is not None
    assert [logged.entry.id for logged in work.entries] == ["w", "a", "d", "o", "s", "f"]
    assert (work.has_older, work.cursor) == (True, 2)
    assert [logged.entry.id for logged in reply.entries] == ["o", "s"]
    assert (reply.has_older, reply.cursor) == (True, 5)


async def test_a_failed_reply_names_why_and_an_open_one_shows_once_it_has_words(
    pg_engine: AsyncEngine, log: ConversationLogStore
) -> None:
    repo = ConversationRepository()
    user_id, conversation_id = new_object_id(), f"c-{uuid.uuid4().hex}"
    await create_conversation_head(pg_engine, conversation_id, user_id)
    for entry in (
        user("u1"),
        opened("o1", "r1"),
        settled("s1", ["u1"], 1, reply_id="r1", outcome=ReplyOutcome.FAILED),
        user("u2"),
        opened("o2", "r2"),
    ):
        await log.append(conversation_id, user_id, entry)

    doc = await repo.get(conversation_id, user_id=user_id)
    assert doc is not None
    items = shown_items(conversation_id, doc)
    assert [item.id for item in items] == ["u1", "r1", "u2"]
    assert [
        (item.id, item.outcome, item.failure) for item in items if isinstance(item, ReplyItem)
    ] == [("r1", ReplyOutcome.FAILED, "server_restart")]


async def test_a_search_hit_is_the_item_its_chat_shows_for_messages_replies_and_notices_only(
    pg_engine: AsyncEngine, log: ConversationLogStore
) -> None:
    repo = ConversationRepository()
    user_id, conversation_id = await _mixed_chat(pg_engine, log)
    doc = await repo.get(conversation_id, user_id=user_id)
    assert doc is not None
    screen = {item.id: item for item in shown_items(conversation_id, doc)}

    found = await repo.search(user_id, pattern="acme")
    assert [(hit.conversation_id, hit.item) for hit in found.messages] == [
        (conversation_id, screen["u1"]),
        (conversation_id, screen["r1"]),
    ]
    delivered = await repo.search(user_id, pattern="deliver")
    assert [hit.item for hit in delivered.messages] == [screen["n"]]
    assert (await repo.search(user_id, pattern="Watch the Acme")).messages == []


async def test_the_newest_page_is_the_newest_entries_when_none_completes_an_older_one(
    pg_engine: AsyncEngine, log: ConversationLogStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(conversations_module, "CONVERSATION_READ_LIMIT", 2)
    repo = ConversationRepository()
    user_id, conversation_id = await _mixed_chat(pg_engine, log)

    doc = await repo.get(conversation_id, user_id=user_id)
    assert doc is not None
    assert [logged.entry.id for logged in doc.entries] == ["tw", "u2"]
    assert (doc.has_older, doc.cursor) == (True, 10)


async def test_a_chat_shows_it_awaits_approval_exactly_while_its_work_waits_on_the_user(
    pg_engine: AsyncEngine, log: ConversationLogStore
) -> None:
    repo = ConversationRepository()
    user_id, background, web = new_object_id(), "c-background", "c-web"
    for conversation_id in (background, web):
        await create_conversation_head(pg_engine, conversation_id, user_id)
        await log.append(conversation_id, user_id, user("u1"))
        await log.append(conversation_id, user_id, started("w", "t1", 1))
    async with pg_engine.begin() as connection:
        await connection.execute(
            text("UPDATE conversations SET source = :s WHERE conversation_id = :c"),
            {"s": ConversationSource.BACKGROUND.value, "c": background},
        )

    async def shown() -> tuple[dict[str, bool], dict[str, bool]]:
        listed = await repo.list_active_summaries(user_id, skip=0, limit=10)
        synced = await repo.find_updated_since(
            user_id,
            [ConversationSyncItem(conversation_id=c, last_updated=None) for c in (background, web)],
        )
        return (
            {row.conversation_id: row.awaiting_approval for row in listed},
            {doc.conversation_id: doc.awaiting_approval for doc in synced},
        )

    assert await shown() == ({web: False}, {background: False, web: False})
    for conversation_id in (background, web):
        await log.append(conversation_id, user_id, asked("a", "t1", "ap1"))
    assert await shown() == ({background: True, web: True}, {background: True, web: True})
    for conversation_id in (background, web):
        await log.append(conversation_id, user_id, decided("d", "ap1"))
    assert await shown() == ({web: False}, {background: False, web: False})
