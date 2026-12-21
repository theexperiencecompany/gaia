"""ConversationLogRepository on real Postgres: the head an append reads, its guarded commit, pins, reads and the step's epochs."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Sequence
from datetime import UTC, datetime
from unittest.mock import patch
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.helpers import ensure_postgres_conversation
from tests.unit.services.conversation.log_helpers import (
    finished,
    notice,
    opened,
    settled,
    started,
    stop,
    user,
    wait_met,
)
from tests.unit.services.conversation.test_conversation_log_contract import UID

from app.core.websocket_manager import websocket_manager
from app.db.repositories.conversation_entries import EMPTY_LOG_STATE
from app.db.repositories.conversation_log import ConversationLogRepository
from app.db.repositories.conversation_log_append import LogHead
from app.db.repositories.conversation_step_claim import TakenFrom
from app.db.unit_of_work import unit_of_work
from app.models.conversation_log_models import (
    SYNCED_KINDS,
    CommsPhase,
    Entry,
    LoggedEntry,
    Rejected,
    Reply,
    UserMessage,
)
from app.services.conversation.log_store import ConversationLogStore
from app.services.conversation.reducer import reduce
from shared.py.ids import new_object_id
from shared.py.wide_events import _spawned_tasks

_STALE = datetime(2020, 1, 1, tzinfo=UTC)


@pytest.fixture
def repository(pg_engine: AsyncEngine) -> ConversationLogRepository:
    return ConversationLogRepository()


async def _row(engine: AsyncEngine, sql: str, **params: object) -> tuple[object, ...]:
    async with engine.connect() as connection:
        found = (await connection.execute(text(sql), params)).one()
    return tuple(found)


async def _execute(engine: AsyncEngine, sql: str, **params: object) -> None:
    async with engine.begin() as connection:
        await connection.execute(text(sql), params)


async def _head_row(engine: AsyncEngine, conversation: str) -> tuple[object, ...]:
    """Return the head's (log_head, is_unread, activity_at, runner_epoch, runner_held_epoch)."""
    return await _row(
        engine,
        "SELECT log_head, is_unread, activity_at, runner_epoch, runner_held_epoch"
        " FROM conversations WHERE conversation_id = :c",
        c=conversation,
    )


async def _set_stale_activity(engine: AsyncEngine, conversation: str) -> None:
    await _execute(
        engine,
        "UPDATE conversations SET activity_at = :at WHERE conversation_id = :c",
        at=_STALE,
        c=conversation,
    )


async def _read(
    repository: ConversationLogRepository, conversation: str, entry_id: str | None = None
) -> LogHead:
    read = await repository.read_log_head(conversation, user_id=UID, entry_id=entry_id)
    assert read is not None
    return read


async def _commit(
    repository: ConversationLogRepository,
    conversation: str,
    entry: Entry,
    *,
    unread: bool = False,
    epoch: int | None = None,
    read: LogHead | None = None,
) -> bool:
    head = read or await _read(repository, conversation)
    logged = LoggedEntry(seq=head.log_head + 1, at=datetime.now(UTC), entry=entry)
    result = reduce(head.state, logged)
    assert not isinstance(result, Rejected)
    return await repository.commit_log_entry(head, logged, result.state, epoch=epoch, unread=unread)


def _ids(logged: Sequence[LoggedEntry] | None) -> list[tuple[int, str]]:
    assert logged is not None
    return [(entry.seq, entry.entry.id) for entry in logged]


# ---- the head an append reads, and its guarded commit ----


async def test_a_missing_or_foreign_conversation_has_no_head(
    repository: ConversationLogRepository, conversation: str
) -> None:
    assert await repository.read_log_head("c-missing", user_id=UID) is None
    assert await repository.read_log_head(conversation, user_id=new_object_id()) is None


async def test_a_fresh_head_reads_empty_with_no_state_or_holder(
    repository: ConversationLogRepository, conversation: str
) -> None:
    head = await _read(repository, conversation)

    assert (head.conversation_id, head.user_id) == (conversation, UID)
    assert (head.log_head, head.holder, head.runner_epoch) == (0, None, 0)
    assert (head.stored_comms, head.known, head.state) == (None, {}, EMPTY_LOG_STATE)


