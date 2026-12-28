"""Each part of ConversationLogStore on real Postgres and Redis: appends, amends, the step's claim, the hint and the reads."""

from __future__ import annotations

from collections.abc import Sequence
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import CheckConstraint, text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.unit.services.conversation.log_helpers import (
    EMPTY,
    asked,
    barge,
    logged,
    notice,
    opened,
    settled,
    started,
    stop,
    todo_woke,
    user,
)
from tests.unit.services.conversation.runtime_doubles import FakeClock
from tests.unit.services.conversation.test_conversation_log_contract import UID

from app.constants.chat import CONVERSATION_APPEND_JITTER_SECONDS, ConversationSource
from app.constants.conversation import (
    HINT_KEY_PREFIX,
    HINT_TTL_SECONDS,
    RUNNER_ALIVE_KEY_PREFIX,
    RUNNER_ALIVE_TTL_SECONDS,
    HintField,
)
from app.constants.log_tags import LogTag
from app.db.redis import AsyncRedisCommands
from app.db.repositories.conversation_log import ConversationLogRepository
from app.db.repositories.conversation_log_append import LogHead
from app.db.repositories.conversation_step_claim import TakenFrom
from app.db.tables import metadata
from app.models.chat_models import ReactionBy
from app.models.conversation_log_models import (
    ConversationState,
    Entry,
    KickStep,
    LoggedEntry,
    PreemptHint,
    Reaction,
    RejectReason,
    Reply,
    StepClaim,
    UserMessage,
)
from app.services.conversation import log_store_append, log_store_hint
from app.services.conversation.log_store import ConversationLogStore
from app.services.conversation.log_store_base import not_found
from app.services.conversation.log_store_claim import alive_key
from app.services.conversation.log_store_hint import hint_key, publish_hint, raise_hint
from app.services.conversation.ports import ClaimLost, EntryRejected
from app.utils.errors import (
    ConversationEntryNotFoundError,
    ConversationNotFoundError,
    ConversationStoreError,
)
from shared.py.conversation_wire import ReplyOutcome
from shared.py.ids import new_object_id

_THUMBS = Reaction(emoji="👍", by=ReactionBy.JEV)
_KIND_CHECK = next(
    f"CONSTRAINT conversation_entries_kind_check CHECK ({constraint.sqltext})"
    for constraint in metadata.tables["conversation_entries"].constraints
    if isinstance(constraint, CheckConstraint)
    and constraint.name == "conversation_entries_kind_check"
)
_COMPLETE: dict[str, str] = {HintField.HEAD: "7", HintField.STOP: "3", HintField.EPOCH: "2"}


class LosingRepository(ConversationLogRepository):
    """The real repository, whose first lose_first commits lose their conditional write."""

    def __init__(self, lose_first: int) -> None:
        self.lose_first = lose_first
        self.commits = 0

    async def commit_log_entry(
        self,
        head: LogHead,
        logged: LoggedEntry,
        state: ConversationState,
        *,
        epoch: int | None,
        unread: bool = False,
    ) -> bool:
        self.commits += 1
        if self.commits <= self.lose_first:
            return False
        return await super().commit_log_entry(head, logged, state, epoch=epoch, unread=unread)


class CountingRepository(ConversationLogRepository):
    """The real repository, counting its head reads, takes and log reads."""

    def __init__(self) -> None:
        self.head_reads = 0
        self.takes: list[int] = []
        self.log_reads: list[int] = []

    async def read_log_head(
        self, conversation_id: str, *, user_id: str, entry_id: str | None = None
    ) -> LogHead | None:
        self.head_reads += 1
        return await super().read_log_head(conversation_id, user_id=user_id, entry_id=entry_id)

    async def take_runner(
        self, conversation_id: str, *, user_id: str, runner_epoch: int
    ) -> TakenFrom | None:
        self.takes.append(runner_epoch)
        return await super().take_runner(
            conversation_id, user_id=user_id, runner_epoch=runner_epoch
        )

    async def read_log(
        self,
        conversation_id: str,
        *,
        user_id: str,
        after_seq: int = 0,
        through_seq: int | None = None,
        ids: Sequence[str] | None = None,
        reply_ids: Sequence[str] | None = None,
    ) -> list[LoggedEntry] | None:
        entries = await super().read_log(
            conversation_id,
            user_id=user_id,
            after_seq=after_seq,
            through_seq=through_seq,
            ids=ids,
            reply_ids=reply_ids,
        )
        self.log_reads.append(len(entries or []))
        return entries


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def repository(pg_engine: AsyncEngine) -> CountingRepository:
    return CountingRepository()


