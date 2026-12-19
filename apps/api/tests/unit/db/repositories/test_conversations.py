"""Hermetic unit tests for what ConversationRepository does over the rows its reads return.

The real-Postgres proof of its statements lives in tests/contracts/postgres/.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from unittest.mock import patch

from sqlalchemy import ClauseElement, ColumnElement
from sqlalchemy.dialects import postgresql

from app.constants.chat import ConversationSource
from app.db.repositories.conversations import ConversationRepository, StoredRow, read_beside
from app.models.conversation_log_models import (
    PINNABLE_KINDS,
    Entry,
    LoggedEntry,
    Notice,
    Reply,
    ReplySettled,
    UserMessage,
)
from app.models.conversation_screen_models import NoticeItem
from app.services.conversation.screen import RELATED_KINDS
from app.utils.artifact_utils import FILE_LINKS
from shared.py.conversation_wire import ReplyOutcome

CONVERSATION_ID = "conv-1"
USER_ID = "65f1a2b3c4d5e6f708192a3b"
_AT = datetime(2026, 1, 2, tzinfo=UTC)


def _row(seq: int, entry: Entry) -> StoredRow:
    return StoredRow(
        conversation_id=CONVERSATION_ID, logged=LoggedEntry(seq=seq, at=_AT, entry=entry)
    )


async def test_a_hit_reads_its_settle_then_the_message_the_settle_quotes_asking_each_once() -> None:
    reply = Reply(id="o-r1", reply_id="r1", attempt_id="a1", text="the answer")
    settle = ReplySettled(
        id="settle:r1",
        reply_id="r1",
        outcome=ReplyOutcome.ANSWERED,
        answers=("u1",),
        through=1,
        quote_target="u1",
    )
    asked = UserMessage(id="u1", text="the question", surface=ConversationSource.WEB)
    stored = [_row(1, asked), _row(3, settle)]
    calls: list[tuple[list[str], list[str]]] = []

    async def lookup(ids: Sequence[str], reply_ids: Sequence[str]) -> list[StoredRow]:
        calls.append((list(ids), list(reply_ids)))
        return [
            row
            for row in stored
            if row.logged.entry.id in ids
            or getattr(row.logged.entry, "reply_id", None) in reply_ids
        ]

    related = await read_beside([_row(2, reply)], lookup)

    assert related == [_row(3, settle), _row(1, asked)]
    assert calls == [(["work:r1:finished", "work:r1:lost"], ["r1"]), (["u1"], [])]


async def test_a_pinned_message_links_its_files_to_its_own_conversation() -> None:
    repo = ConversationRepository()
    notice = Notice(id="n1", text="Wrote /workspace/sessions/s1/artifacts/a.csv", origin="reminder")
    reads = iter([[_row(1, notice)]])

    async def find_entries(_user_id: str, *_where: object, **_options: object) -> list[StoredRow]:
        return next(reads, [])

    with patch.object(repo, "_find_entries", side_effect=find_entries):
        [hit] = await repo.list_pinned_messages(USER_ID)

    assert isinstance(hit.item, NoticeItem)
    assert hit.item.bubbles == (f"Wrote [a.csv]({FILE_LINKS.conversation_page(CONVERSATION_ID)})",)


def _sql(statement: ClauseElement) -> str:
    return str(
        statement.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True})
    )


def _kinds(kinds: frozenset[str]) -> str:
    return "conversation_entries.kind IN (" + ", ".join(f"'{kind}'" for kind in sorted(kinds)) + ")"


async def test_the_pinned_read_asks_for_the_users_pinned_pinnable_entries_only() -> None:
    repo = ConversationRepository()
    sent: list[str] = []

    async def rows(statement: ClauseElement) -> list[object]:
        sent.append(_sql(statement))
        return []

    with patch.object(repo, "_rows", side_effect=rows):
        assert await repo.list_pinned_messages(USER_ID) == []

    [statement] = sent
    assert f"conversation_entries.user_id = '{USER_ID}'" in statement
    assert "AND conversation_entries.pinned" in statement
    assert _kinds(PINNABLE_KINDS) in statement


async def test_what_a_hit_reads_beside_it_is_the_same_users_settles_and_quotes() -> None:
    repo = ConversationRepository()
    reply = Reply(id="o-r1", reply_id="r1", attempt_id="a1", text="the answer")
    sent: list[str] = []
    find_entries = repo._find_entries

    async def pinned_then_beside(
        user_id: str,
        *where: ColumnElement[bool],
        counted: ColumnElement[bool] | None = None,
        newest_first: bool = False,
        limit: int = 0,
    ) -> list[StoredRow]:
        if not sent and counted is None:
            sent.append("pinned")
            return [_row(2, reply)]
        return await find_entries(
            user_id, *where, counted=counted, newest_first=newest_first, limit=limit
        )

    async def rows(statement: ClauseElement) -> list[object]:
        sent.append(_sql(statement))
        return []

    with (
        patch.object(repo, "_find_entries", side_effect=pinned_then_beside),
        patch.object(repo, "_rows", side_effect=rows),
    ):
        await repo.list_pinned_messages(USER_ID)

    [_, beside] = sent
    assert f"conversation_entries.user_id = '{USER_ID}'" in beside
    assert _kinds(RELATED_KINDS) in beside
    assert "conversation_entries.entry_id IN ('work:r1:finished', 'work:r1:lost')" in beside
    assert "OR conversation_entries.reply_id IN ('r1')" in beside