async def test_the_head_after_commits_names_its_seq_state_holder_and_the_asked_entry(
    repository: ConversationLogRepository, conversation: str, pg_engine: AsyncEngine
) -> None:
    assert await _commit(repository, conversation, user("u1"))
    assert await _commit(repository, conversation, user("u2"))
    await _execute(
        pg_engine,
        "UPDATE conversations SET runner_epoch = 3, runner_held_epoch = 3"
        " WHERE conversation_id = :c",
        c=conversation,
    )

    head = await _read(repository, conversation, entry_id="u1")

    assert (head.log_head, head.state.head, head.state.unsettled_waking) == (2, 2, (1, 2))
    assert head.stored_comms is CommsPhase.IDLE
    assert (head.holder, head.runner_epoch) == (3, 3)
    assert head.known == {"u1": 1}
    assert (await _read(repository, conversation, entry_id="u9")).known == {}


async def test_an_entry_id_committed_in_another_conversation_is_not_known_here(
    repository: ConversationLogRepository, conversation: str, pg_engine: AsyncEngine
) -> None:
    elsewhere = "c-elsewhere"
    await ensure_postgres_conversation(pg_engine, elsewhere, UID)
    assert await _commit(repository, elsewhere, user("u1"))

    assert (await _read(repository, conversation, entry_id="u1")).known == {}


async def test_a_commit_against_a_moved_head_writes_nothing(
    repository: ConversationLogRepository, conversation: str, pg_engine: AsyncEngine
) -> None:
    stale = await _read(repository, conversation)
    assert await _commit(repository, conversation, user("u1"))

    assert not await _commit(repository, conversation, user("u2"), read=stale)

    assert (await _head_row(pg_engine, conversation))[0] == 1
    assert _ids(await repository.read_log(conversation, user_id=UID)) == [(1, "u1")]


async def test_a_fenced_commit_lands_only_for_the_epoch_holding_the_step(
    repository: ConversationLogRepository, conversation: str, pg_engine: AsyncEngine
) -> None:
    await _execute(
        pg_engine,
        "UPDATE conversations SET runner_epoch = 2, runner_held_epoch = 2"
        " WHERE conversation_id = :c",
        c=conversation,
    )

    assert not await _commit(repository, conversation, notice("n1"), epoch=1)
    assert await _commit(repository, conversation, notice("n1"), epoch=2)

    assert (await _read(repository, conversation)).log_head == 1


async def test_a_commit_on_a_head_with_no_state_does_not_land_once_state_appears(
    repository: ConversationLogRepository, conversation: str, pg_engine: AsyncEngine
) -> None:
    read = await _read(repository, conversation)
    await _execute(
        pg_engine,
        "UPDATE conversations SET state = :s WHERE conversation_id = :c",
        s=EMPTY_LOG_STATE.model_dump_json(),
        c=conversation,
    )

    assert not await _commit(repository, conversation, user("u1"), read=read)
    assert await repository.read_log(conversation, user_id=UID) == []