@pytest.fixture
def store(repository: CountingRepository, clock: FakeClock) -> ConversationLogStore:
    return ConversationLogStore(repository, clock)


async def _scalar(engine: AsyncEngine, sql: str, **params: object) -> object:
    async with engine.connect() as connection:
        return (await connection.execute(text(sql), params)).scalar()


async def _execute(engine: AsyncEngine, sql: str, **params: object) -> None:
    async with engine.begin() as connection:
        await connection.execute(text(sql), params)


async def _unread(engine: AsyncEngine, conversation: str) -> bool:
    stored = await _scalar(
        engine, "SELECT is_unread FROM conversations WHERE conversation_id = :c", c=conversation
    )
    return stored is True


async def _claimed(log: ConversationLogStore, conversation: str) -> StepClaim:
    claim = await log.claim(conversation, UID)
    assert claim is not None
    return claim


async def _stored(log: ConversationLogStore, conversation: str, entry_id: str) -> LoggedEntry:
    return next(e for e in await log.read_after(conversation, UID, 0) if e.entry.id == entry_id)


# ---- appends ----


async def test_an_entry_is_stored_at_the_next_seq_stamped_with_the_clock(
    store: ConversationLogStore, clock: FakeClock, conversation: str, redis: AsyncRedisCommands
) -> None:
    first = await store.append(conversation, UID, user("m1"))
    clock.advance(5)

    second = await store.append(conversation, UID, user("m2"))

    assert (first.logged.seq, second.logged.seq) == (1, 2)
    assert (second.logged.at, second.logged.entry) == (clock(), user("m2"))
    assert (first.previous, second.previous, second.duplicate) == (EMPTY, first.state, False)
    assert KickStep() in second.effects
    assert (await store.read_after(conversation, UID, 1))[0].at == clock()
    assert (await redis.hgetall(hint_key(conversation, UID)))[HintField.HEAD] == "2"


async def test_an_entry_the_timeline_records_is_told_with_its_chat_owner_and_app(
    store: ConversationLogStore, conversation: str
) -> None:
    told = AsyncMock()
    with patch("app.services.conversation.log_store_append.record_logged", told):
        appended = await store.append(conversation, UID, user("m1"))
        await store.append(conversation, UID, user("m1"))
    told.assert_awaited_once_with(conversation, UID, ConversationSource.WEB, appended.logged)


async def test_a_write_alongside_an_append_runs_once_the_entry_commits_and_not_for_its_duplicate(
    store: ConversationLogStore, conversation: str
) -> None:
    ran: list[str] = []

    async def alongside() -> None:
        ran.append("ran")

    await store.append(conversation, UID, user("m1"), alongside=alongside)
    await store.append(conversation, UID, user("m1"), alongside=alongside)

    assert ran == ["ran"]


async def test_each_approval_request_is_stored_under_the_next_number_the_user_sees(
    store: ConversationLogStore, conversation: str
) -> None:
    await store.append(conversation, UID, user("u1"))
    await store.append(conversation, UID, started("w", "t1", 1))

    first = await store.append(conversation, UID, asked("a1", "t1", "ap1"))
    second = await store.append(conversation, UID, asked("a2", "t1", "ap2"))

    assert (first.logged.entry, second.logged.entry) == (
        asked("a1", "t1", "ap1").model_copy(update={"number": 1}),
        asked("a2", "t1", "ap2").model_copy(update={"number": 2}),
    )


async def test_appending_to_a_conversation_the_user_lacks_raises_and_writes_nothing(
    store: ConversationLogStore, conversation: str, pg_engine: AsyncEngine
) -> None:
    with pytest.raises(ConversationNotFoundError) as raised:
        await store.append(conversation, new_object_id(), user("m1"))

    assert raised.value.message == f"conversation {conversation} does not exist for this user"
    assert raised.value.meta == {"conversation_id": conversation}
    assert await _scalar(pg_engine, "SELECT count(*) FROM conversation_entries") == 0


async def test_a_commit_that_lost_its_write_is_retried_on_a_fresh_head(
    clock: FakeClock, log: ConversationLogStore, conversation: str
) -> None:
    repository = LosingRepository(lose_first=2)

    appended = await ConversationLogStore(repository, clock).append(conversation, UID, user("m1"))

    assert (repository.commits, appended.logged.seq) == (3, 1)
    assert [e.entry.id for e in await log.read_after(conversation, UID, 0)] == ["m1"]


