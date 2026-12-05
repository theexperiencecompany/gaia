"""Hermetic unit tests for what ConversationRepository does over the rows its reads return.

The real-Postgres proof of its statements lives in tests/contracts/postgres/.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from unittest.mock import patch

from app.constants.chat import ConversationSource
from app.db.repositories.conversations import ConversationRepository, StoredRow, read_beside
from app.models.conversation_log_models import (
    Entry,
    LoggedEntry,
    Notice,
    Reply,
    ReplySettled,
    UserMessage,
)
from app.models.conversation_screen_models import NoticeItem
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