class _Announced:
    """Records the list-row announcements a commit's after-commit effect sends."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, object]]] = []

    async def __call__(self, user_id: str, event: dict[str, object]) -> None:
        self.calls.append((user_id, event))


async def _announced_by(commit: Awaitable[bool]) -> list[tuple[str, dict[str, object]]]:
    announced = _Announced()
    with patch.object(websocket_manager, "announce", announced):
        assert await commit
        await asyncio.gather(*_spawned_tasks)
    return announced.calls


async def test_an_unread_commit_marks_the_row_advances_its_activity_and_announces_it(
    repository: ConversationLogRepository, conversation: str, pg_engine: AsyncEngine
) -> None:
    need = wait_met("n1")
    assert need.kind not in SYNCED_KINDS
    await _set_stale_activity(pg_engine, conversation)

    calls = await _announced_by(_commit(repository, conversation, need, unread=True))

    log_head, unread, activity, *_ = await _head_row(pg_engine, conversation)
    assert (log_head, unread) == (1, True)
    assert isinstance(activity, datetime) and activity > _STALE
    assert [(user_id, event["conversation_id"]) for user_id, event in calls] == [
        (UID, conversation)
    ]


async def test_a_synced_entry_advances_the_activity_without_marking_the_row_unread(
    repository: ConversationLogRepository, conversation: str, pg_engine: AsyncEngine
) -> None:
    message = user("u1")
    assert message.kind in SYNCED_KINDS
    await _set_stale_activity(pg_engine, conversation)

    calls = await _announced_by(_commit(repository, conversation, message))

    _, unread, activity, *_ = await _head_row(pg_engine, conversation)
    assert unread is False
    assert isinstance(activity, datetime) and activity > _STALE
    assert len(calls) == 1


async def test_a_quiet_commit_of_an_unsynced_entry_leaves_the_row_as_it_was(
    repository: ConversationLogRepository, conversation: str, pg_engine: AsyncEngine
) -> None:
    await _set_stale_activity(pg_engine, conversation)

    calls = await _announced_by(_commit(repository, conversation, wait_met("n1")))

    log_head, unread, activity, *_ = await _head_row(pg_engine, conversation)
    assert (log_head, unread, activity, calls) == (1, False, _STALE, [])


async def test_a_committed_entry_is_stored_for_its_own_user_at_its_seq(
    repository: ConversationLogRepository, conversation: str, pg_engine: AsyncEngine
) -> None:
    assert await _commit(repository, conversation, notice("n1"))

    stored = await _row(
        pg_engine,
        "SELECT user_id, seq, entry_id, kind FROM conversation_entries WHERE conversation_id = :c",
        c=conversation,
    )
    assert stored == (UID, 1, "n1", "notice")


# ---- pins and the locked rewrite of one entry ----


async def test_holding_the_step_is_true_only_for_the_holding_epoch_of_its_own_user(
    repository: ConversationLogRepository, conversation: str
) -> None:
    await repository.take_runner(conversation, user_id=UID, runner_epoch=0)

    assert await repository.hold_step(conversation, user_id=UID, epoch=1)
    assert not await repository.hold_step(conversation, user_id=UID, epoch=2)
    assert not await repository.hold_step(conversation, user_id=new_object_id(), epoch=1)


async def test_a_rewrite_replaces_the_entrys_content_and_keeps_its_seq_and_commit_time(
    repository: ConversationLogRepository, log: ConversationLogStore, conversation: str
) -> None:
    appended = (await log.append(conversation, UID, user("u1"))).logged
    assert isinstance(appended.entry, UserMessage)
    edited = appended.model_copy(
        update={"entry": appended.entry.model_copy(update={"text": "edited", "revision": 1})}
    )

    await repository.write_content(conversation, user_id=UID, amended=edited)

    assert await repository.entry_for_update(conversation, user_id=UID, entry_id="u1") == edited
    assert await repository.entry_for_update(conversation, user_id=UID, entry_id="u9") is None


async def test_a_pin_bumps_the_revision_and_the_activity_once_and_a_repeat_pin_is_a_no_op(
    repository: ConversationLogRepository,
    log: ConversationLogStore,
    conversation: str,
    pg_engine: AsyncEngine,
) -> None:
    await log.append(conversation, UID, user("u1"))
    await _set_stale_activity(pg_engine, conversation)

    assert await repository.set_pinned(conversation, user_id=UID, message_id="u1", pinned=True)
    _, _, pinned_at, *_ = await _head_row(pg_engine, conversation)
    await _set_stale_activity(pg_engine, conversation)
    assert await repository.set_pinned(conversation, user_id=UID, message_id="u1", pinned=True)

    assert isinstance(pinned_at, datetime) and pinned_at > _STALE
    assert (await _head_row(pg_engine, conversation))[2] == _STALE
    (pinned,) = await repository.read_log(conversation, user_id=UID, ids=["u1"]) or []
    assert isinstance(pinned.entry, UserMessage)
    assert (pinned.entry.pinned, pinned.entry.revision) == (True, 1)


async def test_an_unpin_clears_the_pin_at_the_next_revision(
    repository: ConversationLogRepository, log: ConversationLogStore, conversation: str
) -> None:
    await log.append(conversation, UID, user("u1"))
    assert await repository.set_pinned(conversation, user_id=UID, message_id="u1", pinned=True)

    assert await repository.set_pinned(conversation, user_id=UID, message_id="u1", pinned=False)

    (unpinned,) = await repository.read_log(conversation, user_id=UID, ids=["u1"]) or []
    assert isinstance(unpinned.entry, UserMessage)
    assert (unpinned.entry.pinned, unpinned.entry.revision) == (False, 2)


async def test_a_reply_is_pinned_by_its_reply_id(
    repository: ConversationLogRepository, log: ConversationLogStore, conversation: str
) -> None:
    await log.append(conversation, UID, opened("open-1", reply_id="r1"))

    assert await repository.set_pinned(conversation, user_id=UID, message_id="r1", pinned=True)

    (reply,) = await repository.read_log(conversation, user_id=UID, reply_ids=["r1"]) or []
    assert isinstance(reply.entry, Reply)
    assert (reply.entry.pinned, reply.entry.revision) == (True, 1)


async def test_the_entries_of_a_task_are_read_by_its_id_however_far_back(
    repository: ConversationLogRepository, log: ConversationLogStore, conversation: str
) -> None:
    await log.append(conversation, UID, user("u1"))
    await log.append(conversation, UID, started("w1", "t1", 1))
    await log.append(conversation, UID, finished("f1", "t1"))
    for n in range(2, 6):
        await log.append(conversation, UID, user(f"u{n}"))

    async def read(through_seq: int) -> list[str]:
        found = await repository.read_task_entries(
            conversation, user_id=UID, through_seq=through_seq, task_ids=["t1"]
        )
        return [entry.entry.id for entry in found or []]

    assert await read(99) == ["w1", "f1"]
    # Through the seq asked, that seq included and none after it.
    assert await read(3) == ["w1", "f1"]
    assert await read(2) == ["w1"]
    assert (
        await repository.read_task_entries("c-missing", user_id=UID, through_seq=9, task_ids=["t1"])
        is None
    )
    assert (
        await repository.read_task_entries(
            conversation, user_id=new_object_id(), through_seq=9, task_ids=["t1"]
        )
        is None
    )


async def test_nothing_to_pin_is_false_and_leaves_the_activity(
    repository: ConversationLogRepository,
    log: ConversationLogStore,
    conversation: str,
    pg_engine: AsyncEngine,
) -> None:
    await log.append(conversation, UID, notice("n1"))
    await _set_stale_activity(pg_engine, conversation)

    assert not await repository.set_pinned(conversation, user_id=UID, message_id="no", pinned=True)
    assert not await repository.set_pinned(conversation, user_id=UID, message_id="n1", pinned=True)
    assert not await repository.set_pinned("c-missing", user_id=UID, message_id="n1", pinned=True)
    assert (await _head_row(pg_engine, conversation))[2] == _STALE


async def _is_locked(engine: AsyncEngine, sql: str, **params: object) -> bool:
    """Whether another connection's NOWAIT lock on the rows sql selects is refused."""
    try:
        async with engine.begin() as connection:
            await connection.execute(text(sql), params)
    except DBAPIError as error:
        if "could not obtain lock" in str(error):
            return True
        raise
    return False