async def test_a_lost_write_is_retried_after_only_a_few_milliseconds_of_jitter(
    clock: FakeClock, conversation: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    repository = LosingRepository(lose_first=8)
    waits: list[float] = []

    async def waited(seconds: float) -> None:
        waits.append(seconds)

    monkeypatch.setattr("app.services.conversation.log_store_append.asyncio.sleep", waited)

    await ConversationLogStore(repository, clock).append(conversation, UID, user("m1"))

    assert len(waits) == 8
    assert all(0 <= wait <= CONVERSATION_APPEND_JITTER_SECONDS for wait in waits)


async def test_an_append_that_loses_every_write_fails_loud_and_commits_nothing(
    clock: FakeClock,
    log: ConversationLogStore,
    conversation: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(log_store_append, "CONVERSATION_APPEND_MAX_ATTEMPTS", 2)
    repository = LosingRepository(lose_first=99)

    with pytest.raises(ConversationStoreError) as raised:
        await ConversationLogStore(repository, clock).append(conversation, UID, user("m1"))

    assert repository.commits == 2
    assert raised.value.message == (
        f"append to conversation {conversation} lost every conditional write"
    )
    assert raised.value.why == "the head moved under each of 2 attempts"
    assert raised.value.meta == {"conversation_id": conversation}
    assert await log.read_after(conversation, UID, 0) == []


async def test_a_commit_fenced_on_a_claim_taken_over_since_the_head_read_never_lands(
    clock: FakeClock, log: ConversationLogStore, conversation: str, redis: AsyncRedisCommands
) -> None:
    claim = await _claimed(log, conversation)

    class TakenOverMidCommit(ConversationLogRepository):
        async def commit_log_entry(
            self,
            head: LogHead,
            logged: LoggedEntry,
            state: ConversationState,
            *,
            epoch: int | None,
            unread: bool = False,
        ) -> bool:
            await redis.delete(alive_key(conversation, UID, 1))
            assert await log.claim(conversation, UID) is not None
            return await super().commit_log_entry(head, logged, state, epoch=epoch, unread=unread)

    with pytest.raises(ClaimLost):
        await ConversationLogStore(TakenOverMidCommit(), clock).append_fenced(claim, notice("n1"))
    assert await log.read_after(conversation, UID, 0) == []


async def test_a_duplicate_reads_its_one_stored_entry_not_the_log(
    store: ConversationLogStore, repository: CountingRepository, conversation: str
) -> None:
    for number in range(6):
        await store.append(conversation, UID, user(f"u{number}"))

    again = await store.append(conversation, UID, user("u3"))

    assert (again.duplicate, again.logged.seq, again.logged.entry.id) == (True, 4, "u3")
    assert repository.log_reads == [1]


async def test_a_duplicate_whose_stored_row_this_build_cannot_read_fails_loud(
    store: ConversationLogStore, conversation: str, pg_engine: AsyncEngine
) -> None:
    # A newer build's row after a rollback: its migration admitted a kind this build has no model for.
    async with pg_engine.begin() as connection:
        await connection.execute(
            text("ALTER TABLE conversation_entries DROP CONSTRAINT conversation_entries_kind_check")
        )
        await connection.execute(
            text(
                "INSERT INTO conversation_entries (id, conversation_id, user_id, seq, entry_id, at, kind)"
                " VALUES (:id, :c, :u, 1, 'legacy', now(), 'legacy_message')"
            ),
            {"id": new_object_id(), "c": conversation, "u": UID},
        )
        await connection.execute(
            text(f"ALTER TABLE conversation_entries ADD {_KIND_CHECK} NOT VALID")
        )
    await _execute(
        pg_engine,
        "UPDATE conversations SET log_head = 1 WHERE conversation_id = :c",
        c=conversation,
    )

    with pytest.raises(ConversationStoreError) as raised:
        await store.append(conversation, UID, user("legacy"))

    assert raised.value.message == "a stored conversation entry is not a log entry this build reads"
    assert raised.value.meta == {"seq": "1", "kind": "legacy_message"}


async def test_a_head_that_never_stored_a_log_head_starts_its_log_at_one(
    store: ConversationLogStore, conversation: str, pg_engine: AsyncEngine
) -> None:
    assert (
        await _scalar(
            pg_engine,
            "SELECT log_head IS NULL FROM conversations WHERE conversation_id = :c",
            c=conversation,
        )
        is True
    )

    assert (await store.append(conversation, UID, user("m1"))).logged.seq == 1
    assert (await store.append(conversation, UID, user("m2"))).logged.seq == 2
    assert (
        await _scalar(
            pg_engine,
            "SELECT log_head FROM conversations WHERE conversation_id = :c",
            c=conversation,
        )
        == 2
    )


async def test_a_notice_marks_the_conversation_unread(
    store: ConversationLogStore, conversation: str, pg_engine: AsyncEngine
) -> None:
    await store.append(conversation, UID, notice("n1"))

    assert await _unread(pg_engine, conversation)


async def _read(engine: AsyncEngine, conversation: str) -> None:
    await _execute(
        engine,
        "UPDATE conversations SET is_unread = false WHERE conversation_id = :c",
        c=conversation,
    )


@pytest.fixture
def rung(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    """Record the rings an append schedules, in place of the job queue."""
    ring = AsyncMock()
    monkeypatch.setattr(log_store_append, "ring_for_reply", ring)
    return ring


PHONE = ConversationSource.MOBILE


@pytest.mark.parametrize(
    ("reply", "answers_phone"),
    [
        pytest.param((user("m1"), ReplyOutcome.ANSWERED), None, id="asked-on-the-web"),
        pytest.param((user("m1"), ReplyOutcome.FAILED), None, id="asked-on-the-web-and-failed"),
        pytest.param((todo_woke("t1"), ReplyOutcome.ANSWERED), None, id="a-todos-wake"),
        pytest.param((notice("m1"), ReplyOutcome.ANSWERED), False, id="news-nobody-asked-for"),
        pytest.param((notice("m1"), ReplyOutcome.FAILED), None, id="failed-news-nobody-asked-for"),
        pytest.param((user("m1", surface=PHONE), ReplyOutcome.ANSWERED), True, id="asked-by-phone"),
        pytest.param((user("m1", surface=PHONE), ReplyOutcome.FAILED), True, id="phone-and-failed"),
        pytest.param(
            (user("m1", surface=PHONE), ReplyOutcome.STOPPED), None, id="phone-and-stopped"
        ),
    ],
)
async def test_a_reply_is_unread_and_rings_when_nobody_may_be_there_to_see_it(
    store: ConversationLogStore,
    conversation: str,
    pg_engine: AsyncEngine,
    rung: AsyncMock,
    reply: tuple[Entry, ReplyOutcome],
    answers_phone: bool | None,
) -> None:
    asked_first, outcome = reply
    # The earlier message is the user's too, so only the answered entries may decide.
    for entry in (user("m0"), asked_first, opened("o1")):
        await store.append(conversation, UID, entry)
    await _read(pg_engine, conversation)
    end = settled("s1", [asked_first.id], through=2, outcome=outcome)

    await store.append(conversation, UID, end)
    # A producer's retry stores nothing, so it rings nothing.
    await store.append(conversation, UID, end)

    assert await _unread(pg_engine, conversation) is (answers_phone is not None)
    if answers_phone is None:
        rung.assert_not_awaited()
    else:
        rung.assert_awaited_once_with(conversation, UID, end, answers_phone=answers_phone)


@pytest.mark.parametrize(
    ("source", "unread"),
    [
        (ConversationSource.WEB, True),
        (ConversationSource.MOBILE, True),
        (ConversationSource.TELEGRAM, False),
        (ConversationSource.BACKGROUND, False),
    ],
)
async def test_an_approval_marks_a_chat_of_the_apps_own_unread(
    store: ConversationLogStore,
    conversation: str,
    pg_engine: AsyncEngine,
    rung: AsyncMock,
    source: ConversationSource,
    unread: bool,
) -> None:
    await _execute(
        pg_engine,
        "UPDATE conversations SET source = :s WHERE conversation_id = :c",
        s=source.value,
        c=conversation,
    )
    for entry in (user("m1"), started("w1", "t1", 1)):
        await store.append(conversation, UID, entry)

    await store.append(conversation, UID, asked("a1", "t1", "ap1"))

    assert await _unread(pg_engine, conversation) is unread
    # Its own message rings the phone, once the approval is still waiting.
    rung.assert_not_awaited()


# ---- the head read and the reads ----


def test_not_found_names_the_conversation() -> None:
    error = not_found("c-7")

    assert error.message == "conversation c-7 does not exist for this user"
    assert error.meta == {"conversation_id": "c-7"}


async def test_every_read_of_a_conversation_the_user_lacks_is_not_found(
    store: ConversationLogStore, conversation: str
) -> None:
    with pytest.raises(ConversationNotFoundError, match="c-missing"):
        await store.read_after("c-missing", UID, 0)
    with pytest.raises(ConversationNotFoundError, match=conversation):
        await store.state(conversation, new_object_id())
    with pytest.raises(ConversationNotFoundError, match="c-missing"):
        await store.unsettled("c-missing", UID)
    with pytest.raises(ConversationNotFoundError, match="c-missing"):
        await store.pinned("c-missing", UID)
    with pytest.raises(ConversationNotFoundError, match="c-missing"):
        await store.read_screen("c-missing", UID, after=None, limit=1)


# ---- the step's claim ----


def test_the_alive_key_names_the_user_conversation_and_epoch() -> None:
    assert alive_key("c-1", "u-1", 4) == f"{RUNNER_ALIVE_KEY_PREFIX}u-1:c-1:4"


async def test_a_fresh_conversation_is_claimed_at_epoch_one_with_a_live_key_and_a_hinted_epoch(
    store: ConversationLogStore,
    conversation: str,
    redis: AsyncRedisCommands,
    pg_engine: AsyncEngine,
) -> None:
    claim = await store.claim(conversation, UID)

    assert claim == StepClaim(conversation_id=conversation, user_id=UID, epoch=1, took_over=False)
    key = alive_key(conversation, UID, 1)
    assert await redis.get(key) == "1"
    assert RUNNER_ALIVE_TTL_SECONDS - 2 < await redis.ttl(key) <= RUNNER_ALIVE_TTL_SECONDS
    assert await redis.hgetall(hint_key(conversation, UID)) == {HintField.EPOCH: "1"}
    assert (
        await _scalar(
            pg_engine,
            "SELECT runner_held_epoch FROM conversations WHERE conversation_id = :c",
            c=conversation,
        )
        == 1
    )


async def test_a_live_holder_refuses_a_claim_even_with_no_hint(
    store: ConversationLogStore, conversation: str, redis: AsyncRedisCommands
) -> None:
    await _claimed(store, conversation)
    await redis.delete(hint_key(conversation, UID))

    assert await store.claim(conversation, UID) is None


async def test_a_released_step_is_claimed_from_the_hint_with_no_head_read(
    store: ConversationLogStore, repository: CountingRepository, conversation: str
) -> None:
    first = await _claimed(store, conversation)
    assert await store.release_if_caught_up(first)
    repository.head_reads = 0

    claim = await _claimed(store, conversation)

    assert (claim.epoch, claim.took_over) == (2, False)
    assert repository.head_reads == 0
    assert repository.takes[-1] == 1


async def test_a_stale_hinted_epoch_misses_drops_its_key_and_claims_from_the_head(
    store: ConversationLogStore,
    repository: CountingRepository,
    conversation: str,
    redis: AsyncRedisCommands,
) -> None:
    await redis.hset(hint_key(conversation, UID), mapping={HintField.EPOCH: "3"})

    claim = await _claimed(store, conversation)

    assert claim.epoch == 1
    assert repository.takes == [3, 0]
    assert not await redis.exists(alive_key(conversation, UID, 4))
    assert await redis.exists(alive_key(conversation, UID, 1))


async def test_a_hinted_epoch_whose_key_lives_is_confirmed_on_the_head(
    store: ConversationLogStore,
    repository: CountingRepository,
    conversation: str,
    redis: AsyncRedisCommands,
) -> None:
    await redis.hset(hint_key(conversation, UID), mapping={HintField.EPOCH: "0"})
    await redis.set(alive_key(conversation, UID, 0), "0")

    claim = await _claimed(store, conversation)

    assert (claim.epoch, repository.head_reads) == (1, 1)


async def test_a_claimer_beaten_to_the_epochs_key_gets_nothing(
    store: ConversationLogStore,
    conversation: str,
    redis: AsyncRedisCommands,
    pg_engine: AsyncEngine,
) -> None:
    await redis.set(alive_key(conversation, UID, 1), "other")

    assert await store.claim(conversation, UID) is None
    assert (
        await _scalar(
            pg_engine,
            "SELECT runner_held_epoch FROM conversations WHERE conversation_id = :c",
            c=conversation,
        )
        is None
    )
    assert await redis.get(alive_key(conversation, UID, 1)) == "other"


async def test_a_head_with_no_holder_consults_no_holders_key(
    store: ConversationLogStore, conversation: str, redis: AsyncRedisCommands
) -> None:
    await redis.set(f"{RUNNER_ALIVE_KEY_PREFIX}{UID}:{conversation}:None", "stray")

    assert (await _claimed(store, conversation)).epoch == 1


async def test_claiming_a_conversation_the_user_lacks_is_not_found(
    store: ConversationLogStore,
) -> None:
    with pytest.raises(ConversationNotFoundError):
        await store.claim("c-missing", UID)


async def test_releasing_with_nothing_unsettled_drops_the_live_key(
    store: ConversationLogStore, conversation: str, redis: AsyncRedisCommands
) -> None:
    claim = await _claimed(store, conversation)

    assert await store.release_if_caught_up(claim) is True
    assert not await redis.exists(alive_key(conversation, UID, 1))


async def test_a_waking_entry_unsettled_keeps_the_claim_and_its_key(
    store: ConversationLogStore, conversation: str, redis: AsyncRedisCommands
) -> None:
    claim = await _claimed(store, conversation)
    await store.append(conversation, UID, user("m1"))

    assert await store.release_if_caught_up(claim) is False
    assert await redis.exists(alive_key(conversation, UID, 1))


async def test_releasing_a_lost_claim_raises(
    store: ConversationLogStore, conversation: str, redis: AsyncRedisCommands
) -> None:
    claim = await _claimed(store, conversation)
    await redis.delete(alive_key(conversation, UID, 1))
    await _claimed(store, conversation)

    with pytest.raises(ClaimLost):
        await store.release_if_caught_up(claim)
    assert await redis.exists(alive_key(conversation, UID, 2))


async def test_a_beat_renews_a_live_key_and_fails_once_it_lapsed(
    store: ConversationLogStore, conversation: str, redis: AsyncRedisCommands
) -> None:
    claim = await _claimed(store, conversation)
    key = alive_key(conversation, UID, 1)
    await redis.expire(key, 3)

    assert await store.beat(claim) is True
    assert await redis.ttl(key) > RUNNER_ALIVE_TTL_SECONDS - 2

    await redis.delete(key)
    assert await store.beat(claim) is False


# ---- the preempt hint ----


def test_the_hint_key_is_the_users_conversation_under_the_hint_prefix() -> None:
    assert hint_key("c-1", "u-1") == f"{HINT_KEY_PREFIX}u-1:c-1"


async def test_a_complete_hint_is_read_from_redis_without_the_head(
    store: ConversationLogStore, repository: CountingRepository, redis: AsyncRedisCommands
) -> None:
    await redis.hset(hint_key("c-missing", UID), mapping=_COMPLETE)

    assert await store.hint("c-missing", UID) == PreemptHint(head=7, stop_through=3, epoch=2)
    assert repository.head_reads == 0


@pytest.mark.parametrize("missing", [HintField.HEAD, HintField.STOP, HintField.EPOCH])
async def test_a_hint_missing_any_required_field_is_rebuilt_from_the_head(
    store: ConversationLogStore, conversation: str, redis: AsyncRedisCommands, missing: HintField
) -> None:
    await store.append(conversation, UID, user("m1"))
    await _claimed(store, conversation)
    await store.append(conversation, UID, user("m2"))
    stopped = (await store.append(conversation, UID, stop("s1", covers_through=1))).state
    partial = {field: value for field, value in _COMPLETE.items() if field != missing}
    await redis.delete(hint_key(conversation, UID))
    await redis.hset(hint_key(conversation, UID), mapping=partial)

    assert stopped.stopped_through == 1
    assert await store.hint(conversation, UID) == PreemptHint(head=3, stop_through=1, epoch=1)


@pytest.mark.parametrize(
    ("barge_field", "open_field", "expected"),
    [("r1", "r1", "r1"), ("r1", "r2", None), ("r1", "", None), ("", "", None)],
)
async def test_the_barge_reply_is_named_only_while_that_reply_is_open(
    store: ConversationLogStore,
    conversation: str,
    redis: AsyncRedisCommands,
    barge_field: str,
    open_field: str,
    expected: str | None,
) -> None:
    await redis.hset(
        hint_key(conversation, UID),
        mapping={**_COMPLETE, HintField.BARGE: barge_field, HintField.OPEN: open_field},
    )

    assert (await store.hint(conversation, UID)).barge_reply_id == expected


async def test_a_hint_read_of_a_conversation_the_user_lacks_is_not_found(
    store: ConversationLogStore,
) -> None:
    with pytest.raises(ConversationNotFoundError):
        await store.hint("c-missing", UID)


async def test_publishing_raises_head_stop_and_open_and_sets_the_ttl(
    store: ConversationLogStore, conversation: str, redis: AsyncRedisCommands
) -> None:
    await store.append(conversation, UID, user("m1"))
    state = (await store.append(conversation, UID, opened("o1", "r9"))).state
    await redis.delete(hint_key(conversation, UID))

    await publish_hint(conversation, UID, logged(2, opened("o1", "r9")), state)

    assert await redis.hgetall(hint_key(conversation, UID)) == {
        HintField.HEAD: "2",
        HintField.STOP: str(state.stopped_through),
        HintField.OPEN: "r9",
    }
    assert HINT_TTL_SECONDS - 5 < await redis.ttl(hint_key(conversation, UID)) <= HINT_TTL_SECONDS


async def test_publishing_with_no_open_reply_writes_an_empty_open(
    store: ConversationLogStore, conversation: str, redis: AsyncRedisCommands
) -> None:
    state = (await store.append(conversation, UID, user("m1"))).state
    await redis.delete(hint_key(conversation, UID))

    await publish_hint(conversation, UID, logged(1, user("m1")), state)

    assert (await redis.hgetall(hint_key(conversation, UID)))[HintField.OPEN] == ""


async def test_publishing_a_barge_in_names_the_reply_it_barges(
    store: ConversationLogStore, conversation: str, redis: AsyncRedisCommands
) -> None:
    state = (await store.append(conversation, UID, user("m1"))).state

    await publish_hint(conversation, UID, logged(5, barge("b1", "r4")), state)

    assert (await redis.hgetall(hint_key(conversation, UID)))[HintField.BARGE] == "r4"


class RecordedErrors:
    """Stands in for the wide-event logger, keeping each error line and its fields."""

    def __init__(self) -> None:
        self.lines: list[tuple[str, dict[str, object]]] = []

    def error(self, message: str, **fields: object) -> None:
        self.lines.append((message, fields))


async def test_a_hint_whose_write_fails_is_dropped_for_readers_to_rebuild_and_logged(
    store: ConversationLogStore,
    conversation: str,
    redis: AsyncRedisCommands,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state = (await store.append(conversation, UID, user("m1"))).state
    # A string where the hash belongs makes the script's HGET fail with WRONGTYPE.
    await redis.set(hint_key(conversation, UID), "not a hash")
    errors = RecordedErrors()
    monkeypatch.setattr(log_store_hint, "log", errors)

    await publish_hint(conversation, UID, logged(2, user("m2")), state)

    assert not await redis.exists(hint_key(conversation, UID))
    [(message, fields)] = errors.lines
    assert message == f"{LogTag.STORAGE} Could not raise a conversation's preempt hint; dropping it"
    assert fields.pop("error_type") == "ResponseError"
    assert "WRONGTYPE" in str(fields.pop("error"))
    assert fields == {"conversation_id": conversation, "seq": 2}


@pytest.mark.parametrize(("value", "raised"), [(4, False), (5, False), (6, True)])
async def test_the_hint_is_raised_only_past_the_value_it_holds(
    conversation: str, redis: AsyncRedisCommands, value: int, raised: bool
) -> None:
    key = hint_key(conversation, UID)
    await redis.hset(key, mapping={HintField.HEAD: "5", HintField.STOP: "1"})

    await raise_hint(conversation, UID, HintField.HEAD, value, {HintField.STOP: 9})

    expected = (
        {HintField.HEAD: str(value), HintField.STOP: "9"}
        if raised
        else {HintField.HEAD: "5", HintField.STOP: "1"}
    )
    assert await redis.hgetall(key) == expected
    assert (await redis.ttl(key) > 0) is raised


async def test_raising_one_guard_leaves_the_others_it_was_not_given(
    conversation: str, redis: AsyncRedisCommands
) -> None:
    key = hint_key(conversation, UID)
    await redis.hset(key, mapping={HintField.HEAD: "5"})

    await raise_hint(conversation, UID, HintField.EPOCH, 3, {})

    assert await redis.hgetall(key) == {HintField.HEAD: "5", HintField.EPOCH: "3"}


# ---- amends ----


async def test_pinned_reads_only_the_messages_and_replies_the_user_pinned(
    store: ConversationLogStore, conversation: str
) -> None:
    claim = await _claimed(store, conversation)
    await store.append_fenced(claim, opened("o1"))
    await store.append(conversation, UID, user("u1"))
    await store.append(conversation, UID, user("u2"))
    repository = ConversationLogRepository()
    await repository.set_pinned(conversation, user_id=UID, message_id="r1", pinned=True)
    await repository.set_pinned(conversation, user_id=UID, message_id="u2", pinned=True)

    assert [item.entry.id for item in await store.pinned(conversation, UID)] == ["o1", "u2"]


async def test_a_fill_that_takes_back_shown_text_is_refused(
    store: ConversationLogStore, conversation: str
) -> None:
    claim = await _claimed(store, conversation)
    await store.append_fenced(claim, opened("o1"))
    await store.amend(claim, opened("o1").model_copy(update={"text": "Hello"}))

    with pytest.raises(EntryRejected) as raised:
        await store.amend(claim, opened("o1").model_copy(update={"text": "Help"}))

    assert raised.value.reason is RejectReason.SHOWN_TEXT_TAKEN_BACK
    kept = (await _stored(store, conversation, "o1")).entry
    assert isinstance(kept, Reply) and kept.text == "Hello"


@pytest.mark.parametrize(
    "stored",
    [
        pytest.param(None, id="no-such-entry"),
        pytest.param(notice("o1"), id="an-entry-of-another-kind"),
        pytest.param(user("o1"), id="a-message-where-a-reply-was-asked-for"),
    ],
)
async def test_a_fill_of_no_stored_reply_with_that_id_is_not_found(
    store: ConversationLogStore, conversation: str, stored: Entry | None
) -> None:
    claim = await _claimed(store, conversation)
    if stored is not None:
        await store.append_fenced(claim, stored)

    with pytest.raises(ConversationEntryNotFoundError) as raised:
        await store.amend(claim, opened("o1"))

    assert raised.value.meta == {"conversation_id": conversation, "entry_id": "o1"}
    assert raised.value.message == f"no reply entry o1 in conversation {conversation}"


async def test_a_fill_in_a_conversation_the_user_lacks_is_not_found(
    store: ConversationLogStore,
) -> None:
    claim = StepClaim(conversation_id="c-missing", user_id=UID, epoch=1, took_over=False)

    with pytest.raises(ConversationNotFoundError) as raised:
        await store.amend(claim, opened("o1"))

    assert raised.value.meta == {"conversation_id": "c-missing"}


async def test_a_reaction_lands_once_at_the_messages_next_revision(
    store: ConversationLogStore, conversation: str
) -> None:
    await store.append(conversation, UID, notice("n1"))
    await store.append(conversation, UID, user("m1"))

    reacted = await store.react_once(conversation, UID, "m1", _THUMBS)

    assert reacted is not None and reacted.seq == 2
    assert reacted.entry == user("m1").model_copy(update={"reaction": _THUMBS, "revision": 1})
    assert (await _stored(store, conversation, "m1")).entry == reacted.entry


async def test_a_second_reaction_is_refused_and_leaves_the_first(
    store: ConversationLogStore, conversation: str
) -> None:
    await store.append(conversation, UID, user("m1"))
    await store.react_once(conversation, UID, "m1", _THUMBS)

    other = Reaction(emoji="🎉", by=ReactionBy.CHAT_MODEL)
    assert await store.react_once(conversation, UID, "m1", other) is None
    kept = (await _stored(store, conversation, "m1")).entry
    assert isinstance(kept, UserMessage) and kept.reaction == _THUMBS


@pytest.mark.parametrize(
    "in_the_conversation",
    [pytest.param(True, id="no-such-message"), pytest.param(False, id="no-such-conversation")],
)
async def test_a_reaction_to_no_user_message_is_not_found(
    store: ConversationLogStore, conversation: str, in_the_conversation: bool
) -> None:
    await store.append(conversation, UID, notice("n1"))
    target = conversation if in_the_conversation else "c-missing"

    with pytest.raises(ConversationEntryNotFoundError) as raised:
        await store.react_once(target, UID, "n1", _THUMBS)

    assert raised.value.meta == {"conversation_id": target, "entry_id": "n1"}
    assert raised.value.message == f"no user message entry n1 in conversation {target}"
