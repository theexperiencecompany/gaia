"""ConversationSweepRepository on real Postgres with its partial index: which heads the sweep and the bot followers visit."""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.helpers import ensure_postgres_conversation
from tests.unit.services.conversation.log_helpers import fired, notice, started, user
from tests.unit.services.conversation.runtime_doubles import FakeClock
from tests.unit.services.conversation.test_conversation_log_contract import UID

from app.constants.chat import ConversationSource
from app.db.repositories.conversation_entries import EMPTY_LOG_STATE
from app.db.repositories.conversation_log import ConversationLogRepository
from app.db.repositories.conversation_sweep import ConversationSweepRepository, SweepHead
from app.models.conversation_log_models import LiveWork
from app.services.conversation.log_store import ConversationLogStore

OTHER = "65f1a2b3c4d5e6f708192a4d"
_WORK = LiveWork(task_id="t1", cause_through=1, answers=(), pending_approvals=())


async def _head(
    engine: AsyncEngine, name: str, source: ConversationSource = ConversationSource.WEB
) -> str:
    conversation_id = f"c-{name}"
    await ensure_postgres_conversation(engine, conversation_id, UID)
    async with engine.begin() as connection:
        await connection.execute(
            text("UPDATE conversations SET source = :s WHERE conversation_id = :c"),
            {"s": source.value, "c": conversation_id},
        )
    return conversation_id


async def _with_work(engine: AsyncEngine, conversation_id: str) -> None:
    state = EMPTY_LOG_STATE.model_copy(update={"work": (_WORK,)})
    async with engine.begin() as connection:
        await connection.execute(
            text("UPDATE conversations SET state = :s WHERE conversation_id = :c"),
            {"s": state.model_dump_json(), "c": conversation_id},
        )


def _names(heads: list[SweepHead]) -> list[str]:
    return [head.conversation_id for head in heads]


async def _in_id_order(engine: AsyncEngine, *conversation_ids: str) -> list[str]:
    """Return conversation_ids in key order, the order the sweep pages in."""
    async with engine.connect() as connection:
        found = await connection.execute(
            text(
                "SELECT conversation_id FROM conversations WHERE conversation_id = ANY(:c)"
                " ORDER BY conversation_id"
            ),
            {"c": list(conversation_ids)},
        )
        return list(found.scalars())


@pytest.fixture
async def due(pg_engine: AsyncEngine, log: ConversationLogStore) -> dict[str, str]:
    """Four heads: idle, unsettled, working, and a quiet one whose notice woke nothing."""
    idle = await _head(pg_engine, "idle")
    unsettled = await _head(pg_engine, "unsettled")
    await log.append(unsettled, UID, user("u1"))
    working = await _head(pg_engine, "working")
    await _with_work(pg_engine, working)
    quiet = await _head(pg_engine, "quiet")
    await log.append(quiet, UID, notice("n1"))
    return {"idle": idle, "unsettled": unsettled, "working": working, "quiet": quiet}


async def test_the_sweep_lists_only_due_heads_in_id_order(
    due: dict[str, str], pg_engine: AsyncEngine
) -> None:
    heads = await ConversationSweepRepository().list_heads_to_sweep(10, None)

    assert _names(heads) == await _in_id_order(pg_engine, due["unsettled"], due["working"])
    by_name = {head.conversation_id: head for head in heads}
    unsettled, working = by_name[due["unsettled"]], by_name[due["working"]]
    assert (unsettled.user_id, unsettled.state.head, unsettled.state.unsettled_waking) == (
        UID,
        1,
        (1,),
    )
    assert (working.state.head, working.state.work) == (0, (_WORK,))


async def test_the_sweep_pages_by_limit_from_the_cursor_after(
    due: dict[str, str], pg_engine: AsyncEngine
) -> None:
    repository = ConversationSweepRepository()
    earlier, later = await _in_id_order(pg_engine, due["unsettled"], due["working"])

    first = await repository.list_heads_to_sweep(1, None)
    rest = await repository.list_heads_to_sweep(1, first[-1].conversation_id)

    assert _names(first) == [earlier]
    assert _names(rest) == [later]
    assert await repository.list_heads_to_sweep(1, rest[-1].conversation_id) == []


async def test_live_heads_are_the_sources_heads_with_work_or_unanswered_inputs(
    pg_engine: AsyncEngine, log: ConversationLogStore
) -> None:
    telegram = ConversationSource.TELEGRAM
    quiet = await _head(pg_engine, "quiet", telegram)
    await log.append(quiet, UID, notice("n1"))
    unsettled = await _head(pg_engine, "unsettled", telegram)
    await log.append(unsettled, UID, user("u1"))
    working = await _head(pg_engine, "working", telegram)
    await _with_work(pg_engine, working)
    elsewhere = await _head(pg_engine, "elsewhere", ConversationSource.WEB)
    await log.append(elsewhere, UID, user("u1"))
    repository = ConversationSweepRepository()

    live = await repository.list_live_heads(telegram.value, 10)
    capped = await repository.list_live_heads(telegram.value, 1)

    in_order = await _in_id_order(pg_engine, unsettled, working)
    assert _names(live) == in_order
    assert _names(capped) == in_order[:1]


async def test_the_sweep_lists_in_key_order_whatever_order_the_heads_were_created_in(
    pg_engine: AsyncEngine,
) -> None:
    for name in ("zeta", "mid", "alpha"):
        await _with_work(pg_engine, await _head(pg_engine, name))

    heads = await ConversationSweepRepository().list_heads_to_sweep(10, None)

    assert _names(heads) == ["c-alpha", "c-mid", "c-zeta"]


async def test_a_users_running_work_is_theirs_alone_oldest_cause_first_and_never_the_chat_they_are_in(
    pg_engine: AsyncEngine,
) -> None:
    clock = FakeClock()
    log = ConversationLogStore(ConversationLogRepository(), clock)
    here = await _head(pg_engine, "here")
    await log.append(here, UID, user("u-here"))
    idle = await _head(pg_engine, "idle")
    await log.append(idle, UID, notice("n1"))
    # Its id sorts last, so only its earlier cause puts it first.
    fire = await _head(pg_engine, "zz-fire")
    await log.append(fire, UID, notice("n1"))
    await log.append(fire, UID, fired("f1"))
    clock.advance(60)
    chat = await _head(pg_engine, "chat")
    await log.append(chat, UID, user("u1"))
    await log.append(chat, UID, started("work:t1", "t1", 1))
    await ensure_postgres_conversation(pg_engine, "c-theirs", OTHER)
    await log.append("c-theirs", OTHER, user("u-theirs"))

    running = await ConversationSweepRepository().list_running_of(UID, besides=here)

    assert [(r.head.conversation_id, r.cause.entry.id) for r in running] == [
        (fire, "f1"),
        (chat, "u1"),
    ]


async def test_a_user_with_nothing_running_gets_nothing(
    pg_engine: AsyncEngine, log: ConversationLogStore
) -> None:
    await log.append(await _head(pg_engine, "idle"), UID, notice("n1"))

    assert await ConversationSweepRepository().list_running_of(UID, besides="c-none") == []