async def test_holding_the_step_locks_the_head_against_a_takeover_but_not_against_readers(
    repository: ConversationLogRepository, conversation: str, pg_engine: AsyncEngine
) -> None:
    await repository.take_runner(conversation, user_id=UID, runner_epoch=0)
    head = "SELECT 1 FROM conversations WHERE conversation_id = :c FOR {mode} NOWAIT"

    @unit_of_work
    async def hold() -> None:
        assert await repository.hold_step(conversation, user_id=UID, epoch=1)

        assert not await _is_locked(pg_engine, head.format(mode="SHARE"), c=conversation)
        assert await _is_locked(pg_engine, head.format(mode="UPDATE"), c=conversation)

    await hold()


async def test_a_pin_lands_on_the_message_it_names_and_on_none_when_it_names_nothing(
    repository: ConversationLogRepository, log: ConversationLogStore, conversation: str
) -> None:
    await log.append(conversation, UID, user("u1"))
    await log.append(conversation, UID, user("u2"))

    assert not await repository.set_pinned(conversation, user_id=UID, message_id="no", pinned=True)
    assert await repository.set_pinned(conversation, user_id=UID, message_id="u2", pinned=True)

    first, second = await repository.read_log(conversation, user_id=UID) or []
    assert isinstance(first.entry, UserMessage) and isinstance(second.entry, UserMessage)
    assert (first.entry.pinned, second.entry.pinned) == (False, True)


async def test_a_pin_announces_the_conversation_to_its_owner(
    repository: ConversationLogRepository, log: ConversationLogStore, conversation: str
) -> None:
    await log.append(conversation, UID, user("u1"))

    calls = await _announced_by(
        repository.set_pinned(conversation, user_id=UID, message_id="u1", pinned=True)
    )

    assert [(user_id, event["conversation_id"]) for user_id, event in calls] == [
        (UID, conversation)
    ]


async def test_a_pin_finds_the_pinnable_entry_a_note_of_the_same_id_comes_before(
    repository: ConversationLogRepository, log: ConversationLogStore, conversation: str
) -> None:
    await log.append(conversation, UID, notice("r1"))
    await log.append(conversation, UID, opened("open-1", reply_id="r1"))

    assert await repository.set_pinned(conversation, user_id=UID, message_id="r1", pinned=True)

    (reply,) = await repository.read_log(conversation, user_id=UID, reply_ids=["r1"]) or []
    assert isinstance(reply.entry, Reply) and reply.entry.pinned


async def test_a_pin_by_an_id_two_entries_answer_to_takes_the_earlier_and_locks_only_it(
    repository: ConversationLogRepository,
    log: ConversationLogStore,
    conversation: str,
    pg_engine: AsyncEngine,
) -> None:
    await log.append(conversation, UID, user("m1"))
    await log.append(conversation, UID, opened("open-1", reply_id="m1"))
    later = "SELECT 1 FROM conversation_entries WHERE conversation_id = :c AND seq = 2 FOR UPDATE NOWAIT"

    @unit_of_work
    async def pin(pinned: bool) -> None:
        assert await repository.set_pinned(
            conversation, user_id=UID, message_id="m1", pinned=pinned
        )
        assert not await _is_locked(pg_engine, later, c=conversation)

    for pinned in (True, False):
        await pin(pinned)

    (message, reply) = await repository.read_log(conversation, user_id=UID) or []
    assert isinstance(message.entry, UserMessage) and isinstance(reply.entry, Reply)
    assert (message.entry.pinned, message.entry.revision) == (False, 2)
    assert (reply.entry.pinned, reply.entry.revision) == (False, 0)


async def test_a_locked_entry_is_read_only_from_the_asked_users_asked_conversation(
    repository: ConversationLogRepository,
    log: ConversationLogStore,
    conversation: str,
    pg_engine: AsyncEngine,
) -> None:
    elsewhere = f"c-{uuid.uuid4().hex}"
    await ensure_postgres_conversation(pg_engine, elsewhere, UID)
    await log.append(conversation, UID, user("u0"))
    await log.append(conversation, UID, user("u1"))
    await log.append(elsewhere, UID, user("u1"))

    here = await repository.entry_for_update(conversation, user_id=UID, entry_id="u1")
    stranger = await repository.entry_for_update(
        conversation, user_id=new_object_id(), entry_id="u1"
    )

    assert here is not None and here.seq == 2
    assert stranger is None


# ---- reads of the log ----


async def test_a_missing_or_foreign_conversation_reads_none(
    repository: ConversationLogRepository, conversation: str
) -> None:
    stranger = new_object_id()

    assert await repository.read_log("c-missing", user_id=UID) is None
    assert await repository.read_log(conversation, user_id=stranger) is None
    assert await repository.read_unsettled("c-missing", user_id=UID) is None
    assert await repository.read_unsettled(conversation, user_id=stranger) is None
    assert await repository.read_pinned(conversation, user_id=stranger) is None
    assert await repository.read_screen("c-missing", user_id=UID, after=None, limit=1) is None


async def test_the_log_window_is_after_after_seq_through_through_seq_in_seq_order(
    repository: ConversationLogRepository, log: ConversationLogStore, conversation: str
) -> None:
    assert await repository.read_log(conversation, user_id=UID) == []
    for entry_id in ("n1", "n2", "n3", "n4"):
        await log.append(conversation, UID, notice(entry_id))

    every = await repository.read_log(conversation, user_id=UID)
    window = await repository.read_log(conversation, user_id=UID, after_seq=1, through_seq=3)
    tail = await repository.read_log(conversation, user_id=UID, after_seq=2)

    assert _ids(every) == [(1, "n1"), (2, "n2"), (3, "n3"), (4, "n4")]
    assert _ids(window) == [(2, "n2"), (3, "n3")]
    assert _ids(tail) == [(3, "n3"), (4, "n4")]


async def test_ids_and_reply_ids_pick_only_their_entries(
    repository: ConversationLogRepository, log: ConversationLogStore, conversation: str
) -> None:
    for entry in (user("u1"), opened("open-1", reply_id="r1"), notice("n1")):
        await log.append(conversation, UID, entry)

    by_id = await repository.read_log(conversation, user_id=UID, ids=["n1"])
    by_reply = await repository.read_log(conversation, user_id=UID, reply_ids=["r1"])
    either = await repository.read_log(conversation, user_id=UID, ids=["u1"], reply_ids=["r1"])

    assert _ids(by_id) == [(3, "n1")]
    assert _ids(by_reply) == [(2, "open-1")]
    assert _ids(either) == [(1, "u1"), (2, "open-1")]


async def test_the_unsettled_read_is_every_entry_while_nothing_is_settled(
    repository: ConversationLogRepository, log: ConversationLogStore, conversation: str
) -> None:
    for entry_id in ("u1", "u2"):
        await log.append(conversation, UID, user(entry_id))

    read = await repository.read_unsettled(conversation, user_id=UID)

    assert read is not None
    state, unsettled = read
    assert (state.head, state.unsettled_waking) == (2, (1, 2))
    assert _ids(unsettled) == [(1, "u1"), (2, "u2")]


async def test_the_unsettled_read_starts_after_what_a_reply_settled(
    repository: ConversationLogRepository, log: ConversationLogStore, conversation: str
) -> None:
    for entry in (user("u1"), opened("open-1"), settled("s1", ["u1"], through=1), user("u2")):
        await log.append(conversation, UID, entry)

    read = await repository.read_unsettled(conversation, user_id=UID)

    assert read is not None
    state, unsettled = read
    assert (state.settled_through, state.stopped_through) == (1, 0)
    assert _ids(unsettled) == [(2, "open-1"), (3, "s1"), (4, "u2")]


async def test_the_unsettled_read_starts_after_what_a_stop_covered(
    repository: ConversationLogRepository, log: ConversationLogStore, conversation: str
) -> None:
    for entry in (user("u1"), user("u2"), stop("x1"), user("u3")):
        await log.append(conversation, UID, entry)

    read = await repository.read_unsettled(conversation, user_id=UID)

    assert read is not None
    state, unsettled = read
    assert (state.stopped_through, state.settled_through) == (2, 0)
    assert _ids(unsettled) == [(3, "x1"), (4, "u3")]


# ---- the step's epochs ----


async def test_the_first_claim_takes_a_free_step_at_epoch_one(
    repository: ConversationLogRepository, conversation: str, pg_engine: AsyncEngine
) -> None:
    taken = await repository.take_runner(conversation, user_id=UID, runner_epoch=0)

    assert taken == TakenFrom(holder=None)
    assert (await _head_row(pg_engine, conversation))[3:] == (1, 1)


async def test_a_claim_from_a_stale_epoch_another_user_or_a_missing_head_takes_nothing(
    repository: ConversationLogRepository, conversation: str, pg_engine: AsyncEngine
) -> None:
    assert await repository.take_runner(conversation, user_id=UID, runner_epoch=0)

    assert await repository.take_runner(conversation, user_id=UID, runner_epoch=0) is None
    assert (
        await repository.take_runner(conversation, user_id=new_object_id(), runner_epoch=1) is None
    )
    assert await repository.take_runner("c-missing", user_id=UID, runner_epoch=0) is None
    assert (await _head_row(pg_engine, conversation))[3:] == (1, 1)


async def test_a_takeover_names_the_epoch_it_replaced(
    repository: ConversationLogRepository, conversation: str, pg_engine: AsyncEngine
) -> None:
    await repository.take_runner(conversation, user_id=UID, runner_epoch=0)

    taken = await repository.take_runner(conversation, user_id=UID, runner_epoch=1)

    assert taken == TakenFrom(holder=1)
    assert (await _head_row(pg_engine, conversation))[3:] == (2, 2)


async def test_a_released_step_is_claimed_from_no_holder(
    repository: ConversationLogRepository, conversation: str
) -> None:
    await repository.take_runner(conversation, user_id=UID, runner_epoch=0)
    assert await repository.release_runner(conversation, user_id=UID, epoch=1)

    taken = await repository.take_runner(conversation, user_id=UID, runner_epoch=1)

    assert taken == TakenFrom(holder=None)


async def test_only_the_holding_epoch_of_its_own_user_releases_the_step(
    repository: ConversationLogRepository, conversation: str, pg_engine: AsyncEngine
) -> None:
    await repository.take_runner(conversation, user_id=UID, runner_epoch=0)

    assert not await repository.release_runner(conversation, user_id=UID, epoch=2)
    assert not await repository.release_runner(conversation, user_id=new_object_id(), epoch=1)
    assert (await _head_row(pg_engine, conversation))[3:] == (1, 1)

    assert await repository.release_runner(conversation, user_id=UID, epoch=1)
    assert (await _head_row(pg_engine, conversation))[3:] == (1, None)


async def test_the_step_is_not_released_while_a_waking_entry_is_unsettled(
    repository: ConversationLogRepository,
    log: ConversationLogStore,
    conversation: str,
    pg_engine: AsyncEngine,
) -> None:
    await repository.take_runner(conversation, user_id=UID, runner_epoch=0)
    await log.append(conversation, UID, user("u1"))

    assert not await repository.release_runner(conversation, user_id=UID, epoch=1)
    assert (await _head_row(pg_engine, conversation))[4] == 1


async def test_the_step_is_released_with_a_state_that_has_nothing_waking(
    repository: ConversationLogRepository, log: ConversationLogStore, conversation: str
) -> None:
    await repository.take_runner(conversation, user_id=UID, runner_epoch=0)
    appended = await log.append(conversation, UID, notice("n1"))
    assert appended.state.unsettled_waking == ()

    assert await repository.release_runner(conversation, user_id=UID, epoch=1)


async def test_the_comms_phase_is_written_only_by_the_holding_epoch(
    repository: ConversationLogRepository, conversation: str, pg_engine: AsyncEngine
) -> None:
    await repository.take_runner(conversation, user_id=UID, runner_epoch=0)
    thinking = CommsPhase.THINKING

    assert (
        await repository.set_log_comms(conversation, user_id=UID, epoch=2, phase=thinking) is None
    )
    assert await repository.set_log_comms("c-missing", user_id=UID, epoch=1, phase=thinking) is None
    assert (await _row(pg_engine, "SELECT state IS NULL FROM conversations"))[0] is True

    state = await repository.set_log_comms(conversation, user_id=UID, epoch=1, phase=thinking)

    assert state == EMPTY_LOG_STATE.model_copy(update={"comms": thinking})
    assert (await _row(pg_engine, "SELECT state ->> 'comms' FROM conversations"))[0] == "thinking"


async def test_the_comms_phase_keeps_the_rest_of_the_stored_state(
    repository: ConversationLogRepository, log: ConversationLogStore, conversation: str
) -> None:
    await repository.take_runner(conversation, user_id=UID, runner_epoch=0)
    await log.append(conversation, UID, user("u1"))

    state = await repository.set_log_comms(
        conversation, user_id=UID, epoch=1, phase=CommsPhase.ANSWERING
    )

    assert state is not None
    assert (state.comms, state.head, state.unsettled_waking) == (CommsPhase.ANSWERING, 1, (1,))
